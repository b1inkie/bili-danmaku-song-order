"""启动隔离复制的真实EXE，仅显式冒烟模式，不登录、不操作播放器。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _bootstrap import setup
ROOT, OUTPUT = setup()
import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
from core.version import EXE_NAME, VERSION
from core.managed_lifecycle import process_handles


def verify(exe):
    report = OUTPUT / f'release-v{VERSION}-exe-smoke.json'
    report.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix='songdesk-exe-smoke-') as temporary:
        directory = Path(temporary)
        executable = directory / EXE_NAME
        shutil.copyfile(exe, executable)
        before = {p.name for p in directory.iterdir()}
        environment = os.environ.copy()
        for key in ('BILI_SONGDESK_DATA_DIR', 'BILI_SONGDESK_WEB_URL'):
            environment.pop(key, None)
        process = subprocess.Popen([str(executable), '--release-smoke-test', '--release-smoke-capture',
                                    '--release-smoke-report', str(report)], cwd=directory, env=environment)
        kernel, handles = None, []
        try:
            time.sleep(3)
            if process.poll() is None:
                kernel, handles = process_handles(process.pid)
            code = process.wait(timeout=100)
            if code:
                details = report.read_text('utf-8') if report.exists() else 'no report'
                raise AssertionError((code, details))
            value = json.loads(report.read_text('utf-8'))
            assert value['version'] == VERSION and value['errors'] == [], value
            for key in ('mainBridge', 'capture', 'singleRow300px', 'nativeFocusFade',
                        'sliderActivation', 'obsHttp', 'windowIcons'):
                assert value[key] is True, (key, value)
            assert {p.name for p in directory.iterdir()} == before, 'smoke wrote user files beside EXE'
            for handle in handles:
                assert kernel.WaitForSingleObject(handle, 15000) == 0, 'smoke descendant remained alive'
        finally:
            if process.poll() is None:
                subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)], capture_output=True)
                process.wait(timeout=15)
            if kernel:
                for handle in handles:
                    kernel.CloseHandle(handle)
    print(f'PASS: real EXE v{VERSION}; main/capture icons+300px toolbar; slider activation+native focus fade; OBS HTTP; no user files/processes', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--exe', type=Path, default=ROOT / 'package-exe/dist' / EXE_NAME)
    args = parser.parse_args()
    verify(args.exe.resolve())
