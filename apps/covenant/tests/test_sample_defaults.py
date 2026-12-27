"""Exercise restore against synthetic data only, with no launcher hooks or live input."""
from base64 import b64decode
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from farm_evidence import FarmSamples, ICON_BOX, NAME_BOX, SOUL_BOX, write_png
from launch_controller import LaunchController
from material_routes import ROUTE_MATERIALS
from sample_defaults import COIN, LIBRARY, make_library
from web_launcher import WebBridge


def contents(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


class SampleRestoreTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory(prefix="识别测试")))
        self.data = self.base / "data"
        self.app = self.base / "program"
        self.library = self.app / "data" / LIBRARY
        self.library.parent.mkdir(parents=True)
        self.samples = self.data / "farm_samples"
        for n, key in enumerate(ROUTE_MATERIALS):
            folder = self.samples / key
            folder.mkdir(parents=True)
            (folder / "samples.json").write_text('{"pickup":true,"kill_samples":2,"old":4}', "utf-8")
            for name, box in (("name", NAME_BOX), ("icon", ICON_BOX), ("kill-0", SOUL_BOX),
                              ("kill-1", SOUL_BOX), ("digit-1", (0, 0, 16, 24))):
                w, h = box[2] - box[0], box[3] - box[1]
                write_png(folder / f"{name}.png", np.full((h, w, 3), n + 10, np.uint8), cv2)
        image = np.zeros((1080, 1920, 3), np.uint8)
        image[962:970, 300:308] = 200
        write_png(self.data / COIN, image, cv2)
        make_library(self.data, self.library)
        self.old_coin = self.base / "自选图.png"
        self.old_coin.write_bytes(b"personal image")
        self.settings = self.base / "settings.json"
        self.settings.write_text(json.dumps({"coin_reference": str(self.old_coin), "kept": [41]}), "utf-8")
        for name, value in (("APP_DIR", self.app), ("BASE", self.base), ("DATA", self.data),
                            ("Recorder", Mock(return_value=Mock(busy=False))), ("latest_replay", lambda: None)):
            self.enterContext(patch("launch_controller." + name, value))
        self.c = LaunchController("test", recording_tab=True)
        self.bridge = WebBridge(self.c, None)
        self.active = self.samples / "concord"
        self.factory = self.library / "farm_samples/concord"
        self.backups = self.data / "sample_backups"

    def reset(self, *scopes):
        self.bridge._dispatch("restore_samples", {"scopes": list(scopes), "material": self.c.material_route})

    def test_pickup_only_replaces_icons_and_shared_digits_not_other_materials(self):
        (self.active / "icon.png").write_bytes(b"old icon")
        (self.active / "kill-1.png").write_bytes(b"custom kill")
        (self.active / "digit-9.png").write_bytes(b"added digit")
        (self.active / "my-image.png").write_bytes(b"unrelated")
        self.c.refresh_farm_icon("concord")
        before = contents(self.base)
        self.reset("pickup")
        self.assertEqual(self.c.tone, "success")
        self.assertEqual(b64decode(self.c.farm_icons["concord"]), (self.factory / "icon.png").read_bytes())
        self.assertEqual((self.active / "kill-1.png").read_bytes(), b"custom kill")
        self.assertFalse((self.active / "digit-9.png").exists())
        backup, = self.backups.iterdir()
        self.assertEqual(contents(backup), {Path("icon.png"): b"old icon", Path("digit-9.png"): b"added digit"})
        self.assertFalse(backup.is_relative_to(self.samples))
        for name, value in before.items():
            if name not in (Path("data/farm_samples/concord/icon.png"), Path("data/farm_samples/concord/digit-9.png")):
                self.assertEqual((self.base / name).read_bytes(), value, name)
        after = contents(self.base)
        self.reset("pickup")
        self.assertEqual(len(list(self.backups.iterdir())), 1)
        self.assertEqual(contents(self.base), after)

    def test_kill_only_restores_all_default_amounts_and_preserves_pickup_and_metadata(self):
        (self.active / "name.png").write_bytes(b"custom name")
        (self.active / "samples.json").write_text('{"pickup":true,"kill_samples":20,"old":7}', "utf-8")
        (self.active / "kill-0.png").write_bytes(b"custom")
        (self.active / "kill-19.png").write_bytes(b"extra")
        self.reset("kill")
        self.assertEqual((self.active / "name.png").read_bytes(), b"custom name")
        self.assertEqual((self.active / "kill-0.png").read_bytes(), (self.factory / "kill-0.png").read_bytes())
        self.assertFalse((self.active / "kill-19.png").exists())
        self.assertEqual(json.loads((self.active / "samples.json").read_text("utf-8")),
                         {"pickup": True, "kill_samples": 2, "old": 7})
        self.assertEqual(self.c.coin_reference, self.old_coin)
        self.assertIn(Path("kill-19.png"), contents(next(self.backups.iterdir())))

    def test_coin_only_uses_current_installation_and_survives_restart(self):
        own = self.data / LIBRARY
        self.library.rename(own)
        before = contents(self.samples)
        self.c.environment_check = {"check": True}
        self.reset("coin")
        self.assertEqual(contents(self.samples), before)
        self.assertFalse(self.backups.exists())
        self.assertEqual(self.old_coin.read_bytes(), b"personal image")
        self.assertIsNone(self.c.environment_check)
        saved = json.loads(self.settings.read_text("utf-8"))
        self.assertEqual(saved, {"coin_reference": f"data/{LIBRARY}/{COIN}", "kept": [41]})
        self.assertEqual(LaunchController("test").coin_reference, own / COIN)

    def test_missing_sample_folder_and_bad_metadata_can_be_repaired(self):
        self.c.add_repair("samples", "concord")
        self.c.add_repair("samples", "dregs")
        self.c.add_repair("battle", "concord")
        self.active.rename(self.data / "separate")
        self.reset("pickup", "kill")
        self.assertEqual(len(FarmSamples(self.active, cv2, np).load().souls), 2)
        self.assertEqual([(r["area"], r["material"]) for r in self.c.repairs],
                         [("samples", "dregs"), ("battle", "concord")])
        (self.active / "samples.json").write_bytes(b"bad json")
        self.reset("pickup", "kill")
        self.assertEqual(len(FarmSamples(self.active, cv2, np).load().souls), 2)

    def test_pristine_current_samples_need_no_backup_or_settings_write(self):
        before = contents(self.base)
        self.reset("pickup", "kill")
        self.assertEqual(self.c.tone, "success")
        self.assertEqual(contents(self.base), before)
        self.assertFalse(self.backups.exists())

    def test_invalid_requests_busy_or_different_page_do_not_change_files(self):
        (self.active / "icon.png").write_bytes(b"custom")
        before = contents(self.base)
        for payload in (None, {}, {"material": "tongue", "scopes": ["pickup"]},
                        {"material": "concord", "scopes": "pickup"},
                        {"material": "concord", "scopes": ["pickup", "bad"]}):
            self.bridge._dispatch("restore_samples", payload)
        self.reset()
        self.c.task = "route"
        self.reset("pickup", "coin")
        self.c.task = None
        self.c.select_page("home")
        self.reset("pickup", "coin")
        self.assertEqual(contents(self.base), before)

    def test_missing_or_damaged_library_never_replaces_active_files(self):
        (self.active / "name.png").write_bytes(b"custom")
        (self.factory / "kill-1.png").write_bytes(b"damaged")
        before = contents(self.base)
        self.reset("pickup", "kill", "coin")
        self.assertEqual(self.c.tone, "error")
        self.assertEqual(contents(self.base), before)
        self.library.rename(self.app / "disabled")
        before = contents(self.base)
        self.reset("pickup")
        self.assertEqual(self.c.tone, "error")
        self.assertEqual(contents(self.base), before)

    def test_unselected_corrupt_reference_does_not_block_requested_repair(self):
        (self.active / "name.png").write_bytes(b"custom")
        (self.library / COIN).write_bytes(b"damaged")
        before = contents(self.base)
        self.reset("pickup", "coin")
        self.assertEqual(contents(self.base), before)
        self.reset("pickup")
        self.assertEqual(self.c.tone, "success")
        self.assertEqual(self.c.coin_reference, self.old_coin)
        self.assertEqual((self.active / "name.png").read_bytes(), (self.factory / "name.png").read_bytes())

    def test_settings_write_failure_rolls_back_combined_restore(self):
        (self.active / "name.png").write_bytes(b"custom")
        (self.active / "digit-8.png").write_bytes(b"extra")
        (self.active / "kill-1.png").rename(self.base / "old.png")
        before = contents(self.base)
        with patch("launch_controller.atomic_json", side_effect=PermissionError("locked")):
            self.reset("pickup", "kill", "coin")
        self.assertEqual(self.c.tone, "error")
        self.assertEqual(self.c.coin_reference, self.old_coin)
        self.assertEqual(contents(self.base), before)

    def test_locked_file_rolls_back_preceding_changes(self):
        for name in ("name.png", "icon.png"):
            (self.active / name).write_bytes(b"custom")
        before = contents(self.base)
        original = Path.rename

        def locked(path, target):
            if path == self.active / "name.png":
                raise PermissionError("locked")
            return original(path, target)

        with patch.object(Path, "rename", locked):
            self.reset("pickup")
        self.assertEqual(self.c.tone, "error")
        self.assertEqual(contents(self.base), before)

    def test_missing_optional_award_does_not_block_after_pickup_repair(self):
        self.c.add_repair("samples", "concord")
        (self.active / "icon.png").rename(self.base / "lost-icon.png")
        (self.active / "kill-0.png").rename(self.base / "lost-kill.png")
        self.reset("pickup")
        self.assertEqual(self.c.repairs, [])
        self.assertFalse((self.active / "kill-0.png").exists())
        self.reset("kill")
        self.assertTrue((self.active / "kill-0.png").is_file())
        self.assertEqual(self.c.repairs, [])

    def test_recover_missing_metadata_preserves_existing_kills(self):
        (self.active / "samples.json").rename(self.base / "lost-metadata.json")
        self.reset("pickup")
        self.assertEqual(len(FarmSamples(self.active, cv2, np).load().souls), 2)

    def test_refuse_unexpected_entry_without_touching_any_samples(self):
        name = self.active / "name.png"
        name.rename(self.base / "lost-name.png")
        name.mkdir()
        before = contents(self.base)
        self.reset("pickup", "coin")
        self.assertEqual(self.c.tone, "error")
        self.assertTrue(name.is_dir())
        self.assertEqual(contents(self.base), before)
