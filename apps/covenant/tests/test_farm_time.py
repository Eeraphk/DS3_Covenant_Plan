import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from concord_route import RouteCancelled, run_journaled
from farm_time import historical_farm_seconds


class FarmTimeTests(unittest.TestCase):
    def test_history_counts_full_started_jobs_and_interrupted_journals(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name, entries in (
                    ("concord_farm_20000101_010000_1", [{"elapsed_s": 60, "step": "停止：未确认回火"}]),
                    ("campaign_20000101_020000_2", [{"elapsed_s": 70, "step": "等待恢复前台"}]),
                    ("campaign_verify_20000101_030000_3", [{"elapsed_s": 500}]),
                    ("material_trial_tongue_20000101_030000_4", [{"elapsed_s": 500}]),
                    ("campaign_demo_20000101_040000_5", [{"elapsed_s": 80, "task_finished": True},
                                                        {"elapsed_s": 900}]),
            ):
                folder = root / name
                folder.mkdir()
                lines = [{"elapsed_s": 0, "step": "核对录像"}, {"elapsed_s": float("inf")},
                         {"elapsed_s": -1}, {"elapsed_s": True}, {"elapsed_s": "1000"}, *entries]
                (folder / "run.jsonl").write_text("\n".join(map(json.dumps, lines)) + "\n{", encoding="utf-8")
            self.assertEqual(historical_farm_seconds(root), 210)

    def test_cancelled_task_persists_duration_since_controller_start(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            info = SimpleNamespace(width=1920, height=1080, dpi=96)
            notify = Mock()
            game = Mock()
            job = SimpleNamespace(demo=True, routes=("concord",))
            with patch("concord_route.DATA", root), patch("concord_route.open_game_screen") as screen, \
                 patch("concord_route.Game", return_value=game), \
                 patch("farm_campaign.run_campaign", side_effect=RouteCancelled("F10")), \
                 patch("concord_route.time.monotonic", side_effect=(103, 108, 109)), \
                 self.assertRaises(RouteCancelled):
                screen.return_value.__enter__.return_value = (Mock(), "test capture")
                run_journaled(Mock(), info, Mock(), Mock(), "campaign_demo", 1, 70, notify,
                              campaign=job, started_at=100)
            self.assertEqual(historical_farm_seconds(root), 9)
            self.assertEqual(notify.call_args.args, ("duration", 9))
            game.release.assert_called_once()
