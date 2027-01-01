import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from concord_route import Game, GameFocusLost, RouteCancelled, RouteStop
from launch_controller import LaunchController
from web_launcher import MousePassThrough


class WindowClicks(unittest.TestCase):
    def setUp(self):
        self.mouse = m = MousePassThrough.__new__(MousePassThrough)
        m.hwnd, m.added = None, 0
        m.user = Mock()
        m.user.SetLayeredWindowAttributes.return_value = True
        self.style = 8  # WS_EX_TOPMOST
        def style(hwnd, value=None):
            if value is not None:
                self.style = value
            return self.style
        m._style = style
        m.switch = lambda enable: m._apply(42, enable) if bool(m.hwnd) != enable else None
        self.ctrl = Mock()
        self.ctrl.task = 'route'

    def test_topmost_kept_and_original_layer_preserved(self):
        for original in [8, 0, 0x80008]:
            self.style = original
            self.mouse.switch(True)
            self.assertEqual(self.style, original | 0x80020)
            self.style |= 0x80
            self.ctrl.task = None
            self.mouse.sync(self.ctrl)
            self.assertEqual(self.style, original | 0x80)
        self.assertEqual(self.mouse.user.SetLayeredWindowAttributes.call_count, 2)

    def test_failure_rolls_back(self):
        self.mouse.user.SetLayeredWindowAttributes.return_value = False
        with self.assertRaises(OSError):
            self.mouse.switch(True)
        self.assertIsNone(self.mouse.hwnd)
        self.assertEqual(self.style, 8)

    def test_wait_and_dialog_interactive_then_alt_tab_stops(self):
        for task in ('capture','environment'):
            c = self.ctrl
            c.reset_mock()
            c.task = task
            c.recorder.stop_event = c.environment_stop = threading.Event()
            c.recorder.windows.current.side_effect = [None, object()]
            self.mouse.sync(c)
            self.assertIsNone(self.mouse.hwnd)
            self.mouse.sync(c)
            self.assertEqual(self.mouse.hwnd, 42)
            self.mouse.user.GetForegroundWindow.return_value = 42
            self.mouse.sync(c)
            c.stop.assert_called_once()
            self.assertEqual(self.style, 8)

    def test_unrelated_focus_keeps_protection_until_alt_tab(self):
        self.mouse.switch(True)
        self.mouse.user.GetForegroundWindow.return_value = 100
        self.mouse.sync(self.ctrl)
        self.ctrl.stop.assert_not_called()
        self.assertEqual(self.mouse.hwnd, 42)
        self.mouse.user.GetForegroundWindow.return_value = 42
        self.mouse.sync(self.ctrl)
        self.ctrl.stop.assert_called_once()
        self.assertIsNone(self.mouse.hwnd)

    def test_game_guard_cancels_before_focus_recovery(self):
        game = Game.__new__(Game)
        game.stopped = threading.Event()
        game.listener = Mock()
        game.info = SimpleNamespace(hwnd=22)
        game.access_verified = True
        game.windows = Mock(tool_hwnd=42)
        game.windows.current.return_value = None
        game.windows.foreground_handle.side_effect = [90, 42]
        with self.assertRaises(GameFocusLost):
            game.guard()
        self.assertFalse(game.stopped.is_set())
        with self.assertRaises(RouteCancelled):
            game.guard()
        self.assertTrue(game.stopped.is_set())
        game.windows.activate.assert_not_called()

    @patch("launch_controller.threading.Thread")
    def test_worker_never_starts_unprotected(self, thread):
        ctrl = self.ctrl
        ctrl.mouse_pass = self.mouse
        windows = SimpleNamespace()
        def check():
            self.assertEqual(windows.tool_hwnd, 42)
            self.assertEqual(self.style, 0x80028)
        thread.return_value.start.side_effect = check
        for mode in ("campaign", "campaign_demo", "material_trial", "farm", "replay"):
            LaunchController.start_route_worker(ctrl, windows, None, mode, None)
            self.mouse.switch(False)
        self.assertEqual(thread.return_value.start.call_count, 5)
        self.mouse.switch = Mock(side_effect=RuntimeError("denied"))
        with self.assertRaises(RouteStop):
            LaunchController.start_route_worker(ctrl, windows, None, "campaign", None)
        self.assertEqual(thread.return_value.start.call_count, 5)
