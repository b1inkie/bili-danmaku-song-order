"""真实onefile发起更新，普通主窗重启，核对新解压目录、可见HWND和进程存活。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _bootstrap import setup
ROOT, OUTPUT = setup()
import argparse
import ctypes
from ctypes import wintypes
import json
import os
import shutil
import subprocess
import time
import uuid
from core.update_protocol import FILES, digest, unpack_package
from core.version import VERSION, EXE_NAME
from tools.make_release import package_release


def read_json(path):
    try:
        return json.loads(path.read_text('utf-8-sig'))
    except (OSError, ValueError):
        return None


def verify(executable, expect_broken=False):
    folder = OUTPUT / 'frozen-restart' / (('before-' if expect_broken else 'after-') + uuid.uuid4().hex[:8])
    folder.mkdir(parents=True)
    target = folder / EXE_NAME
    for name in FILES:
        shutil.copyfile(executable if name == EXE_NAME else ROOT / name, folder / name)
    sentinels = {'config.json': b'{"cookies":{},"test-only":"unchanged"}',
                 'song_blacklist.txt': b'test-blacklist',
                 'obs-source-sentinel.txt': b'unchanged'}
    for name, data in sentinels.items():
        (folder / name).write_bytes(data)
    package_dir = folder / 'signed-fixture'
    package = package_release(target, package_dir, 'Isolated frozen caller restart verification, never publish')
    manifest = read_json(package_dir / 'latest.json')
    tx = folder / '.update' / uuid.uuid4().hex
    unpack_package(package, tx / 'staged', manifest)
    for name in ('latest.json', 'latest.json.sig'):
        shutil.copyfile(package_dir / name, tx / name)
    log = (folder / 'initiator.log').open('wb')
    environment = os.environ.copy()
    # Start this initial EXE independently; the helper must handle inherited state itself.
    environment['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    environment['BILI_SONGDESK_DATA_DIR'] = str(folder)
    environment.pop('BILI_SONGDESK_WEB_URL', None)
    process = subprocess.Popen([str(target), '--verify-frozen-install', str(tx)], cwd=folder,
                               env=environment, stdout=log, stderr=subprocess.STDOUT,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    started = None
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    state = None
    result = {}
    try:
        deadline = time.monotonic() + 110
        while time.monotonic() < deadline:
            state = read_json(tx / 'state.json')
            started = read_json(folder / 'normal-started.json')
            if state and state.get('phase') in ('complete', 'failed', 'restored', 'needs-attention'):
                break
            time.sleep(.2)
        else:
            raise AssertionError(('helper timeout', state))
        initial = read_json(folder / 'initiator.json')
        assert initial and initial['frozen'] and initial['archive'], initial
        if expect_broken:
            assert state['phase'] != 'complete', ('original bug did not reproduce', state, started)
            result = {'reproduced': True, 'state': state, 'newWindow': started}
        else:
            assert state['phase'] == 'complete', (state, started)
            assert started and started['normalMain'], started
            assert '--release-smoke-test' not in started['argv'], started
            assert '--update-health' in started['argv'], started
            assert started['meipass'] != initial['meipass'], (initial, started)
            assert Path(started['meipass']).is_dir(), started
            time.sleep(4)
            assert user32.IsWindowVisible(started['hwnd']), 'new normal window is not visible after update'
            from core.managed_lifecycle import process_identity
            assert process_identity(started['pid']) is not None, 'new GUI exited after health ACK'
            assert digest(target) == manifest['exeSha256']
            for name, data in sentinels.items():
                assert (folder / name).read_bytes() == data, name
            result = {'normalMain': True, 'visibleAfterUpdate': True, 'survivedAfterAck': True,
                      'newExtractionDirectory': True, 'testMode': read_json(tx / 'plan.json')['testMode'],
                      'state': state, 'userDataUnchanged': True}
        print(('REPRODUCED' if expect_broken else 'PASS') + ': real frozen caller -> helper -> normal visible GUI; ' + json.dumps(result), flush=True)
    finally:
        started = read_json(folder / 'normal-started.json') or started
        if started and user32.IsWindowVisible(started['hwnd']):
            user32.PostMessageW(started['hwnd'], 0x0010, 0, 0)
            from core.managed_lifecycle import process_identity
            for _ in range(100):
                if process_identity(started['pid']) is None:
                    break
                time.sleep(.1)
        if process.poll() is None:
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)], capture_output=True)
        process.wait(timeout=15)
        log.close()
        # Only exact executable copies owned by this test; do not touch any real instance.
        command = "$target='" + str(target).replace("'", "''") + "'; Get-CimInstance Win32_Process | Where-Object {$_.ExecutablePath -eq $target} | ForEach-Object {Stop-Process -Id $_.ProcessId -Force}"
        subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', command], capture_output=True)
        (OUTPUT / ('frozen-restart-before.json' if expect_broken else 'frozen-restart-after.json')).write_text(
            json.dumps({'directory': str(folder), 'result': result, 'state': state}, indent=2), 'utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--exe', type=Path, default=OUTPUT / 'frozen-update-fixture/dist' / EXE_NAME)
    parser.add_argument('--expect-broken', action='store_true')
    args = parser.parse_args()
    verify(args.exe.resolve(), args.expect_broken)
