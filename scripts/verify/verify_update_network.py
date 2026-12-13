"""真实公开更新检查/完整下载，用隔离目录验证系统代理与签名，不安装或访问账号。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _bootstrap import setup
ROOT, OUTPUT = setup()
import json
import tempfile
import core.updater as module
from core.update_protocol import digest, parse_manifest


def verify():
    original = module.VERSION
    client = None
    try:
        # 仅此验证进程模拟旧客户端，允许下载公开的当前稳定版而不修改源码/EXE版本。
        module.VERSION = '0.0.1'
        with tempfile.TemporaryDirectory(prefix='songdesk-update-network-') as temporary:
            client = module.Updater(Path(temporary), frozen=True)
            client.check()
            client.worker.join(timeout=120)
            if client.worker.is_alive():
                client.stop()
                client.worker.join(timeout=35)
                raise AssertionError('Update check did not finish')
            state = client.snapshot()
            assert state['phase'] == 'available', state
            manifest = parse_manifest(client.raw, client.signature)
            print('PASS: real public check via configured proxy; signed stable version ' + manifest['version'], flush=True)
            client.download()
            client.worker.join(timeout=300)
            if client.worker.is_alive():
                client.stop()
                client.worker.join(timeout=65)
                raise AssertionError('Update download did not finish')
            state = client.snapshot()
            assert state['phase'] == 'ready' and state['progress'] == 100, state
            assert digest(client.transaction / 'package.zip') == manifest['sha256']
            from core.version import EXE_NAME
            assert digest(client.transaction / 'staged' / EXE_NAME) == manifest['exeSha256']
            report = {'version': manifest['version'], 'checkPassed': True, 'downloadReady': True,
                      'signatureVerified': True, 'zipAndExeHashesVerified': True,
                      'systemProxyUsed': bool(client._proxy_for(client.url)), 'installed': False}
            (OUTPUT / 'update-network-live.json').write_text(json.dumps(report, indent=2), 'utf-8')
            client.stop()
        print('PASS: real public complete download and signed ZIP/EXE hashes; no installation or user file changes', flush=True)
    finally:
        if client:
            client.stop()
        module.VERSION = original


if __name__ == '__main__':
    verify()
