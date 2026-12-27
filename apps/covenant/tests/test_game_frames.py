from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from capture import WindowInfo
from game_frames import MAX_FRAME_AGE_NS, WindowFrameError, WindowFrameSource, client_crop, open_game_screen


class WindowFrameTests(unittest.TestCase):
    def setUp(self):
        self.info = WindowInfo(42, 13, -302, 60, 12, 8)
        self.bounds = ((-304, 30, -288, 70), (-310, 25, -280, 78))

    def test_window_frame_crops_client_without_scaling_and_keeps_owned_pixels(self):
        raw = np.arange(40 * 16 * 4, dtype=np.uint16).reshape(40, 16, 4).astype(np.uint8)
        expected = raw[30:38, 2:14].copy()
        with patch("game_frames.window_capture_bounds", return_value=self.bounds):
            source = WindowFrameSource(self.info)
        source.on_frame_arrived(SimpleNamespace(width=16, height=40, frame_buffer=raw), None)
        raw[:] = 0
        np.testing.assert_array_equal(source.grab(None), expected)
        self.assertEqual(source.last_grab_ns, source.latest[0])
        old_stamp=source.last_grab_ns
        source.grab(None)
        self.assertEqual(source.last_grab_ns, old_stamp)
        source.on_frame_arrived(SimpleNamespace(width=15, height=36, frame_buffer=raw), None)
        with self.assertRaisesRegex(WindowFrameError, "尺寸"):
            source.grab(None)

    def test_client_sized_frames_and_unrelated_dimensions(self):
        self.assertEqual(client_crop(self.info, 12, 8, self.bounds), (slice(0, 8), slice(0, 12)))
        self.assertEqual(client_crop(self.info, 30, 53, self.bounds), (slice(35, 43), slice(8, 20)))
        with self.assertRaises(WindowFrameError):
            client_crop(self.info, 30, 52, self.bounds)

    def test_stalled_or_closed_feed_does_not_return_last_frame(self):
        with patch("game_frames.window_capture_bounds", return_value=self.bounds):
            source = WindowFrameSource(self.info)
        source.latest = 100, object()
        with patch("game_frames.time.perf_counter_ns", return_value=101 + MAX_FRAME_AGE_NS):
            with self.assertRaisesRegex(WindowFrameError, "暂未更新"):
                source.grab(None)
        source.on_closed()
        with self.assertRaisesRegex(WindowFrameError, "已关闭"):
            source.grab(None)

    def test_desktop_fallback_only_on_startup(self):
        with patch("game_frames.WindowFrameSource") as factory, patch("mss.mss") as mss:
            source = factory.return_value
            source.start.side_effect = WindowFrameError("未收到首帧")
            with open_game_screen(self.info, Event()) as (screen, description):
                self.assertIs(screen, mss.return_value.__enter__.return_value)
                self.assertIn("桌面截图", description)
            source.close.assert_called_once()
            mss.reset_mock()

            source.start = Mock()
            with self.assertRaisesRegex(WindowFrameError, "停帧"):
                with open_game_screen(self.info, Event()) as (screen, _):
                    self.assertIs(screen, source)
                    raise WindowFrameError("停帧")
            mss.assert_not_called()
