"""隔离onefile网络夹具：实际读取系统代理、公开签名检查和完整下载，不安装。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _bootstrap import setup
ROOT, OUTPUT = setup()
import json
import os
import shutil
import subprocess
import tempfile
from core.version import EXE_NAME


def verify():
    source = OUTPUT / 'frozen-update-fixture/dist' / EXE_NAME
    assert source.is_file(), 'Build frozen update fixture first'
    with tempfile.TemporaryDirectory(prefix='songdesk-frozen-network-') as temporary:
        folder = Path(temporary)
        executable = folder / EXE_NAME
        shutil.copyfile(source, executable)
        environment = os.environ.copy()
        environment['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
        environment['BILI_SONGDESK_DATA_DIR'] = str(folder)
        environment.pop('BILI_SONGDESK_WEB_URL', None)
        process = subprocess.Popen([str(executable), '--verify-frozen-network'], cwd=folder,
                                   env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            stdout, stderr = process.communicate(timeout=450)
            assert process.returncode == 0, (process.returncode, stderr.decode('utf-8', errors='replace'))
            report = json.loads((folder / 'frozen-network.json').read_text('utf-8'))
            assert report['frozen'] and report['phase'] == 'ready' and report['signatureVerified'] and report['packageHashVerified'], report
            (OUTPUT / 'frozen-network-live.json').write_text(json.dumps(report, indent=2), 'utf-8')
        finally:
            if process.poll() is None:
                subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)], capture_output=True)
                process.wait(timeout=15)
    print('PASS: real onefile reads system proxy, verifies public signature and complete package hash; no installation', flush=True)


if __name__ == '__main__':
    verify()
