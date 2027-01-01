import unittest
from ctypes import wintypes as w
from dataclasses import replace
from unittest.mock import Mock, patch

from capture import WindowInfo, WindowsClient, fit_game_window, WindowFitError
from concord_route import prepare_geometry, RouteRepairError, RouteCancelled
from display_mode import MonitorInfo
from game_frames import client_crop


class WindowFitTests(unittest.TestCase):
    def setUp(self):
        self.info = WindowInfo(123, 88, 8, 31, 1920, 1061)
        self.target = replace(self.info, x=0, y=0, height=1080)
        self.windows = WindowsClient.__new__(WindowsClient)
        self.windows.u = Mock()
        self.windows.w = w
        self.windows.u.GetWindowLongW.return_value = 0x10C00000
        self.rect = w.RECT(0, 0, 1936, 1100)
        def read_rect(hwnd, out):
            for attr in ("left", "top", "right", "bottom"):
                setattr(out._obj, attr, getattr(self.rect, attr))
            return True
        self.windows.u.GetWindowRect.side_effect = read_rect
        self.move = self.windows.u.SetWindowPos
        self.windows.current = Mock()
        self.monitor = MonitorInfo()
        self.monitor.display = w.RECT(0, 0, 1920, 1080)
        p = patch("display_mode.game_monitor", return_value=self.monitor)
        p.start()
        self.addCleanup(p.stop)
        self.stop = Mock()
        self.stop.is_set.return_value = self.stop.wait.return_value = False

    def fit(self):
        return prepare_geometry(self.windows, self.info, self.stop)

    def test_1061_and_delayed_resize(self):
        self.windows.current.side_effect = [self.info]*3 + [self.target]*5
        self.assertEqual(self.fit(), self.target)
        self.move.assert_called_once_with(123, None, -8, -31, 1936, 1119, 0x4414)
        self.assertEqual(client_crop(self.target, 1936, 1119, [(-8,-31,1928,1088)]),
                         (slice(31,1111), slice(8,1928)))

    def test_full_height_partly_off_secondary_monitor(self):
        self.monitor.display = w.RECT(-1920, 0, 0, 1080)
        self.info = replace(self.info, x=-1912, height=1080)
        self.rect = w.RECT(-1920,0,16,1119)
        target = replace(self.target, x=-1920)
        self.windows.current.side_effect = [self.info]+[target]*5
        self.assertEqual(self.fit(), target)
        self.move.assert_called_once_with(123, None, -1928, -31, 1936, 1119, 0x4414)

    def test_no_change_for_exact_or_larger_desktop(self):
        self.assertEqual(fit_game_window(self.windows,self.target,self.stop), self.target)
        self.monitor.display = w.RECT(0,0,2560,1440)
        with self.assertRaises(RouteRepairError):
            self.fit()
        self.move.assert_not_called()

    def test_no_change_for_unsupported_geometry_or_style(self):
        for change in (dict(width=1600),dict(height=900),dict(dpi=120)):
            with self.assertRaises(RouteRepairError):
                prepare_geometry(self.windows,replace(self.info,**change),self.stop)
        for style in (0x80000000, 0x01C00000, 0x20C00000, 0x40C00000):
            self.windows.u.GetWindowLongW.return_value = style
            with self.assertRaises(RouteRepairError):
                self.fit()
        self.move.assert_not_called()

    def test_bounce_is_not_retried(self):
        self.windows.current.side_effect = [self.info]+[self.target]*4+[self.info]*16
        with self.assertRaisesRegex(RouteRepairError,"1061"):
            self.fit()
        self.move.assert_called_once()

    def test_focus_loss_or_change_of_process(self):
        self.windows.current.return_value = None
        with self.assertRaises(WindowFitError):
            fit_game_window(self.windows,self.info,self.stop)
        self.move.assert_not_called()
        self.windows.current.side_effect = [self.info,replace(self.target,pid=99)]
        with self.assertRaises(RouteRepairError):
            self.fit()

    def test_rejected_resize(self):
        self.windows.current.return_value = self.info
        self.move.return_value = False
        with self.assertRaises(RouteRepairError):
            self.fit()
        self.stop.wait.assert_not_called()

    def test_stop_before_and_during(self):
        self.stop.is_set.return_value = True
        with self.assertRaises(RouteCancelled):
            self.fit()
        self.move.assert_not_called()
        self.stop.is_set.return_value = False
        self.windows.current.return_value = self.info
        self.stop.wait.return_value = True
        self.stop.is_set.side_effect = [False, True]
        with self.assertRaises(RouteCancelled):
            self.fit()
