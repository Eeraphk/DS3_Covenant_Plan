import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch, Mock
from contextlib import nullcontext
import numpy as np

from farm_time import historical_farm_seconds
from hotkeys import bindings
from recording_storage import maintenance, clean_settled, trim, OUTPUT
from replay_route import ReplayVideo
from travel_route import fixed_routes, load_leg
from concord_route import RouteStop

STAMP = "20000101_000001_000001"


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.progress = SimpleNamespace(error="", path=self.root/"farm_progress.json",
                                        data={"receipts": {}, "pending": None})

    def session(self, name):
        folder = self.root / (name + "_" + STAMP)
        folder.mkdir()
        (folder / "run.jsonl").write_text(json.dumps(dict(elapsed_s=42.25, task_finished=True)))
        return folder

    def video(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        for filename in OUTPUT:
            (folder / filename).write_bytes(b"trial")

    def test_demo_migration_requires_finished_session_and_preserves_manual_capture(self):
        run = self.session("campaign_demo")
        folder = run / "concord/round_000001"
        self.video(folder)
        other = run / "tongue/round_000001"
        self.video(other)
        (other/"meta.json").touch()
        log = run/"run.jsonl"
        with patch("recording_storage.finished", return_value=False):
            maintenance(self.root, self.progress)
        self.assertTrue((folder/"replay.avi").exists())
        maintenance(self.root, self.progress)
        maintenance(self.root, self.progress)
        self.assertFalse(folder.exists())
        self.assertTrue((other/"replay.avi").exists())
        self.assertTrue(log.exists())
        self.assertEqual(historical_farm_seconds(self.root), 42.25)

    def test_keep_unsettled_and_unknown_until_exact_commit(self):
        run = self.session("campaign")
        folder = run / "tongue/visit_000002/round_000007"
        self.video(folder)
        ident = folder.relative_to(self.root).as_posix()
        receipt = folder.parent / "round_000007_pickup_01.png"
        receipt.touch()
        self.progress.data["pending"] = dict(id=ident)
        maintenance(self.root, self.progress)
        self.assertTrue(folder.exists())
        self.progress.data["pending"] = None
        maintenance(self.root, self.progress)
        self.assertTrue(folder.exists())
        self.progress.data["receipts"][ident] = dict(material="tongue", units=1)
        with patch.object(Path, "unlink", side_effect=PermissionError("busy")):
            clean_settled(self.progress, folder)
        self.assertTrue((folder/"replay.avi").is_file())
        maintenance(self.root, self.progress)
        self.assertFalse(folder.exists())
        self.assertTrue(receipt.exists())
        self.assertEqual(self.progress.data["receipts"][ident]["units"], 1)

    def test_historical_trial_videos_are_not_opened_or_removed_and_logs_may_expire(self):
        old = self.session("material_trial_concord")
        self.video(old)
        with patch("cv2.VideoCapture", side_effect=AssertionError("no video inspection")):
            maintenance(self.root, self.progress)
            trim(self.root, limit=0)
        self.assertFalse((old / "run.jsonl").exists())
        self.assertEqual((old / "replay.avi").read_bytes(), b"trial")

    def test_shared_budget_keeps_duration_and_receipts(self):
        a, b = self.session("campaign"), self.session("campaign_demo")
        for folder in (a,b):
            (folder/"1.234.png").write_bytes(bytes(1024))
            (folder/"user.png").touch()
        for _ in range(2):
            trim(self.root, limit=0)
            self.assertEqual(historical_farm_seconds(self.root), 84.5)
            for folder in (a,b):
                self.assertFalse((folder/"run.jsonl").exists())
                self.assertFalse((folder/"1.234.png").exists())
                self.assertTrue((folder/"user.png").exists())

    def test_old_hotkeys_do_not_reserve_keys_or_break_customizations(self):
        keys = bindings(dict(verify="F5", inbound="Num2", outbound="Num1", trial="F5", record="Ctrl+R"))
        self.assertEqual(keys["trial"], "F5")
        self.assertEqual(keys["record"], "Ctrl+R")
        self.assertFalse(set(keys) & {"verify", "inbound", "outbound"})

    def test_bad_navigation_package_fails_before_movement(self):
        import cv2
        with patch.object(Path, "read_bytes", return_value=b"corrupt"):
            with self.assertRaises(RouteStop):
                load_leg("test", fixed_routes("tongue")["inbound"], SimpleNamespace(cv=cv2))

    def test_demo_detects_death_without_opening_any_writer(self):
        game = Mock(np=np)
        game.replay_screen.return_value = nullcontext()
        game.frame.return_value = np.zeros((1,1,3), np.uint8)
        checks, cv = Mock(), Mock()
        video = ReplayVideo(game, None, cv, checks, lambda image: True)
        video.origin = 0
        video.begin.set()
        video.done = Mock()
        video.done.wait.side_effect = [False, False, True]
        video.run()
        self.assertIsNone(video.error)
        self.assertTrue(video.died)
        self.assertEqual(checks.observe.call_count, 2)
        cv.VideoWriter.assert_not_called()
