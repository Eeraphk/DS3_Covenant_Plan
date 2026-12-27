"""No real hotkeys, game, saves or external process in this test suite."""

from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from atlas_launch import _executable
from launch_controller import LaunchController
from web_launcher import WebBridge, render_document


class PreviewReaderTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.base = Path(root.name) / "covenant"
        self.base.mkdir(parents=True)
        self.exe = Path(root.name) / "atlas" / "bin" / "Release" / "全收集图鉴.exe"
        self.exe.parent.mkdir(parents=True)
        self.exe.touch()

    def test_new_name_preferred_but_old_install_is_supported(self):
        legacy = self.exe.with_name("EmberAtlas.exe")
        legacy.touch()
        self.assertEqual(_executable(self.base), self.exe)
        self.exe.unlink()
        self.assertEqual(_executable(self.base), legacy)

    def test_missing_reader_does_not_fall_back_to_the_working_directory(self):
        self.exe.unlink()
        (self.base / self.exe.name).touch()
        with self.assertRaises(FileNotFoundError):
            _executable(self.base)


class AtlasControllerTests(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory()))
        self.recorder = Mock(busy=False, control_queue=Queue())
        with patch("launch_controller.Recorder", return_value=self.recorder), \
                patch("launch_controller.BASE", path), patch("launch_controller.DATA", path), \
                patch("launch_controller.latest_replay", return_value=None):
            self.controller = LaunchController("test")
        self.bridge = WebBridge(self.controller, None)

    def test_no_reverse_entry_on_any_farming_page(self):
        html = render_document()
        self.assertEqual(html.count('role="tab"'), 3)
        for text in ("atlas-open", "atlas-label", "open_atlas", "全收集图鉴"):
            self.assertNotIn(text, html)
        for control in ("farm-counts", "farm-import", "window-on-top"):
            self.assertIn(f'id="{control}"', html)

    def test_stale_open_command_is_ignored(self):
        c = self.controller
        with patch("atlas_launch.subprocess.Popen") as start:
            for page in ("home", "materials", "demo"):
                c.select_page(page)
                before = c.snapshot()
                self.bridge._dispatch("open_atlas", None)
                self.bridge._dispatch("open_atlas", "other.exe")
                self.assertEqual(c.snapshot(), before)
                self.assertTrue(c.idle)
            start.assert_not_called()

    def test_show_from_atlas_preserves_idle_page_and_diagnostics(self):
        c = self.controller
        c.select_page("materials")
        c.message("试跑已结束", "已返回起点。", "success")
        before = c.snapshot()
        with patch("launch_controller.StockPreview") as preview:
            for _ in range(2):
                self.assertEqual(c.accept_atlas(None, ""), 2)
                self.assertTrue(c.tick())
                self.assertEqual(c.snapshot(), before)
            preview.assert_not_called()
        self.recorder.shutdown.assert_not_called()

    def test_show_does_not_interrupt_pending_start(self):
        c = self.controller
        for field in ("material_arm", "campaign_arm", "shutdown_at", "closing", "pending_focus"):
            with self.subTest(field=field), patch.object(c, field, True):
                self.assertEqual(c.accept_atlas(None, ""), 3)
                self.assertTrue(getattr(c, field))
        self.recorder.busy = True
        self.assertEqual(c.accept_atlas(None, ""), 3)

    def test_show_preserves_preview_and_closing_releases_picker(self):
        c = self.controller
        with patch("launch_controller.StockPreview") as preview:
            self.bridge._dispatch("counts_open", None)
            self.bridge._dispatch("inventory_preview", None)
            preview.assert_called_once()
            before = c.snapshot()["inventory"]
            self.assertEqual(c.accept_atlas(None, ""), 2)
            self.assertEqual(c.snapshot()["inventory"], before)
            preview.return_value.close.assert_not_called()
            c.close()
            self.assertFalse(c.tick())
            preview.return_value.close.assert_called_once()
        self.recorder.shutdown.assert_called_once()
