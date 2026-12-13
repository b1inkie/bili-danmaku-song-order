"""Explicit packaged GUI verification. Never loads login settings or connects a player."""
import json
from pathlib import Path
import sys
import threading
import time
import webview
from core.app_dir import get_web_dir
from core.version import VERSION


def check_capture(window):
    """显式深度冒烟：隔离小窗/本机OBS服务，不加载真实设置/账号/播放器。"""
    import tempfile
    from urllib.request import urlopen
    from core.capture_window import CaptureWindow, PlaylistFeed
    from core.obs_source import ObsSource
    from main_gui import apply_round_region
    def wait(check, message):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if check():
                return
            time.sleep(.1)
        details = {'preferences': capture.preferences()}
        child = capture._window
        if child is not None and getattr(child, 'native', None) is not None:
            def inspect(form):
                details.update(containsFocus=bool(form.ContainsFocus), state=str(form.WindowState),
                               focusBound=bool(getattr(child, '_songdesk_focus_bound', False)))
            capture._native(child, inspect)
        raise RuntimeError(message + ': ' + json.dumps(details))
    with tempfile.TemporaryDirectory(prefix='songdesk-release-smoke-') as directory:
        capture = CaptureWindow(PlaylistFeed(lambda: {'current': '1', 'playing': False,
            'items': [{'id': '1', 'name': 'Release verification', 'singer': 'Offline test'}]}), lambda: window)
        capture._obs = ObsSource(capture.get_view, capture.preferences,
                                 path=Path(directory) / 'obs-source.json', base='')
        try:
            assert apply_round_region(window), 'main round region unavailable'
            assert getattr(window, '_songdesk_icon', None) is not None, 'main icon unavailable'
            assert window.evaluate_js("!!document.getElementById('btn-obs-source')&&!document.getElementById('input-roomid')")
            capture.toggle()
            child = capture._window
            wait(lambda: child.events.loaded.is_set(), 'capture window not loaded')
            wait(lambda: child.evaluate_js("document.querySelectorAll('.song').length===1"), 'capture bridge unavailable')
            assert child.native.Region is not None and getattr(child, '_songdesk_icon', None) is not None
            child.resize(300, 280)
            time.sleep(.3)
            assert child.evaluate_js("""(()=>{const ids=['btn-background-opacity','btn-text-opacity','btn-auto-fade','btn-fade-settings','btn-pin','btn-compact','btn-current','btn-obs-source','btn-hide'],rs=ids.map(id=>document.getElementById(id).getBoundingClientRect());return rs.every((r,i)=>r.top===rs[0].top&&r.right<=innerWidth&&r.left>=0&&(!i||r.left>=rs[i-1].right)&&document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)?.closest('button')?.id===ids[i])})()"""), 'toolbar clipped or overlapped'
            child.evaluate_js("document.getElementById('btn-fade-settings').click();document.getElementById('fade-delay-range').value=1;document.getElementById('fade-opacity-range').value=0;document.getElementById('fade-delay-range').dispatchEvent(new Event('input'))")
            wait(lambda: capture.preferences()['autoFade'], 'fade sliders did not enable automatic mode')
            from System import Action
            child.native.Invoke(Action(lambda: child.native.Activate()))
            wait(lambda: capture.preferences()['focused'], 'capture activation unavailable')
            # Windows may refuse foreground activation of an owner while its child is active.
            # Minimize only this test child to guarantee a real OS focus loss (not a mocked event).
            from System.Windows.Forms import FormWindowState
            child.native.Invoke(Action(lambda: setattr(child.native, 'WindowState', FormWindowState.Minimized)))
            window.native.Invoke(Action(lambda: window.native.Activate()))
            wait(lambda: not capture.preferences()['focused'] and capture.preferences()['faded'], 'capture deactivation did not fade')
            wait(lambda: child.evaluate_js("getComputedStyle(document.querySelector('.capture-shell'),'::before').opacity==='0'"), 'capture background did not fade')
            info = capture.obs_source_info()
            with urlopen(info['url'], timeout=5) as response:
                assert b'obs-source.css' in response.read(), 'packaged OBS resources unavailable'
            with urlopen(info['url'].rsplit('/', 1)[0] + '/state.json', timeout=5) as response:
                preferences = json.load(response)['window']
                assert preferences['autoFade'] and preferences['effectiveBackgroundOpacity'] == 0
                assert preferences['textOpacity'] == 100
            child.native.Invoke(Action(lambda: setattr(child.native, 'WindowState', FormWindowState.Normal)))
            child.native.Invoke(Action(lambda: child.native.Activate()))
            wait(lambda: capture.preferences()['focused'] and not capture.preferences()['faded'], 'capture focus did not restore background')
            capture.set_auto_fade(False)
            wait(lambda: child.evaluate_js("getComputedStyle(document.querySelector('.capture-shell'),'::before').opacity==='1'"), 'fixed background did not restore')
            return {'capture': True, 'singleRow300px': True, 'nativeFocusFade': True,
                    'sliderActivation': True, 'obsHttp': True, 'windowIcons': True}
        finally:
            capture.shutdown()


def run():
    class API:
        def get_state(self): return {'roomid':'','account':None,'listening':False}
        def poll_events(self): return []
        def get_playlist(self): return {'items':[],'current':None,'playing':False}
        def player_status(self): return {'ready':False,'message':'Release verification — no player connection'}
        def capture_window_state(self): return {'visible':False}
        def get_blacklist(self): return ''
        def get_queue_policy(self): return {'enabled':False,'maximum':10}
        def update_state(self): return dict(phase='idle',current=VERSION,latest=None,available=False,progress=0,message='离线构建验证',backup=None,notes='',checkedAt=None,frozen=True)
        def frontend_ready(self):
            if '--release-smoke-fail' in sys.argv: return False
            if '--update-health' in sys.argv:
                from core.updater import acknowledge_startup
                acknowledge_startup(sys.argv[sys.argv.index('--update-health')+1])
            return True
    window=webview.create_window('Bili Songdesk — release verification',str(Path(get_web_dir())/'index.html'),js_api=API(),width=1000,height=700,frameless=True,easy_drag=False)
    errors=[]
    report = {'version': VERSION, 'mainBridge': False}
    extended = '--release-smoke-capture' in sys.argv
    def check():
        try:
            for _ in range(100):
                if window.events.loaded.is_set() and window.evaluate_js("!!window.__songdeskFrontendReady"):break
                time.sleep(.1)
            else: raise RuntimeError('packaged frontend bridge not ready')
            assert window.evaluate_js("document.getElementById('update-demo-current').textContent.includes('"+VERSION+"')")
            report['mainBridge'] = True
            if extended:
                report.update(check_capture(window))
            else:
                time.sleep(2)
        except Exception as exc:
            import traceback
            errors.append(str(exc) or repr(exc))
            report['traceback'] = traceback.format_exc()
        finally:window.destroy()
    threading.Thread(target=check,daemon=True).start()
    import tempfile
    from main_gui import release_window_icons
    try:
        with tempfile.TemporaryDirectory(prefix='songdesk-smoke-webview-') as storage:
            webview.start(storage_path=storage)
    finally:
        release_window_icons()
    if '--release-smoke-report' in sys.argv:
        report['errors'] = errors
        target = Path(sys.argv[sys.argv.index('--release-smoke-report') + 1])
        target.write_text(json.dumps(report, indent=2), encoding='utf-8')
    if errors:raise SystemExit(2)
