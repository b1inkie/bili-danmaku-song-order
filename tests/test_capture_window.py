"""捕捉小窗离线测试，不登录、不连接真实播放器。"""
import concurrent.futures
import types
import unittest
from unittest.mock import Mock, patch

from core.capture_window import CaptureWindow, PlaylistFeed, CaptureApi


SNAPSHOT = {"current": "1", "playing": True, "items": [
    {"id": "1", "name": "测试歌曲", "singer": "歌手", "requester": "观众"}]}


class Event:
    def __init__(self): self.callbacks = []
    def __iadd__(self, callback): self.callbacks.append(callback); return self
    def fire(self, *args):
        for callback in self.callbacks: callback(*args)


class Window:
    def __init__(self, **kwargs):
        self.width, self.height = kwargs["width"], kwargs["height"]
        self.events = types.SimpleNamespace(closed=Event(), shown=Event(), resized=Event())
        self.native = types.SimpleNamespace(InvokeRequired=False, Opacity=1.0, TopMost=False,
                                            ContainsFocus=True, Activated=Event(), Deactivate=Event())
        self.resize = Mock()
        self.hide, self.show, self.restore, self.move = Mock(), Mock(), Mock(), Mock()
        self.destroy = Mock(side_effect=self.events.closed.fire)


class FeedTests(unittest.TestCase):
    def test_two_readers_share_one_fetch_and_cannot_mutate_cache(self):
        fetch = Mock(return_value=SNAPSHOT)
        feed = PlaylistFeed(fetch)
        with concurrent.futures.ThreadPoolExecutor() as pool:
            results = list(pool.map(lambda _: feed.read(), range(5)))
        fetch.assert_called_once()
        results[0]["snapshot"]["items"].clear()
        self.assertEqual(len(feed.read()["snapshot"]["items"]), 1)

    def test_disconnect_marks_snapshot_stale(self):
        feed = PlaylistFeed(Mock(side_effect=[SNAPSHOT, RuntimeError("offline")]), ttl=0)
        self.assertTrue(feed.read()["connected"])
        view = feed.read()
        self.assertFalse(view["connected"])
        self.assertEqual(view["snapshot"], SNAPSHOT)
        self.assertIn("上次歌单", view["message"])

    def test_initial_failure_does_not_invent_playlist(self):
        view = PlaylistFeed(Mock(side_effect=RuntimeError("offline"))).read()
        self.assertIsNone(view["snapshot"])
        self.assertFalse(view["connected"])

    def test_action_publishes_latest_snapshot(self):
        fetch = Mock(return_value=SNAPSHOT)
        feed = PlaylistFeed(fetch)
        feed.publish({**SNAPSHOT, "playing": False})
        self.assertFalse(feed.read()["snapshot"]["playing"])
        fetch.assert_not_called()


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.factory = Mock(side_effect=lambda *args, **kwargs: Window(**kwargs))
        self.owner = types.SimpleNamespace(x=-1200, y=100)
        self.screens = [types.SimpleNamespace(x=0, y=0, width=1920, height=1080),
                        types.SimpleNamespace(x=-1600, y=0, width=1600, height=900)]
        self.feed = PlaylistFeed(Mock(return_value=SNAPSHOT))
        self.controller = CaptureWindow(self.feed, lambda: self.owner, self.factory, lambda: self.screens)

    def test_create_hide_show_reuses_window_and_title(self):
        self.assertTrue(self.controller.toggle()["visible"])
        window = self.controller._window
        self.assertEqual(self.factory.call_args.args[0], CaptureWindow.TITLE)
        self.assertTrue(self.factory.call_args.kwargs["frameless"])
        self.assertNotIn("transparent", self.factory.call_args.kwargs)
        self.assertFalse(self.controller.toggle()["visible"])
        window.hide.assert_called_once()
        self.assertTrue(self.controller.toggle()["visible"])
        window.show.assert_called_once()
        self.factory.assert_called_once()

    def test_reset_uses_owner_screen_preserves_size(self):
        self.controller.toggle()
        w = self.controller._window
        w.width, w.height = 500, 400
        self.controller.reset_position()
        x, y = w.move.call_args.args
        self.assertTrue(-1600 <= x <= -500)
        self.assertTrue(0 <= y <= 500)
        self.assertEqual((w.width, w.height), (500, 400))

    def test_reset_before_creation_does_not_summon(self):
        self.assertFalse(self.controller.reset_position()["visible"])
        self.factory.assert_not_called()

    def test_closed_window_can_be_created_again(self):
        self.controller.toggle()
        old = self.controller._window
        old.events.closed.fire()
        self.assertFalse(self.controller.state()["visible"])
        self.controller.toggle()
        new = self.controller._window
        self.assertIsNot(new, old)
        old.events.closed.fire()
        self.assertIs(self.controller._window, new)

    def test_shutdown_destroys_hidden_child_and_blocks_new_windows(self):
        self.controller.toggle()
        w = self.controller._window
        self.controller.toggle()
        self.controller.shutdown()
        w.destroy.assert_called_once()
        self.assertFalse(self.controller.toggle()["visible"])
        self.factory.assert_called_once()

    def test_capture_bridge_only_exposes_read_data(self):
        api = CaptureApi(self.controller, self.feed)
        self.assertEqual({name for name in dir(api) if not name.startswith("_")},
                         {"get_view", "get_preferences", "set_background_opacity", "set_text_opacity", "set_auto_fade", "set_fade_settings", "set_pinned", "set_compact", "hide_window", "get_geometry", "resize_window", "get_obs_source", "copy_obs_source"})
        self.controller.set_theme("haruka")
        self.assertEqual(api.get_view()["theme"], "haruka")
        with self.assertRaises(ValueError): self.controller.set_theme("invalid")

    def test_split_opacity_preserves_controls_and_survives_recreate(self):
        self.controller.toggle()
        window = self.controller._window
        self.controller.set_background_opacity(70)
        self.controller.set_text_opacity(0)
        self.controller.set_pinned(True)
        self.controller.set_compact(True)
        self.assertEqual(window.native.Opacity, 1)
        self.assertTrue(window.native.TopMost)
        window.destroy()
        self.controller.toggle()
        preferences = self.controller.preferences()
        self.assertEqual(preferences['backgroundOpacity'], 70)
        self.assertEqual(preferences['textOpacity'], 0)
        self.assertTrue(preferences['pinned'])
        self.assertTrue(preferences['compact'])
        with patch.object(self.controller, "_shape"):
            self.controller._shown(self.controller._window)
        self.assertEqual(self.controller._window.native.Opacity, 1)

    def test_invalid_window_preferences_rejected(self):
        for value in (-1, 101, float('nan'), float('inf'), True, '50', None):
            with self.assertRaises(ValueError): self.controller.set_background_opacity(value)
            with self.assertRaises(ValueError): self.controller.set_text_opacity(value)
        for delay in (0, 31, 1.5, True, '5', float('nan'), float('inf')):
            with self.assertRaises(ValueError): self.controller.set_fade_settings(delay, 0)
        with self.assertRaises(ValueError): self.controller.set_fade_settings(5, -1)
        with self.assertRaises(ValueError): self.controller.set_auto_fade(1)
        with self.assertRaises(ValueError): self.controller.set_pinned("true")
        with self.assertRaises(ValueError): self.controller.set_compact(1)
        with self.assertRaises(ValueError): self.controller.resize(100, 100, "se")
        with self.assertRaises(ValueError): self.controller.resize(420, 620, "invalid")

    def test_changing_fade_sliders_enables_auto_without_extra_toggle(self):
        self.controller.set_background_opacity(75)
        with patch('core.capture_window.time.monotonic', return_value=100) as clock:
            self.controller._set_focused(True)
            self.assertFalse(self.controller.preferences()['autoFade'])
            value = self.controller.set_fade_settings(1, 0)
            self.assertTrue(value['autoFade'])
            self.assertEqual(value['effectiveBackgroundOpacity'], 75)
            self.controller._set_focused(False)
            clock.return_value = 101
            self.assertEqual(self.controller.preferences()['effectiveBackgroundOpacity'], 0)
            fixed = self.controller.set_auto_fade(False)
            self.assertFalse(fixed['autoFade'])
            self.assertEqual(fixed['effectiveBackgroundOpacity'], 75)
            # 固定后重新调滑杆才重启计时；仅查看偏好不改变固定状态。
            clock.return_value = 200
            self.assertFalse(self.controller.preferences()['faded'])
            value = self.controller.set_fade_settings(2, 20)
            self.assertTrue(value['autoFade'])
            self.assertFalse(value['faded'])
            clock.return_value = 201.99
            self.assertFalse(self.controller.preferences()['faded'])
            clock.return_value = 202
            self.assertEqual(self.controller.preferences()['effectiveBackgroundOpacity'], 20)

    def test_focus_delay_fixed_and_boundaries(self):
        self.controller.set_background_opacity(80)
        self.controller.set_text_opacity(60)
        with patch('core.capture_window.time.monotonic', return_value=100) as clock:
            self.controller._set_focused(True)
            self.controller.set_fade_settings(1, 0)
            self.controller.set_auto_fade(True)
            clock.return_value = 200
            self.assertEqual(self.controller.preferences()['effectiveBackgroundOpacity'], 80)
            self.controller._set_focused(False)
            clock.return_value = 200.99
            self.assertFalse(self.controller.preferences()['faded'])
            clock.return_value = 201
            self.assertEqual(self.controller.preferences()['effectiveBackgroundOpacity'], 0)
            self.assertEqual(self.controller.preferences()['textOpacity'], 60)
            self.controller.set_auto_fade(False)
            self.assertEqual(self.controller.preferences()['effectiveBackgroundOpacity'], 80)
            self.controller.set_fade_settings(30, 100)
            self.controller.set_auto_fade(True)
            clock.return_value = 230.99
            self.assertFalse(self.controller.preferences()['faded'])
            clock.return_value = 231
            self.assertEqual(self.controller.preferences()['effectiveBackgroundOpacity'], 100)
            self.controller._set_focused(True)
            self.assertFalse(self.controller.preferences()['faded'])
            self.assertEqual(self.controller.preferences()['effectiveBackgroundOpacity'], 80)

    def test_native_focus_and_hidden_window_drive_shared_state(self):
        self.controller.toggle()
        window = self.controller._window
        with patch.object(self.controller, '_shape'):
            self.controller._shown(window)
            self.controller._shown(window)
        self.assertEqual(len(window.native.Activated.callbacks), 1)
        self.assertTrue(self.controller.preferences()['focused'])
        window.native.Deactivate.fire(None, None)
        self.assertFalse(self.controller.preferences()['focused'])
        window.native.Activated.fire(None, None)
        self.assertTrue(self.controller.preferences()['focused'])
        self.controller.hide()
        self.assertFalse(self.controller.preferences()['focused'])
        window.destroy()
        self.controller.toggle()
        window.native.Activated.fire(None, None)
        self.assertFalse(self.controller.preferences()['focused'])

    def test_toolbar_hide_preserves_native_window(self):
        self.controller.toggle()
        window = self.controller._window
        self.assertFalse(CaptureApi(self.controller, self.feed).hide_window()["visible"])
        self.assertIs(self.controller._window, window)
        window.hide.assert_called_once()

    def test_main_api_shares_feed_and_publishes_actions(self):
        from main_gui import Api
        snapshot = {**SNAPSHOT, "playing": False}
        engine = types.SimpleNamespace(player=Mock())
        with patch.object(Api, "_player_call", return_value=SNAPSHOT) as call:
            api = Api(engine)
            self.assertEqual(api.get_playlist(), SNAPSHOT)
            self.assertEqual(api._capture._feed.read()["snapshot"], SNAPSHOT)
            self.assertEqual(call.call_count, 1)
            call.return_value = snapshot
            api.playlist_action("1", "toggle")
            self.assertEqual(api._capture._feed.read()["snapshot"], snapshot)


if __name__ == "__main__": unittest.main()
