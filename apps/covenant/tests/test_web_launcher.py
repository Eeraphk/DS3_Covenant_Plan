from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from web_launcher import UI, WebBridge, render_document


class RenderDocumentTests(unittest.TestCase):
    def test_portable_window_uses_the_launchers_embedded_icon(self):
        from web_launcher import dark_title_bar
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            ui = root / "程序文件/apps/covenant/ui"
            ui.mkdir(parents=True)
            entry = root / "启动誓约胜利之剑.exe"
            entry.write_bytes(b"icon fixture")
            drawing, window = Mock(), Mock()
            window.native.Handle.ToInt64.return_value = 0
            with patch("web_launcher.UI", ui), patch.dict("sys.modules", {"System.Drawing": drawing}):
                dark_title_bar(window)
                drawing.Icon.ExtractAssociatedIcon.assert_called_once_with(str(entry))
                self.assertIs(window.native.Icon, drawing.Icon.ExtractAssociatedIcon.return_value)
                entry.unlink()
                dark_title_bar(window)
                self.assertEqual(drawing.Icon.ExtractAssociatedIcon.call_count, 1)

    def test_one_closed_advanced_panel_with_material_and_global_scopes(self):
        html = render_document()
        start = html.index('<section id="materials"')
        area = html[start:html.index('<section id="demo"', start)]
        self.assertEqual(area.count("<details"), 1)
        advanced = area.split("<details", 1)[1].split("</details>", 1)[0]
        self.assertNotIn("open", advanced.split(">", 1)[0])
        for token in ("material-advanced", "高级设置", "pickup-scope", "kill-scope", "六条路线共用",
                      "sample-slot", "sample-quantity", "sample-pickup", "sample-kill", "choose-coin"):
            self.assertIn(token, advanced)
        for retired in ("material-sample-settings", "刷取识别样本", "识别校准"):
            self.assertNotIn(retired, html)

    def test_trial_review_has_no_video_dependency(self):
        html = render_document()
        for token in ("material-video", "看试跑录像", "hasVideo", "material_video"):
            self.assertNotIn(token, html)
        for token in ("material-pass", "material-fail", "material-attempt", "试跑不保存视频"):
            self.assertIn(token, html)

    def test_render_embeds_local_art_and_font_and_has_fallbacks(self):
        with TemporaryDirectory() as directory:
            ui = Path(directory)
            for filename in ("index.html", "theme.css", "interface.js"):
                copyfile(UI / filename, ui / filename)
            with patch("web_launcher.UI", ui):
                fallback = render_document()
                (ui / "ds3-poster.webp").write_bytes(b"sample")
                (ui / "fonts").mkdir()
                (ui / "fonts" / "ma-shan-zheng-headings.woff2").write_bytes(b"sample font")
                with_assets = render_document()

        self.assertIn("誓约胜利之剑", fallback)
        self.assertIn("background: none right", fallback)
        self.assertIn('src: local("Ma Shan Zheng");', fallback)
        self.assertIn('url("data:image/webp;base64,c2FtcGxl")', with_assets)
        self.assertIn('url("data:font/woff2;base64,c2FtcGxlIGZvbnQ=") format("woff2")', with_assets)
        self.assertIn("font-src data:", with_assets)
        self.assertNotIn("BACKDROP_IMAGE", fallback)
        self.assertNotIn("HEADING_FONT_SOURCE", fallback)
        self.assertNotIn("/* SCRIPT */", fallback)


class AdvancedImportTests(unittest.TestCase):
    def setUp(self):
        self.controller = Mock(page="materials", idle=True, material_route="concord")
        self.bridge = WebBridge(self.controller, None)
        self.bridge._window = Mock()
        self.choose = self.bridge._window.create_file_dialog
        self.choose.return_value = ["game.png"]
        self.enterContext(patch.dict("sys.modules", {"webview": Mock()}))

    def test_pickup_and_kill_follow_the_displayed_material_and_coin_is_global(self):
        self.bridge._dispatch("farm_sample", {"material": "concord", "kind": "pickup", "slot": 2, "quantity": 3})
        self.controller.save_farm_sample.assert_called_once_with("pickup", "game.png", slot=2, quantity=3)
        self.controller.material_route = "dregs"
        self.bridge._dispatch("farm_sample", {"material": "dregs", "kind": "kill"})
        self.controller.save_farm_sample.assert_called_with("kill", "game.png", slot=1, quantity=1)
        self.bridge._dispatch("choose_coin", None)
        self.controller.select_coin_reference.assert_called_once_with("game.png")

    def test_queued_or_cancelled_pick_never_overwrites_another_material(self):
        request = {"material": "concord", "kind": "pickup"}
        self.bridge._dispatch("farm_sample", dict(request, material="tongue"))
        self.bridge._dispatch("farm_sample", dict(request, kind="unknown"))
        self.choose.assert_not_called()
        self.choose.return_value = None
        self.bridge._dispatch("farm_sample", request)
        self.bridge._dispatch("choose_coin", None)
        self.controller.select_coin_reference.assert_not_called()

        def swap_material(*args, **kwargs):
            self.controller.material_route = "sunlight"
            return ["game.png"]

        self.choose.side_effect = swap_material
        self.bridge._dispatch("farm_sample", request)
        self.controller.save_farm_sample.assert_not_called()

    def test_imports_are_inactive_on_other_pages_and_during_runs(self):
        for page, idle in (("home", True), ("demo", True), ("materials", False)):
            with self.subTest(page=page, idle=idle):
                self.controller.page, self.controller.idle = page, idle
                self.bridge._dispatch("farm_sample", {"kind": "kill", "material": "concord"})
                self.bridge._dispatch("choose_coin", None)
                self.choose.assert_not_called()
