"""账号自动绑定直播间：离线验证，不登录、不接触真实播放器或配置。"""
import asyncio
import inspect
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from core import bili_login
from core.engine import Engine


class AccountRoomTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # 不构造 Settings，避免创建用户黑名单或访问个人配置。
        with patch('core.engine.Settings') as settings:
            self.engine = Engine()
        self.engine.settings = settings.return_value
        self.engine.settings.get_roomid.return_value = '999999'
        self.engine._session = MagicMock()

    async def test_login_uses_account_uid_not_saved_room_or_login_hint(self):
        account = {'uname': '测试账号', 'uid': 123}
        self.engine._start_listen = AsyncMock()
        with patch('core.engine.bili_login.ensure_login', new_callable=AsyncMock, return_value='888888'), \
             patch('core.engine.bili_login.get_user_info', new_callable=AsyncMock, return_value=account), \
             patch('core.engine.bili_login.get_user_live_room', new_callable=AsyncMock, return_value='123456') as lookup:
            await self.engine._auto_login()
        self.assertIs(self.engine.account, account)
        self.assertEqual(self.engine.roomid, '123456')
        lookup.assert_awaited_once_with(self.engine._session, 123, strict=True)
        self.engine.settings.get_roomid.assert_not_called()
        self.engine.settings.set_roomid.assert_not_called()
        self.engine._start_listen.assert_awaited_once_with()

    async def test_logged_out_does_not_connect_saved_room(self):
        self.engine._start_listen = AsyncMock()
        with patch('core.engine.bili_login.ensure_login', new_callable=AsyncMock, return_value='888888'), \
             patch('core.engine.bili_login.get_user_info', new_callable=AsyncMock, return_value=None), \
             patch('core.engine.bili_login.get_user_live_room', new_callable=AsyncMock) as lookup:
            await self.engine._auto_login()
        self.assertIsNone(self.engine.account)
        self.assertEqual(self.engine.roomid, '')
        self.engine._start_listen.assert_not_awaited()
        lookup.assert_not_awaited()
        self.assertIn('未登录', self.engine.room_status)

    async def test_no_room_and_lookup_failure_do_not_reuse_old_room(self):
        for failure in (False, True):
            with self.subTest(failure=failure):
                self.engine.account = {'uname': '测试账号', 'uid': 123}
                self.engine.roomid = '999999'
                self.engine._start_listen = AsyncMock()
                lookup = AsyncMock(side_effect=RuntimeError('offline')) if failure else AsyncMock(return_value=None)
                with patch('core.engine.bili_login.get_user_live_room', lookup):
                    await self.engine._connect_account_room()
                self.assertEqual(self.engine.roomid, '')
                self.engine._start_listen.assert_not_awaited()
                self.assertIn('获取直播间失败' if failure else '尚未开通直播间', self.engine.room_status)

    async def test_retry_resolves_newly_opened_room(self):
        self.engine.account = {'uname': '测试账号', 'uid': 123}
        self.engine._start_listen = AsyncMock()
        with patch('core.engine.bili_login.get_user_live_room', new_callable=AsyncMock, return_value='123456'):
            await self.engine._resume_listen()
        self.engine._start_listen.assert_awaited_once_with()
        self.assertEqual(self.engine.roomid, '123456')

    async def test_stale_room_lookup_cannot_reconnect_previous_account(self):
        self.engine.account = {'uname': '旧账号', 'uid': 123}
        self.engine._start_listen = AsyncMock()
        started = asyncio.Event()
        release = asyncio.Event()

        async def lookup(*args, **kwargs):
            started.set()
            await release.wait()
            return '123456'

        with patch('core.engine.bili_login.get_user_live_room', side_effect=lookup):
            task = asyncio.create_task(self.engine._connect_account_room())
            await started.wait()
            self.engine.account = {'uname': '新账号', 'uid': 456}
            self.engine.roomid = ''
            release.set()
            await task
        self.engine._start_listen.assert_not_awaited()
        self.assertEqual(self.engine.roomid, '')

    async def test_switch_cancels_old_login_stops_listener_and_resets_account(self):
        old_started = asyncio.Event()

        async def old_login():
            old_started.set()
            await asyncio.Event().wait()

        old = asyncio.create_task(old_login())
        await old_started.wait()
        self.engine._login_task = old
        self.engine.account = {'uname': '旧账号', 'uid': 123}
        self.engine.roomid = '123456'
        self.engine.listening = True
        listener = SimpleNamespace(stop=AsyncMock())
        self.engine._dm = listener
        self.engine._login_with_errors = AsyncMock()
        with patch('core.engine.bili_login.clear_saved_cookies') as clear:
            await self.engine._switch_account_async()
            await self.engine._login_task
        self.assertTrue(old.cancelled())
        self.assertIsNone(self.engine.account)
        self.assertEqual(self.engine.roomid, '')
        self.assertFalse(self.engine.listening)
        listener.stop.assert_awaited_once()
        clear.assert_called_once()
        self.engine._session.cookie_jar.clear.assert_called_once()
        self.engine._login_with_errors.assert_awaited_once()

    async def test_resume_uses_only_runtime_account_room(self):
        self.engine.account = {'uname': '测试账号', 'uid': 123}
        self.engine.roomid = '123456'
        service = SimpleNamespace(start=AsyncMock(), stop=AsyncMock())
        with patch('core.engine.DanmakuService', return_value=service):
            await self.engine._resume_listen()
        service.start.assert_awaited_once_with(123456)
        self.assertTrue(self.engine.listening)
        self.engine.settings.get_roomid.assert_not_called()
        await self.engine._stop_listen()
        self.assertFalse(self.engine.listening)
        self.assertEqual(self.engine.roomid, '123456')

    async def test_old_connection_start_cannot_mark_new_account_as_listening(self):
        self.engine.account = {'uname': '旧账号', 'uid': 123}
        self.engine.roomid = '123456'
        started = asyncio.Event()
        release = asyncio.Event()

        async def start(roomid):
            started.set()
            await release.wait()

        service = SimpleNamespace(start=AsyncMock(side_effect=start), stop=AsyncMock())
        with patch('core.engine.DanmakuService', return_value=service):
            task = asyncio.create_task(self.engine._start_listen())
            await started.wait()
            self.engine.account = {'uname': '新账号', 'uid': 456}
            self.engine.roomid = ''
            release.set()
            await task
        self.assertFalse(self.engine.listening)
        service.stop.assert_awaited_once()
        self.assertFalse(any(event.get('state') == 'open' for event in self.engine.bus.drain()))

    async def test_connection_failure_retains_account_and_can_be_retried(self):
        account = {'uname': '测试账号', 'uid': 123}

        async def login():
            self.engine.account = account
            self.engine.roomid = '123456'
            raise RuntimeError('connection failed')

        self.engine._auto_login = login
        await self.engine._login_with_errors()
        self.assertIs(self.engine.account, account)
        self.assertEqual(self.engine.roomid, '123456')
        events = self.engine.bus.drain()
        self.assertFalse(any(event.get('phase') == 'guest' for event in events))
        self.assertIn('重试连接', self.engine.room_status)

    async def test_start_without_account_is_rejected(self):
        self.engine.roomid = '999999'
        with patch('core.engine.DanmakuService') as service:
            with self.assertRaises(ValueError):
                await self.engine._start_listen()
        service.assert_not_called()

    def test_gui_api_does_not_accept_manual_room_or_expose_saved_room(self):
        from main_gui import Api
        api = object.__new__(Api)
        api._engine = self.engine
        self.engine.room_status = '等待登录'
        self.assertEqual(api.get_state()['roomid'], '')
        self.assertEqual(api.get_state()['room_status'], '等待登录')
        self.engine.settings.get_roomid.assert_not_called()
        self.assertEqual(list(inspect.signature(Api.start_listen).parameters), ['self'])
        with patch('webbrowser.open') as opened:
            self.assertFalse(api.open_room_page())
        opened.assert_not_called()


class RoomLookupTests(unittest.IsolatedAsyncioTestCase):
    async def request(self, data, *, strict=True):
        response = MagicMock()
        response.json = AsyncMock(return_value=data)
        session = MagicMock()
        session.get.return_value.__aenter__ = AsyncMock(return_value=response)
        session.get.return_value.__aexit__ = AsyncMock(return_value=False)
        result = await bili_login.get_user_live_room(session, 123, strict=strict)
        self.assertEqual(session.get.call_args.kwargs['params'], {'mid': 123})
        self.assertEqual(session.get.call_args.kwargs['timeout'].total, 12)
        return result

    async def test_valid_room_and_not_opened(self):
        self.assertEqual(await self.request({'code': 0, 'data': {'roomid': 123456}}), '123456')
        self.assertIsNone(await self.request({'code': 0, 'data': {'roomid': 0}}))

    async def test_strict_lookup_distinguishes_errors_from_no_room(self):
        for data in ({'code': -400, 'data': None}, {'code': 0, 'data': {'roomid': -1}},
                     {'code': 0, 'data': {'roomid': True}}, {'code': 0, 'data': {'roomid': 'invalid'}}):
            with self.subTest(data=data):
                with self.assertRaises(RuntimeError):
                    await self.request(data)
                self.assertIsNone(await self.request(data, strict=False))


if __name__ == '__main__':
    unittest.main()
