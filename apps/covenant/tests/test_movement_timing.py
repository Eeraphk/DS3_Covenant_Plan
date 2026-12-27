"""Post-round metrics from existing replay dispatch times. No keyboard or game access."""

from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from concord_route import SCAN_CODES, run_journaled
from replay_route import Report, RoundInterrupted, decode_report, movement_timing, play_replay


def key(ms, name, up=False):
    row = {"kind": "key_up" if up else "key_down", "scan": SCAN_CODES[name], "flags": int(up)}
    return Report(ms * 1_000_000, *decode_report(row))


def move(ms, dx, dy, flags=0):
    row = {"kind": "mouse_packet", "relative": True, "x": dx, "y": dy,
           "button_flags": flags, "button_data": 0}
    return Report(ms * 1_000_000, *decode_report(row))


def samples(reports):
    return [(i, r.ns, r.ns + i * 100_000, r.ns + i * 80_000 + 500_000)
            for i, r in enumerate(reports)]


class MovementTimingTests(TestCase):
    def test_repeated_down_does_not_shorten_a_hold_and_unfinished_keys_are_excluded(self):
        reports = [key(0, "a"), key(12, "w"), key(55, "a"), key(92, "a", True),
                   key(94, "f"), key(100, "f", True), key(102, "q")]
        rows = samples(reports)
        before = list(rows)
        result = movement_timing(reports, rows)
        self.assertEqual(rows, before)
        self.assertEqual(result["incomplete_keys"], 2)
        self.assertEqual(result["samples"], [
            dict(action="A", at_ms=0, hold_ms=92, start_late_ms=0, dispatch_delta_ms=.3, return_delta_ms=.24)])
        self.assertEqual(result["max_move_delta_ms"], .3)

    def test_camera_batches_count_motion_once_and_do_not_merge_distinct_turns(self):
        reports = [move(2, -5, 3), move(82, -25, -11, 1), move(90, 0, 0, 2), move(163, 9, 9)]
        result = movement_timing(reports, samples(reports))
        a, b = result["samples"]
        self.assertEqual((a["dx"], a["dy"], a["packets"], a["hold_ms"]), (-30, -8, 2, 80))
        self.assertEqual(b["packets"], 1)
        self.assertEqual(result["max_turn_delta_ms"], .1)

    def test_detail_is_bounded_and_worst_negative_drift_is_kept_after_cap(self):
        reports = [key(i, "d", i % 2) for i in range(120)]
        rows = samples(reports)
        rows[-1] = (119, reports[-1].ns, rows[-2][2] + 100_000, rows[-1][3])
        result = movement_timing(reports, rows)
        self.assertEqual((len(result["samples"]), result["count"]), (40, 60))
        self.assertEqual(result["max_move_delta_ms"], .9)

    def test_summary_is_calculated_after_cleanup_and_does_not_create_a_movie(self):
        game = Mock(stopped=Event(), info=SimpleNamespace(hwnd=1))
        game.windows.foreground_handle.return_value = 1
        plan = SimpleNamespace(folder=Path("sample"), reports=[key(0, "a"), key(92, "a", True)],
                               duration_ns=92_000_000, max_queue_age_ms=0)
        video = Mock(error=None, died=False, count=3)
        def run(reports, origin, guard, send, rows, **kw):
            rows.extend(samples(reports))
            return 0
        log = Mock()
        with patch("replay_route.ReplayVideo", return_value=video), \
                patch("replay_route.ReplayInput") as sender, \
                patch("replay_route.wait_until"), patch("replay_route.play_timeline", side_effect=run):
            def analyze(*args):
                sender.return_value.release.assert_called_once()
                video.close.assert_called_once()
                return movement_timing(*args)
            with patch("replay_route.movement_timing", side_effect=analyze):
                play_replay(game, plan, None, SimpleNamespace(cv=None), {}, log)
        self.assertEqual(log.call_args.kwargs["movement"]["samples"][0]["hold_ms"], 92)

    def test_bad_diagnostic_row_cannot_mask_interruption_or_skip_cleanup(self):
        game = Mock(stopped=Event(), info=SimpleNamespace(hwnd=1))
        plan = SimpleNamespace(folder=Path("sample"), reports=[key(0, "a")],
                               duration_ns=1, max_queue_age_ms=0)
        def interrupted(reports, origin, guard, send, rows, **kw):
            rows.append((42, 0, 1, 2))
            raise RoundInterrupted("原来的中断原因", died=True)
        with patch("replay_route.ReplayVideo") as video, patch("replay_route.ReplayInput") as sender, \
                patch("replay_route.play_timeline", side_effect=interrupted):
            with self.assertRaisesRegex(RoundInterrupted, "原来的中断原因"):
                play_replay(game, plan, None, SimpleNamespace(cv=None), {}, Mock())
            sender.return_value.release.assert_called_once()
            video.return_value.close.assert_called_once()

    def test_one_journal_only_and_farming_omits_individual_samples(self):
        reports = [key(0, "a"), key(92, "a", True)]
        result = movement_timing(reports, samples(reports))
        def run(game, campaign, folder, cv, log):
            log("已发送", movement=result)
        window = SimpleNamespace(width=1920, height=1080, dpi=96, hwnd=1)
        for demo in (True, False):
            mode = "campaign_demo" if demo else "campaign"
            with self.subTest(mode=mode), TemporaryDirectory() as root, \
                    patch("concord_route.DATA", Path(root)), patch("concord_route.Game"), \
                    patch("concord_route.open_game_screen", return_value=nullcontext((Mock(), "test"))), \
                    patch("farm_campaign.run_campaign", side_effect=run):
                run_journaled(Mock(), window, Event(), Mock(), mode, 1, 70, Mock(),
                              campaign=SimpleNamespace(demo=demo, routes=[1], verify_only=False))
                journal, = (p for p in Path(root).rglob("*") if p.is_file())
                self.assertEqual(journal.name, "run.jsonl")
                details, = [json.loads(l)["movement"] for l in journal.read_text(encoding="utf-8").splitlines()
                            if '"movement"' in l]
                self.assertEqual("samples" in details, demo)
                self.assertEqual(details["max_move_delta_ms"], .1)
