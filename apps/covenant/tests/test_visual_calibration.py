from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from concord_route import (
    BONFIRE_REFERENCE_TIME, CALIBRATION_FOLDER, RouteStop, calibration_frame_name,
    export_calibration_frames, load_calibrated_vision,
)


class VisualCalibrationTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.root = Path(directory)
        self.original = self.root / "original"
        self.compact = self.root / CALIBRATION_FOLDER
        self.enterContext(patch("concord_route.REFERENCE", self.original))
        self.enterContext(patch("concord_route.GEOMETRY", (32, 24, 96)))
        self.time = BONFIRE_REFERENCE_TIME
        self.pixels = np.random.default_rng(26).integers(0, 256, (24, 32, 3), dtype=np.uint8)
        self.vision = lambda frames, cv, np: frames.frame(self.time)

    def test_lossless_export_and_load_without_original(self):
        recording = SimpleNamespace(cv=cv2, frame=Mock(return_value=self.pixels))
        with patch("concord_route.TEMPLATES", {"landmark": (self.time,)}):
            self.assertEqual(export_calibration_frames(recording, self.compact), 1)
            with self.assertRaisesRegex(RouteStop, "目录已存在"):
                export_calibration_frames(recording, self.compact)
        with patch("concord_route.Recording") as original:
            pixels = load_calibrated_vision(cv2, np, self.vision)
        original.assert_not_called()
        recording.frame.assert_called_once_with(self.time)
        np.testing.assert_array_equal(pixels, self.pixels)

    def test_corrupt_compact_file_falls_back_to_original_if_available(self):
        self.compact.mkdir()
        (self.compact / calibration_frame_name(self.time)).write_bytes(b"")
        self.original.mkdir()
        (self.original / "route.avi").touch()
        with patch("concord_route.Recording") as original:
            original.return_value.frame.return_value = self.pixels
            pixels = load_calibrated_vision(cv2, np, self.vision)
        original.assert_called_once_with(self.original, cv2)
        original.return_value.video.release.assert_called_once()
        np.testing.assert_array_equal(pixels, self.pixels)

    def test_reports_missing_or_damaged_calibration_in_clean_install(self):
        with self.assertRaisesRegex(RouteStop, "缺少画面识别基准"):
            load_calibrated_vision(cv2, np, self.vision)
        self.compact.mkdir()
        with self.assertRaisesRegex(RouteStop, "精简画面校准不可用"):
            load_calibrated_vision(cv2, np, self.vision)
