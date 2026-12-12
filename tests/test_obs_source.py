"""OBS 只读来源、稳定链接和状态同步，无真实账号/播放器。"""
import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from core.capture_window import CaptureWindow, PlaylistFeed
from core.obs_source import ObsSource


class ObsSourceTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.capture = CaptureWindow(PlaylistFeed(lambda: {
            'current': '1', 'playing': True, 'account': 'private',
            'items': [{'id': '1', 'name': '<script>test</script>', 'singer': 'artist',
                       'requester': 'viewer', 'cookie': 'private'}]}), lambda: None)
        self.source = ObsSource(self.capture.get_view, self.capture.preferences,
                                path=Path(self.folder.name) / 'obs-source.json', base='')
        self.addCleanup(self.source.close)
        self.url = self.source.info()['url']
        self.state_url = self.url.rsplit('/', 1)[0] + '/state.json'

    def state(self):
        with urlopen(self.state_url, timeout=3) as response:
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            return json.load(response)

    def test_opacity_compact_and_playlist_are_shared_without_summoning_window(self):
        self.assertEqual(self.state()['window']['backgroundOpacity'], 100)
        self.capture.set_background_opacity(40)
        self.capture.set_text_opacity(60)
        self.capture.set_compact(True)
        self.capture.set_theme('light')
        value = self.state()
        self.assertEqual(value['window']['backgroundOpacity'], 40)
        self.assertEqual(value['window']['textOpacity'], 60)
        self.assertTrue(value['window']['compact'])
        self.assertEqual(value['theme'], 'light')
        self.assertEqual(value['snapshot']['items'][0]['name'], '<script>test</script>')
        self.assertIsNone(self.capture._window)
        self.assertNotIn('cookie', json.dumps(value))
        self.assertNotIn('account', json.dumps(value))

    def test_slider_activation_focus_delay_and_fixed_are_shared_over_http(self):
        self.capture.set_background_opacity(80)
        with patch('core.capture_window.time.monotonic', return_value=100) as clock:
            self.capture._set_focused(True)
            self.capture.set_fade_settings(1, 0)
            self.assertTrue(self.state()['window']['autoFade'])
            self.capture._set_focused(False)
            clock.return_value = 100.99
            self.assertEqual(self.state()['window']['effectiveBackgroundOpacity'], 80)
            clock.return_value = 101
            value = self.state()['window']
            self.assertTrue(value['faded'])
            self.assertEqual(value['effectiveBackgroundOpacity'], 0)
            self.assertEqual(value['textOpacity'], 100)
            self.capture._set_focused(True)
            self.assertEqual(self.state()['window']['effectiveBackgroundOpacity'], 80)
            self.capture.set_auto_fade(False)
            self.capture._set_focused(False)
            clock.return_value = 200
            value = self.state()['window']
            self.assertFalse(value['faded'])
            self.assertFalse(value['autoFade'])
            self.assertEqual(value['effectiveBackgroundOpacity'], 80)

    def test_link_survives_source_restart_and_closes_socket(self):
        self.source.close()
        restarted = ObsSource(self.capture.get_view, self.capture.preferences,
                              path=self.source.path, base='')
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.info()['url'], self.url)
        self.assertTrue(self.state()['connected'])

    def test_whitelist_denies_tokens_traversal_configs_and_write_requests(self):
        base = self.url.rsplit('/', 1)[0]
        for url, status in ((base + '/../../config.json', 404), (base + '/config.json', 404),
                            (base.replace('/obs/', '/obs/wrong-') + '/state.json', 403)):
            with self.subTest(url=url):
                with self.assertRaises(HTTPError) as error:
                    urlopen(url, timeout=3)
                self.assertEqual(error.exception.code, status)
        for headers in ({'Host': 'foreign.example'}, {'Origin': 'https://foreign.example'}):
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(self.state_url, headers=headers), timeout=3)
            self.assertEqual(error.exception.code, 403)
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(self.state_url, data=b'{}'), timeout=3)
        self.assertEqual(error.exception.code, 501)

    def test_all_assets_load_with_no_directory_or_arbitrary_file_access(self):
        from core.obs_source import ASSETS
        base = self.url.rsplit('/', 1)[0]
        for asset in ASSETS:
            with urlopen(base + '/' + asset, timeout=3) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("connect-src 'self'", response.headers['Content-Security-Policy'])
        with self.assertRaises(HTTPError):
            urlopen(base + '/', timeout=3)

    def test_custom_theme_response_omits_main_window_text_and_images(self):
        self.capture.theme_manager = types.SimpleNamespace(state=lambda **kw: {
            'id': 'example', 'revision': '1', 'payload': {'assets': {'private': 'image'},
            'config': dict(id='example', colors={}, layout={}, decorations={}, capture={},
                           text={'name': 'private'}, background={'image': 'private'}, character={})}})
        value = self.state()['customTheme']['payload']
        self.assertEqual(value['assets'], {})
        self.assertNotIn('text', value['config'])
        self.assertNotIn('background', value['config'])

    def test_managed_mode_uses_assigned_port_without_extra_server(self):
        managed = ObsSource(self.capture.get_view, self.capture.preferences,
                            path=Path(self.folder.name) / 'managed.json', base='http://127.0.0.1:3004')
        self.addCleanup(managed.close)
        self.assertTrue(managed.info()['url'].startswith('http://127.0.0.1:3004/obs/'))
        self.assertIsNone(managed._server)

    def test_managed_http_route_serves_state_and_keeps_control_protected(self):
        import threading
        from core.managed_service import create_server
        args = types.SimpleNamespace(port=0, instance='offline-test', name='test', service='preview', preview=True)
        context = {}
        server = create_server(args, {'token': 'control-only'}, threading.Event(), context)
        self.addCleanup(server.server_close)
        base = 'http://127.0.0.1:' + str(server.server_port)
        managed = ObsSource(self.capture.get_view, self.capture.preferences,
                            path=Path(self.folder.name) / 'managed-http.json', base=base)
        context['api'] = types.SimpleNamespace(_capture=types.SimpleNamespace(_obs=managed))
        self.addCleanup(managed.close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.shutdown)
        info = managed.info()
        with urlopen(info['url'], timeout=3) as response:
            self.assertIn(b'obs-source.css', response.read())
        with urlopen(info['url'].rsplit('/', 1)[0] + '/state.json', timeout=3) as response:
            self.assertEqual(json.load(response)['window']['backgroundOpacity'], 100)
        with self.assertRaises(HTTPError) as error:
            urlopen(base + '/_portkeeper/identity', timeout=3)
        self.assertEqual(error.exception.code, 403)
        self.assertIsNone(managed._server)


if __name__ == '__main__':
    unittest.main()
