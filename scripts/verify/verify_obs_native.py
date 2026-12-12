"""隔离便携 OBS 实测浏览器源合成；不读取/修改用户 OBS 场景与配置。"""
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
import secrets
import shutil
import socket
import subprocess
import time
import aiohttp
from PIL import Image
from core.capture_window import CaptureWindow, PlaylistFeed
from core.obs_source import ObsSource


async def verify():
    original = Path(r'D:\SOFT\obs-studio')
    portable = OUTPUT / 'obs-portable-alpha-copy'
    if portable.exists():
        raise RuntimeError('Previous isolated OBS folder exists; inspect before rerun')
    portable.mkdir()
    process = None
    capture = CaptureWindow(PlaylistFeed(lambda: {'current': '1', 'playing': True,
        'items': [{'id': '1', 'name': 'OBS alpha test', 'singer': 'Test artist'}]}), lambda: None)
    source = ObsSource(capture.get_view, capture.preferences, path=portable / 'obs-source.json', base='')
    try:
        for directory in ('data', 'obs-plugins'):
            subprocess.run(['cmd', '/c', 'mklink', '/J', str(portable / directory), str(original / directory)],
                           check=True, capture_output=True)
        binary = portable / 'bin/64bit'
        binary.mkdir(parents=True)
        for item in (original / 'bin/64bit').iterdir():
            if item.is_dir():
                subprocess.run(['cmd', '/c', 'mklink', '/J', str(binary / item.name), str(item)], check=True, capture_output=True)
            else:
                shutil.copyfile(item, binary / item.name)
        (portable / 'portable_mode.txt').touch()
        config = portable / 'config/obs-studio'
        config.mkdir(parents=True)
        (config / 'global.ini').write_text('[General]\nLastVersion=537001986\nFirstRun=true\n\n[Basic]\nProfile=Alpha Test\nProfileDir=AlphaTest\nSceneCollection=Alpha Test\nSceneCollectionFile=AlphaTest\n', 'utf-8')
        (config / 'user.ini').write_text('[General]\nFirstRun=true\nConfirmOnExit=false\n\n[Basic]\nProfile=Alpha Test\nProfileDir=AlphaTest\nSceneCollection=Alpha Test\nSceneCollectionFile=AlphaTest\n\n[BasicWindow]\nPreviewEnabled=true\n', 'utf-8')
        plugin = config / 'plugin_config/obs-websocket'
        plugin.mkdir(parents=True)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
        password = secrets.token_urlsafe(24)
        (plugin / 'config.json').write_text(json.dumps({'server_enabled': True, 'server_port': port,
            'auth_required': True, 'server_password': password, 'first_load': False, 'alerts_enabled': False}), 'utf-8')
        url = source.info()['url']
        # 预置完整测试档案，避免首次启动的自动配置/新场景对话框阻塞UI。
        profile = config / 'basic/profiles/AlphaTest'
        profile.mkdir(parents=True)
        (profile / 'basic.ini').write_text('[General]\nName=Alpha Test\n\n[Video]\nBaseCX=420\nBaseCY=620\nOutputCX=420\nOutputCY=620\nFPSType=0\nFPSCommon=30\n\n[Audio]\nSampleRate=48000\nChannelSetup=Stereo\n', 'utf-8')
        scenes = config / 'basic/scenes'
        scenes.mkdir(parents=True)
        browser_source = {'name': 'Songdesk Browser', 'id': 'browser_source', 'versioned_id': 'browser_source',
            'settings': {'url': url, 'width': 420, 'height': 620, 'shutdown': False, 'reroute_audio': False,
                         'css': 'body { margin: 0; background: rgba(0,0,0,0); overflow: hidden; }'},
            'enabled': True, 'volume': 0, 'mixers': 0}
        scene = {'name': 'Alpha Verification', 'id': 'scene', 'versioned_id': 'scene', 'settings': {
            'id_counter': 1, 'custom_size': False, 'items': [{'name': 'Songdesk Browser', 'visible': True,
                'locked': False, 'rot': 0, 'pos': {'x': 0, 'y': 0}, 'scale': {'x': 1, 'y': 1},
                'align': 5, 'bounds_type': 0, 'bounds_align': 0, 'bounds': {'x': 0, 'y': 0}, 'id': 1}]},
            'canvas_uuid': '6c69626f-6273-4c00-9d88-c5136d61696e', 'enabled': True}
        (scenes / 'AlphaTest.json').write_text(json.dumps({'name': 'Alpha Test', 'sources': [browser_source, scene],
            'groups': [], 'scene_order': [{'name': 'Alpha Verification'}], 'current_scene': 'Alpha Verification',
            'current_program_scene': 'Alpha Verification', 'canvases': [], 'current_transition': 'Fade',
            'transition_duration': 300, 'transitions': [], 'quick_transitions': [], 'modules': {}}), 'utf-8')
        process = subprocess.Popen([str(binary / 'obs64.exe'), '--portable', '--multi', '--disable-updater',
            '--disable-shutdown-check', '--disable-missing-files-check', '--profile', 'Alpha Test', '--collection', 'Alpha Test'],
            cwd=binary, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        async with aiohttp.ClientSession() as session:
            websocket = None
            for _ in range(150):
                try:
                    websocket = await session.ws_connect(f'ws://127.0.0.1:{port}')
                    break
                except aiohttp.ClientError:
                    if process.poll() is not None:
                        raise RuntimeError('Isolated OBS exited')
                    await asyncio.sleep(.2)
            if websocket is None:
                raise RuntimeError('Isolated OBS WebSocket did not start')
            async with websocket:
                hello = await websocket.receive_json(timeout=8)
                import hashlib
                auth = hello['d']['authentication']
                secret = base64.b64encode(hashlib.sha256((password + auth['salt']).encode()).digest()).decode()
                answer = base64.b64encode(hashlib.sha256((secret + auth['challenge']).encode()).digest()).decode()
                await websocket.send_json({'op': 1, 'd': {'rpcVersion': 1, 'authentication': answer, 'eventSubscriptions': 0}})
                identified = await websocket.receive_json(timeout=8)
                assert identified['op'] == 2, identified
                serial = 0
                async def call(kind, data=None):
                    nonlocal serial
                    serial += 1
                    await websocket.send_json({'op': 6, 'd': {'requestType': kind, 'requestId': str(serial), 'requestData': data or {}}})
                    while True:
                        response = await websocket.receive_json(timeout=20)
                        if response.get('op') == 7 and response['d']['requestId'] == str(serial):
                            result = response['d']
                            if not result['requestStatus']['result']:
                                raise RuntimeError(result)
                            return result.get('responseData', {})
                # WebSocket 会早于场景/UI初始化就绪；等待真实场景查询成功。
                for attempt in range(100):
                    try:
                        await call('GetSceneList')
                        break
                    except RuntimeError as exc:
                        if "207" not in str(exc) or attempt == 99:
                            raise
                        await asyncio.sleep(.2)
                await asyncio.sleep(3)
                inputs = await call('GetInputList')
                assert any(item['inputName'] == 'Songdesk Browser' for item in inputs['inputs']), inputs
                results = []
                for opacity in (100, 70, 40, 0, 100):
                    capture.set_background_opacity(opacity)
                    await asyncio.sleep(2 if opacity != 100 else 5)
                    result = await call('GetSourceScreenshot', {'sourceName': 'Songdesk Browser', 'imageFormat': 'png',
                        'imageWidth': 420, 'imageHeight': 620})
                    png = base64.b64decode(result['imageData'].split(',', 1)[1])
                    image = Image.open(io.BytesIO(png)).convert('RGBA')
                    alpha = image.getpixel((210, 610))[3]
                    corner = image.getpixel((0, 0))[3]
                    assert abs(alpha - round(opacity * 2.55)) <= 2, (opacity, alpha)
                    assert corner == 0, (opacity, corner)
                    (OUTPUT / f'obs-native-alpha-{opacity}.png').write_bytes(png)
                    results.append({'opacity': opacity, 'alpha': alpha, 'corner': corner})
                capture.set_background_opacity(0)
                for opacity in (100, 60, 0, 100):
                    capture.set_text_opacity(opacity)
                    await asyncio.sleep(1.2)
                    result = await call('GetSourceScreenshot', {'sourceName': 'Songdesk Browser', 'imageFormat': 'png',
                        'imageWidth': 420, 'imageHeight': 620})
                    image = Image.open(io.BytesIO(base64.b64decode(result['imageData'].split(',', 1)[1]))).convert('RGBA')
                    alpha = max(image.crop((32, 30, 390, 110)).getchannel('A').getdata())
                    assert abs(alpha - round(opacity * 2.55)) <= 2, ('text', opacity, alpha)
                    assert image.getpixel((210, 610))[3] == 0
                    results.append({'textOpacity': opacity, 'text_alpha': alpha})
                capture.set_background_opacity(80)
                capture._set_focused(True)
                capture.set_fade_settings(1, 0)
                assert capture.preferences()['autoFade'], 'slider changes must enable fade'
                capture._set_focused(False)
                await asyncio.sleep(2)
                result = await call('GetSourceScreenshot', {'sourceName': 'Songdesk Browser', 'imageFormat': 'png',
                    'imageWidth': 420, 'imageHeight': 620})
                image = Image.open(io.BytesIO(base64.b64decode(result['imageData'].split(',', 1)[1]))).convert('RGBA')
                assert image.getpixel((210, 610))[3] == 0
                assert max(image.crop((32, 30, 390, 110)).getchannel('A').getdata()) == 255
                capture.set_auto_fade(False)
                await asyncio.sleep(1)
                result = await call('GetSourceScreenshot', {'sourceName': 'Songdesk Browser', 'imageFormat': 'png',
                    'imageWidth': 420, 'imageHeight': 620})
                image = Image.open(io.BytesIO(base64.b64decode(result['imageData'].split(',', 1)[1]))).convert('RGBA')
                assert abs(image.getpixel((210, 610))[3] - 204) <= 1
                (OUTPUT / 'obs-native-report.json').write_text(json.dumps(results, indent=2), 'utf-8')
                print('PASS: isolated OBS split background/text alpha incl 0%; focus delay and fixed restore; no user scene changes', flush=True)
    finally:
        source.close()
        if process and process.poll() is None:
            subprocess.run(['powershell', '-NoProfile', '-Command', f'$p=Get-Process -Id {process.pid}; $p.CloseMainWindow() | Out-Null'], capture_output=True)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)], capture_output=True)
                process.wait(timeout=10)
        logs = portable / 'config/obs-studio/logs'
        if logs.exists():
            for log in logs.glob('*.txt'):
                shutil.copyfile(log, OUTPUT / 'obs-native-startup.log')
        # shutil removes junctions without traversing their targets on supported Python.
        shutil.rmtree(portable)


if __name__ == '__main__':
    asyncio.run(verify())
