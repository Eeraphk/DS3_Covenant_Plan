"""F6 runs the live observer and journal without recording another movie."""
from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from concord_route import RouteCancelled, RouteStop, run_journaled
from replay_route import ReplayFocusLost, RoundInterrupted
from tests.test_material_routes import field, loadout


class LiveTrialTests(TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory()))
        self.anchor = loadout(field(7), right_weapon=3)
        self.window = SimpleNamespace(width=1920, height=1080, dpi=96, hwnd=1)
        game = self.game = Mock(np=np, info=self.window, stopped=Event())
        game.frame.return_value = self.anchor
        game.replay_screen.return_value = nullcontext()
        game.windows.foreground_handle.return_value = self.window.hwnd
        plan = SimpleNamespace(folder=Path("sample"), reports=(SimpleNamespace(ns=0),),
                               max_queue_age_ms=0, duration_ns=1)
        self.enterContext(patch("concord_route.DATA", self.data))
        self.enterContext(patch("concord_route.open_game_screen", return_value=nullcontext((Mock(), "test"))))
        self.enterContext(patch("concord_route.Game", return_value=game))
        self.enterContext(patch("material_routes.prepare_reference", return_value=(plan, self.anchor, {})))
        self.enterContext(patch("material_routes.require_scene", return_value=self.anchor))
        self.enterContext(patch("material_routes.restore_material_start", return_value=self.anchor))
        self.death = self.enterContext(patch("material_routes.death_banner", return_value=False))
        self.sender = self.enterContext(patch("replay_route.ReplayInput")).return_value
        self.timeline = self.enterContext(patch("replay_route.play_timeline", return_value=0))
        self.writer = self.enterContext(patch("cv2.VideoWriter", side_effect=AssertionError("unexpected AVI")))
        self.verify = self.enterContext(patch("capture.Recorder.verify_video", side_effect=AssertionError("readback")))

    def trial(self):
        run_journaled(Mock(), self.window, self.game.stopped, Mock(), "material_trial", 1, 70, Mock(),
                      material_trial=("sunlight", Path("sample")))

    def check_result(self, *, diagnostic=False):
        self.game.release.assert_called()
        self.sender.release.assert_called_once()
        self.writer.assert_not_called()
        self.verify.assert_not_called()
        folder, = self.data.glob("material_trial_sunlight_*")
        rows = [json.loads(line) for line in (folder / "run.jsonl").read_text(encoding="utf-8").splitlines()]
        frames = [row["frame"] for row in rows if row.get("frame")]
        self.assertEqual(len(frames), int(diagnostic))
        self.assertEqual({p.name for p in folder.iterdir()}, {"run.jsonl", *frames})
        self.assertTrue(all(f.endswith(".png") for f in frames))
        return rows[-1]["step"]

    def test_live_success_only_writes_journal(self):
        self.trial()
        self.assertIn("已回到起点", self.check_result())
        self.death.assert_called()

    def test_death_stops_and_keeps_diagnostic(self):
        self.death.return_value = True
        with self.assertRaises(RoundInterrupted):
            self.trial()
        self.assertIn("死亡", self.check_result(diagnostic=True))

    def test_lost_focus_stops_without_recording(self):
        self.game.windows.foreground_handle.return_value = 2
        with self.assertRaises(ReplayFocusLost):
            self.trial()
        self.assertIn("停止", self.check_result(diagnostic=True))

    def test_manual_cancel_releases_input(self):
        self.timeline.side_effect = RouteCancelled()
        with self.assertRaises(RouteCancelled):
            self.trial()
        self.assertIn("按要求停止", self.check_result())

    def test_capture_error_is_not_a_success(self):
        self.game.frame.side_effect = OSError("frame unplugged")
        with self.assertRaisesRegex(RouteStop, "frame unplugged"):
            self.trial()
        self.assertIn("frame unplugged", self.check_result())

    def test_optional_bad_screenshot_cannot_hide_stop_reason(self):
        self.game.windows.foreground_handle.return_value = 2
        with patch("cv2.imencode", side_effect=OSError("no PNG")), self.assertRaises(ReplayFocusLost):
            self.trial()
        self.assertIn("停止", self.check_result())
