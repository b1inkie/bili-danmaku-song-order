"""构建真实onefile更新发起者/正常GUI夹具；不登录、不连接播放器。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _bootstrap import setup
ROOT, OUTPUT = setup()
import importlib.util
import subprocess

fixture = OUTPUT / 'frozen-update-fixture'
fixture.mkdir(parents=True, exist_ok=True)
entry = fixture / 'frozen_main.py'
entry.write_text('''import json, os, sys
from pathlib import Path
import core.version
if '--verify-frozen-network' in sys.argv:
    core.version.VERSION = '0.0.1'
    from core.updater import Updater
    from core.update_protocol import digest
    root = Path(sys.executable).parent
    updater = Updater(root, frozen=True)
    updater.check()
    updater.worker.join(120)
    state = updater.snapshot()
    assert not updater.worker.is_alive() and state['phase'] == 'available', state
    updater.download()
    updater.worker.join(300)
    state = updater.snapshot()
    assert not updater.worker.is_alive() and state['phase'] == 'ready', state
    assert digest(updater.transaction / 'package.zip') == updater.manifest['sha256']
    (root / 'frozen-network.json').write_text(json.dumps({'phase': state['phase'],
        'systemProxyUsed': bool(updater._proxy_for(updater.url)), 'version': state['latest'],
        'signatureVerified': True, 'packageHashVerified': True, 'frozen': sys.frozen}), 'utf-8')
    updater.stop()
elif '--verify-frozen-install' in sys.argv:
    core.version.VERSION = '0.1.2'
    from core.updater import Updater
    root = Path(sys.executable).parent
    tx = Path(sys.argv[sys.argv.index('--verify-frozen-install') + 1])
    (root / 'initiator.json').write_text(json.dumps({'pid': os.getpid(), 'meipass': sys._MEIPASS,
        'frozen': sys.frozen, 'archive': os.environ.get('_PYI_ARCHIVE_FILE'),
        'level': os.environ.get('_PYI_PARENT_PROCESS_LEVEL')}), 'utf-8')
    updater = Updater(root, frozen=True)
    updater.transaction = tx
    updater.state['phase'] = 'ready'
    updater.prepare_install()
else:
    from core.engine import Engine
    from main_gui import Api, main, window_hwnd
    class OfflinePlayer:
        async def status(self): return {'ready': False, 'message': 'Isolated normal GUI verification'}
        async def playlist(self): return {'items': [], 'current': None, 'playing': False}
    class OfflineApi(Api):
        def frontend_ready(self):
            result = super().frontend_ready()
            self._updater.stop()
            hwnd = window_hwnd(self._window)
            (Path(sys.executable).parent / 'normal-started.json').write_text(json.dumps({
                'pid': os.getpid(), 'meipass': sys._MEIPASS, 'version': core.version.VERSION,
                'argv': sys.argv, 'hwnd': hwnd, 'normalMain': True}), 'utf-8')
            return result
    engine = Engine()
    engine.player = OfflinePlayer()
    engine.start = lambda: engine.bus.emit('login', phase='guest')
    root = Path(sys.executable).parent
    main(engine=engine, api=OfflineApi(engine, theme_root=root / 'themes'), storage_path=str(root / 'webview'))
''', 'utf-8')
spec = importlib.util.spec_from_file_location('frozen_fixture_build', ROOT / 'package-exe/build.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
original = subprocess.check_call


def invoke(args):
    args = list(args)
    args[-1] = str(entry)
    # Console bootloader reports missing Python DLL to stderr instead of blocking error dialog.
    args[args.index('--windowed')] = '--console'
    args += ['--paths', str(ROOT)]
    for option, directory in (('--distpath', 'dist'), ('--workpath', 'build'), ('--specpath', 'spec')):
        args[args.index(option) + 1] = str(fixture / directory)
    original(args)


module.subprocess.check_call = invoke
module.build('gui')
