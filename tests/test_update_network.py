"""更新网络：系统代理、有限重试、失败不绕过校验、残包重试重写。"""
import asyncio
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
import aiohttp
from core.updater import Updater


class ProxyTests(unittest.TestCase):
    def test_system_https_proxy_and_no_account_netrc(self):
        with patch('core.updater.getproxies', return_value={'https': '127.0.0.1:7890'}), \
             patch('core.updater.proxy_bypass', return_value=False):
            self.assertEqual(Updater._proxy_for('https://github.com/test'), 'http://127.0.0.1:7890')
        with patch('core.updater.getproxies', return_value={}), \
             patch('core.updater.proxy_bypass', return_value=False):
            self.assertIsNone(Updater._proxy_for('https://github.com/test'))

    def test_bypass_and_unsupported_proxy(self):
        with patch('core.updater.getproxies') as proxies, patch('core.updater.proxy_bypass', return_value=True):
            self.assertIsNone(Updater._proxy_for('https://github.com/test'))
            proxies.assert_not_called()
        with patch('core.updater.getproxies', return_value={'https': 'socks5://127.0.0.1:7890'}), \
             patch('core.updater.proxy_bypass', return_value=False):
            with self.assertRaisesRegex(ValueError, 'HTTP/HTTPS'):
                Updater._proxy_for('https://github.com/test')

    def test_session_does_not_enable_netrc_or_cookie_persistence(self):
        with tempfile.TemporaryDirectory() as folder:
            updater = Updater(folder, frozen=False)
            session = Mock()
            session.return_value.__aenter__ = AsyncMock(return_value=Mock())
            session.return_value.__aexit__ = AsyncMock(return_value=False)
            with patch('core.updater.aiohttp.ClientSession', session), \
                 patch.object(updater, '_small', new=AsyncMock(return_value=None)):
                updater.check()
                updater.worker.join(5)
            self.assertEqual(updater.snapshot()['phase'], 'latest')
            self.assertIs(session.call_args.kwargs['trust_env'], False)
            self.assertIsInstance(session.call_args.kwargs['cookie_jar'], aiohttp.DummyCookieJar)


class RetryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.updater = Updater(self.directory.name, frozen=False)

    async def test_timeout_and_winerror121_retry_then_succeed(self):
        timeout = OSError('semaphore timeout')
        timeout.winerror = 121
        operation = AsyncMock(side_effect=[asyncio.TimeoutError(), timeout, b'ok'])
        with patch('core.updater.asyncio.sleep', new=AsyncMock()) as sleep:
            result = await self.updater._with_retry(operation, '检查更新')
        self.assertEqual(result, b'ok')
        self.assertEqual(operation.await_count, 3)
        self.assertEqual(sleep.await_count, 2)

    async def test_retries_are_bounded_and_error_is_actionable(self):
        operation = AsyncMock(side_effect=asyncio.TimeoutError())
        with patch('core.updater.asyncio.sleep', new=AsyncMock()):
            with self.assertRaisesRegex(RuntimeError, '已重试3次.*系统代理'):
                await self.updater._with_retry(operation, '检查更新')
        self.assertEqual(operation.await_count, 3)

    async def test_security_errors_and_http403_are_not_retried(self):
        for error in (ValueError('invalid signature'), aiohttp.ClientSSLError(None, OSError('TLS')),
                      aiohttp.ClientResponseError(None, (), status=403)):
            with self.subTest(error=type(error).__name__):
                operation = AsyncMock(side_effect=error)
                with self.assertRaises(type(error)):
                    await self.updater._with_retry(operation, '下载更新')
                operation.assert_awaited_once()

    async def test_cancel_during_retry_does_not_start_next_attempt(self):
        operation = AsyncMock(side_effect=asyncio.TimeoutError())
        async def cancel(_):
            self.updater.cancelled.set()
        with patch('core.updater.asyncio.sleep', side_effect=cancel):
            with self.assertRaises(asyncio.CancelledError):
                await self.updater._with_retry(operation, '下载更新')
        operation.assert_awaited_once()

    def response(self, chunks, failure=None):
        class Response:
            status = 200
            url = SimpleNamespace(scheme='https')
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            def raise_for_status(self): pass
            @property
            def content(self): return self
            async def iter_chunked(self, size):
                for data in chunks:
                    yield data
                if failure:
                    raise failure
        return Response()

    async def test_small_request_uses_proxy_and_retries_partial_read(self):
        session = Mock()
        session.get.side_effect = [self.response([b'{'], aiohttp.ClientPayloadError('truncated')),
                                   self.response([b'{"version":"1.0.0"}'])]
        with patch.object(self.updater, '_proxy_for', return_value='http://127.0.0.1:7890'), \
             patch('core.updater.asyncio.sleep', new=AsyncMock()):
            value = await self.updater._small(session, 'https://github.com/test', 100)
        self.assertEqual(json.loads(value)['version'], '1.0.0')
        self.assertEqual(session.get.call_count, 2)
        self.assertTrue(all(call.kwargs['proxy'] == 'http://127.0.0.1:7890' for call in session.get.call_args_list))

    async def test_download_restarts_not_appends_and_checks_size(self):
        session = Mock()
        session.get.side_effect = [self.response([b'bad'], aiohttp.ClientPayloadError('truncated')),
                                   self.response([b'complete'])]
        package = Path(self.directory.name) / 'package.zip'
        with patch.object(self.updater, '_proxy_for', return_value=None), \
             patch('core.updater.asyncio.sleep', new=AsyncMock()):
            await self.updater._download_package(session, {'url': 'https://github.com/package', 'size': 8}, package)
        self.assertEqual(package.read_bytes(), b'complete')
        self.assertEqual(self.updater.snapshot()['progress'], 100)
        self.assertEqual(session.get.call_count, 2)

    async def test_download_oversize_is_not_retried(self):
        session = Mock()
        session.get.return_value = self.response([b'oversize'])
        package = Path(self.directory.name) / 'package.zip'
        with patch.object(self.updater, '_proxy_for', return_value=None):
            with self.assertRaisesRegex(ValueError, '大小超过'):
                await self.updater._download_package(session, {'url': 'https://github.com/package', 'size': 2}, package)
        session.get.assert_called_once()


@unittest.skipUnless(__import__('sys').platform == 'win32', 'Windows PowerShell helper')
class HelperHashTests(unittest.TestCase):
    def test_helper_hash_does_not_require_module_autoload(self):
        helper = Path(__file__).resolve().parents[1] / 'core/update-helper.ps1'
        text = helper.read_text('utf-8')
        definition = text[text.index('function Hash('):text.index('function Restore-Current')]
        with tempfile.TemporaryDirectory() as folder:
            sample = Path(folder) / 'test.bin'
            sample.write_bytes(b'hash fixture')
            expected = __import__('hashlib').sha256(sample.read_bytes()).hexdigest()
            script = Path(folder) / 'hash.ps1'
            script.write_text("$PSModuleAutoLoadingPreference='None'\n" + definition +
                              "\nHash '" + str(sample).replace("'", "''") + "'\n", 'utf-8')
            executable = Path(__import__('os').environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
            result = subprocess.run([str(executable), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                                     '-File', str(script)], capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.decode().strip(), expected)


if __name__ == '__main__':
    unittest.main()
