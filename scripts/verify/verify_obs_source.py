"""用独立无头 Edge 验证 OBS 网页源实际 PNG alpha，不操作用户 OBS/播放器。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _bootstrap import setup
ROOT, OUTPUT = setup()
import asyncio
import base64
import io
import json
import os
import subprocess
import tempfile
import types
import aiohttp
from PIL import Image
from core.capture_window import CaptureWindow, PlaylistFeed
from core.obs_source import ObsSource


async def verify():
    edge = Path(os.environ.get('PROGRAMFILES(X86)', r'C:\Program Files (x86)')) / 'Microsoft/Edge/Application/msedge.exe'
    connected = True
    snapshot = {'current': '1', 'playing': True, 'items': [
        {'id': str(i), 'name': '<script>test</script> 歌曲 ' + str(i), 'singer': '测试歌手', 'requester': '测试观众'}
        for i in range(1, 8)]}
    def fetch():
        if not connected:
            raise RuntimeError('offline')
        return snapshot
    capture = CaptureWindow(PlaylistFeed(fetch, ttl=0), lambda: None)
    results = []
    with tempfile.TemporaryDirectory(prefix='songdesk-obs-') as folder:
        directory = Path(folder)
        source = ObsSource(capture.get_view, capture.preferences, path=directory / 'obs-source.json', base='')
        browser = None
        try:
            url = source.info()['url']
            browser = subprocess.Popen([str(edge), '--headless=new', '--no-first-run', '--no-default-browser-check',
                '--disable-background-networking', '--remote-debugging-port=0', '--remote-allow-origins=http://127.0.0.1',
                '--user-data-dir=' + str(directory / 'edge'), 'about:blank'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            portfile = directory / 'edge/DevToolsActivePort'
            for _ in range(100):
                if portfile.exists():
                    break
                if browser.poll() is not None:
                    raise RuntimeError('Headless Edge exited')
                await asyncio.sleep(.1)
            port = portfile.read_text().splitlines()[0]
            async with aiohttp.ClientSession() as session:
                async with session.get(f'http://127.0.0.1:{port}/json/list') as response:
                    targets = await response.json()
                target = next(item for item in targets if item['type'] == 'page')
                async with session.ws_connect(target['webSocketDebuggerUrl']) as websocket:
                    serial = 0
                    async def call(method, params=None):
                        nonlocal serial
                        serial += 1
                        await websocket.send_json({'id': serial, 'method': method, 'params': params or {}})
                        while True:
                            data = await websocket.receive_json(timeout=10)
                            if data.get('id') == serial:
                                if 'error' in data:
                                    raise RuntimeError(data['error'])
                                return data.get('result', {})
                    async def evaluate(expression):
                        result = await call('Runtime.evaluate', {'expression': expression, 'returnByValue': True})
                        if result.get('exceptionDetails'):
                            raise RuntimeError(result['exceptionDetails'])
                        return result.get('result', {}).get('value')
                    async def until(expression):
                        for _ in range(60):
                            if await evaluate(expression):
                                return
                            await asyncio.sleep(.1)
                        raise AssertionError(expression)
                    await call('Emulation.setDeviceMetricsOverride', {'width': 420, 'height': 620, 'deviceScaleFactor': 1, 'mobile': False})
                    await call('Emulation.setDefaultBackgroundColorOverride', {'color': {'r': 0, 'g': 0, 'b': 0, 'a': 0}})
                    await call('Page.navigate', {'url': url})
                    await until("document.documentElement.dataset.obsReady==='true'&&document.querySelectorAll('.song').length===7")
                    await evaluate("window.__errors=[];window.addEventListener('error',e=>window.__errors.push(e.message))")
                    assert await evaluate("getComputedStyle(document.body).backgroundColor") == 'rgba(0, 0, 0, 0)'
                    assert await evaluate("getComputedStyle(document.querySelector('.capture-toolbar')).display") == 'none'
                    assert await evaluate("document.querySelectorAll('#songs script').length") == 0
                    async def screenshot():
                        image_data = await call('Page.captureScreenshot', {'format': 'png'})
                        return Image.open(io.BytesIO(base64.b64decode(image_data['data']))).convert('RGBA')
                    for opacity in (100, 70, 40, 0, 100):
                        capture.set_background_opacity(opacity)
                        await until(f"Number(getComputedStyle(document.querySelector('.capture-shell'),'::before').opacity)==={opacity / 100}")
                        image = await screenshot()
                        corner = image.getpixel((0, 0))[3]
                        middle = image.getpixel((210, 610))[3]
                        assert corner == 0, (opacity, corner)
                        assert abs(middle - round(opacity / 100 * 255)) <= 1, (opacity, middle)
                        image.save(OUTPUT / f'obs-background-alpha-{opacity}.png')
                        results.append({'backgroundOpacity': opacity, 'background_alpha': middle, 'corner_alpha': corner})
                    capture.set_background_opacity(0)
                    await until("getComputedStyle(document.querySelector('.capture-shell'),'::before').opacity==='0'")
                    text_box = await evaluate("(()=>{const r=document.getElementById('current-name').getBoundingClientRect();return [Math.floor(r.left),Math.floor(r.top),Math.ceil(r.right),Math.ceil(r.bottom)]})()")
                    for opacity in (100, 60, 0, 100):
                        capture.set_text_opacity(opacity)
                        await until(f"Number(getComputedStyle(document.getElementById('current-name')).opacity)==={opacity / 100}")
                        image = await screenshot()
                        alpha = max(image.crop(tuple(text_box)).getchannel('A').getdata())
                        assert abs(alpha - round(opacity * 2.55)) <= 1, (opacity, alpha)
                        assert image.getpixel((210, 610))[3] == 0
                        image.save(OUTPUT / f'obs-text-alpha-{opacity}.png')
                        results.append({'textOpacity': opacity, 'text_alpha': alpha})
                    capture.set_background_opacity(80)
                    capture._set_focused(True)
                    capture.set_fade_settings(1, 0)
                    assert capture.preferences()['autoFade'], 'slider changes must enable fade'
                    await until("getComputedStyle(document.querySelector('.capture-shell'),'::before').opacity==='0.8'")
                    capture._set_focused(False)
                    await until("document.body.dataset.faded==='true'")
                    assert (await screenshot()).getpixel((210, 610))[3] == 0
                    assert await evaluate("getComputedStyle(document.getElementById('current-name')).opacity") == '1'
                    capture._set_focused(True)
                    await until("document.body.dataset.faded==='false'&&getComputedStyle(document.querySelector('.capture-shell'),'::before').opacity==='0.8'")
                    capture.set_auto_fade(False)
                    capture._set_focused(False)
                    await asyncio.sleep(1.2)
                    assert not capture.preferences()['faded']
                    capture.set_background_opacity(100)
                    capture.set_compact(True)
                    capture.set_theme('light')
                    await until("document.body.dataset.compact==='true'&&document.documentElement.dataset.theme==='light'")
                    assert await evaluate("getComputedStyle(document.querySelector('.song-detail')).display") == 'none'
                    config = {'id': 'alpha-test', 'colors': {'background': '#112233', 'card': '#223344', 'input': '#334455',
                        'text': '#ffffff', 'secondary': '#dddddd', 'muted': '#aaaaaa', 'accent': '#fb7299', 'border': '#777777',
                        'button': '#555555', 'buttonText': '#ffffff'}, 'layout': {'cardOpacity': .8},
                        'decorations': {'glow': .1, 'fade': .2},
                        'capture': {'background': '#112233', 'card': '#223344', 'fontSize': 18, 'compact': False}}
                    capture.theme_manager = types.SimpleNamespace(state=lambda **kwargs: {'id': 'alpha-test', 'revision': 'new',
                                                                                       'payload': {'config': config, 'assets': {}}})
                    await until("document.documentElement.dataset.customTheme==='alpha-test'")
                    assert await evaluate("getComputedStyle(document.querySelector('.capture-shell'),'::before').backgroundColor") == 'rgb(17, 34, 51)' 
                    capture.theme_manager = None
                    capture.set_compact(False)
                    snapshot['playing'] = False
                    await until("document.getElementById('current-state').textContent==='已暂停'")
                    connected = False
                    await until("document.getElementById('current-state').textContent.includes('上次播放')")
                    assert await evaluate("document.querySelectorAll('.song').length") == 7
                    connected = True
                    snapshot['current'] = '2'
                    snapshot['playing'] = True
                    await until("document.querySelector('[aria-current=true]').dataset.songId==='2'&&document.body.dataset.playing==='true'")
                    for width, height in ((300, 280), (420, 620), (700, 850)):
                        await call('Emulation.setDeviceMetricsOverride', {'width': width, 'height': height, 'deviceScaleFactor': 1, 'mobile': False})
                        assert await evaluate("document.documentElement.scrollWidth===innerWidth&&document.getElementById('songs').getBoundingClientRect().height>35")
                    assert await evaluate('window.__errors') == []
                    await call('Browser.close')
            browser.wait(timeout=10)
        finally:
            source.close()
            if browser and browser.poll() is None:
                subprocess.run(['taskkill', '/F', '/T', '/PID', str(browser.pid)], capture_output=True)
                browser.wait(timeout=10)
    report = {'alpha': results, 'splitOpacity': True, 'focusFadeAndFixed': True, 'playlist': True, 'theme': True, 'compact': True, 'reconnect': True, 'layouts': 3}
    (OUTPUT / 'obs-source-report.json').write_text(json.dumps(report, indent=2), 'utf-8')
    print('PASS: real PNG background alpha 100/70/40/0%; independent text 100/60/0%; focus fade/fixed; transparent corners; playlist/theme/compact; reconnect; 3 layouts', flush=True)


if __name__ == '__main__':
    asyncio.run(verify())
