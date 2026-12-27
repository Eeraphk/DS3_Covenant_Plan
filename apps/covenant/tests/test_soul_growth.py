"""Round-level progress without manufacturing kill counts or drops."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2 as cv

from concord_route import RouteStop
from farm_campaign import FarmJob, ManagedRoute
from farm_progress import FarmProgress
from material_routes import ROUTE_MATERIALS
from soul_awards import CompactAwards
from tests.test_soul_awards import make_reader, review, scene


def wallet_frame(value, *, banner=False):
    f = scene(banner=banner)
    # Use a marker for the scripted OCR tests. No reward popups in this clip.
    f[0, 0] = ((value + 1) if value is not None else 0, 0, 0)
    return f


def with_wallet(values):
    reader = make_reader(known="")
    reader.soul_hud.balance = lambda f: values.get(int(f[0, 0, 0]) - 1)
    return reader


class SoulGrowthTests(TestCase):
    def test_real_decoder_accepts_narrow_one_and_keeps_evidence_across_death(self):
        reader = make_reader(known="")

        def amount(n):
            frame = scene()
            for i, digit in enumerate(reversed(str(n))):
                w = 6 if digit == "1" else 11
                x = 1800 - i * 15 - w // 2
                glyph = reader.soul_hud.digits[int(digit)] * 200
                frame[981:999, x:x+w] = cv.resize(glyph, (w, 18))[:, :, None]
            self.assertEqual(reader.soul_hud.balance(frame), n)
            return frame

        sequence = [amount(20797)] * 6 + [amount(29710)] * 3 + [amount(0)] * 5
        outcome = review(reader, sequence, False)
        self.assertTrue(outcome.has_kill)
        self.assertTrue(outcome.soul_growth)
        self.assertEqual((outcome.kills, outcome.drops, outcome.units), (0, 0, 0))

    def test_recovered_old_receipt_does_not_grant_progress_to_new_job(self):
        reader = with_wallet({0: 0, 1: 2971})
        row = review(reader, [wallet_frame(0)] * 5 + [wallet_frame(1)] * 5, False)
        with TemporaryDirectory() as td, patch("farm_campaign.time.monotonic", return_value=10) as clock:
            root = Path(td)
            progress = FarmProgress(root / "progress.json")
            progress.edit({k: {"bag": 0, "offered": 0} for k in ROUTE_MATERIALS})
            job = FarmJob((), None, progress)
            job.watch.reset()
            job.watch.failed_visits["dregs"] = 1
            log = Mock()
            runner = ManagedRoute("dregs", Mock(), job, log, Mock(), Mock(), reader)
            for i, current in enumerate((False, True)):
                folder = root / "dregs" / f"round_{i}"
                runner.begin(folder)
                clock.return_value += 20
                log.reset_mock()
                with patch.object(reader, "review", return_value=row):
                    runner.settle(folder, None, False, interrupted=True, current_run=current)
                self.assertEqual(job.watch.seconds_without_kill(), 0 if current else 20)
                self.assertEqual(job.watch.failed_visits["dregs"], 1)
                self.assertEqual(any(c.kwargs.get("notice") == "kill_confirmed"
                                     for c in log.call_args_list), current)

    def test_reference_with_only_balance_growth_does_not_require_a_fake_kill_count(self):
        a, b = wallet_frame(0), wallet_frame(1)
        reader = with_wallet({0: 0, 1: 2971})
        frames = [a] * 5 + [b] * 6
        for source in (frames, CompactAwards([a] * 11, (), soul_growth=True)):
            guard = Mock()
            self.assertIsNone(reader.calibrate_kills(source, guard))
            self.assertEqual(guard.call_count, len(frames))
            self.assertIsNone(reader.expected_kills)
            self.assertEqual(review(reader, frames).kills, 0)
        with self.assertRaisesRegex(RouteStop, "未识别到击杀"):
            reader.calibrate_kills([a] * 11, Mock())

    def test_verified_before_death_survives_zero_balance_without_inventing_stats(self):
        a, b, c, blank = wallet_frame(0), wallet_frame(1), wallet_frame(2), scene()
        reader = with_wallet({0: 26739, 1: 29710, 2: 0})
        frames = [a] * 6 + [blank] * 2 + [b] * 6 + [blank] * 4 + [c] * 6
        for complete in (True, False):
            row = review(reader, frames, complete)
            self.assertTrue(row.has_kill)
            self.assertTrue(row.soul_growth)
            self.assertEqual((row.observed_kills, row.kills, row.drops, row.units), (0, 0, 0, 0))
        self.assertFalse(review(reader, [b] * 8).has_kill)

    def test_rolling_increase_before_an_immediate_death_also_counts(self):
        values = [0] * 5 + [1, 2, 3, 4] + [None] * 3 + [0] * 3
        reader = with_wallet({0: 0, 1: 454, 2: 651, 3: 823, 4: 887})
        row = review(reader, [wallet_frame(x) for x in values], False)
        self.assertTrue(row.has_kill)
        self.assertEqual(row.kills, 0)

    def test_flicker_unknown_frames_dips_and_new_round_are_not_kills(self):
        a, b, c, blank = wallet_frame(0), wallet_frame(1), wallet_frame(2), scene()
        reader = with_wallet({0: 125, 1: 875, 2: 0})
        for frames in ([a] * 5 + [b] + [a] * 5, [a] * 5 + [c] * 5 + [a] * 6,
                       [blank] * 9 + [b] * 8, [a] + [b] * 10, [a] * 6, [b] * 6):
            self.assertFalse(review(reader, frames).has_kill)

    def test_retrieval_delayed_payment_ignored_but_can_detect_later_growth(self):
        a, b, c = [wallet_frame(i) for i in range(3)]
        reader = with_wallet({0: 2700, 1: 9000, 2: 11971})
        for mode in ("prompt", "banner"):
            with self.subTest(mode=mode):
                start = wallet_frame(0, banner=mode == "banner")
                reader.soul_hud.retrieval_prompt = lambda f: mode == "prompt" and f is start
                span = [a] * 6 + [start] * 3 + [a] * 14 + [b] * 36
                self.assertFalse(review(reader, span).has_kill)
                self.assertTrue(review(reader, span + [c] * 7).has_kill)
                self.assertTrue(review(reader, [a] * 7 + [b] * 8 + span, False).has_kill)

    def test_precise_events_win_over_wallet_and_progress_never_crosses_rounds(self):
        a, b = wallet_frame(0), wallet_frame(1)
        reader = with_wallet({0: 3000, 1: 6000})
        row = review(reader, [a] * 6 + [scene("3000")] * 5 + [b] * 8)
        self.assertEqual((row.has_kill, row.soul_growth, row.observed_kills, row.kills), (True, False, 1, 1))
        self.assertFalse(review(reader, [b] * 7).has_kill)

    def test_every_route_resets_three_rounds_rotation_and_shutdown_but_not_statistics(self):
        with TemporaryDirectory() as td, patch("farm_campaign.time.monotonic", return_value=10) as clock:
            root = Path(td)
            progress = FarmProgress(root / "progress.json")
            progress.edit({k: {"bag": 0, "offered": 0} for k in ROUTE_MATERIALS})
            job = FarmJob((), None, progress)
            job.watch.shutdown_enabled = True
            a, b = wallet_frame(0), wallet_frame(1)
            for key in ROUTE_MATERIALS:
                with self.subTest(key=key):
                    reader = with_wallet({0: 26739, 1: 29710})
                    log = Mock()
                    runner = ManagedRoute(key, Mock(), job, log, Mock(), Mock(), reader)
                    job.watch.reset()
                    runner.zero_kill_rounds = runner.zero_kill_deaths = 2
                    folder = root / key / 'round_000001'
                    runner.begin(folder)
                    clock.return_value += 270
                    row = review(reader, [a] * 4 + [b] * 7 + [scene()] * 4, False)
                    with patch.object(reader, 'review', return_value=row):
                        self.assertFalse(runner.finish(folder, None, False, died=True))
                    self.assertEqual((runner.zero_kill_rounds, runner.zero_kill_deaths), (0, 0))
                    self.assertEqual(job.watch.stall_deadline, clock.return_value + 300)
                    self.assertEqual(job.watch.switch_at, clock.return_value + 600)
                    text = " ".join(c.args[0] for c in log.call_args_list)
                    self.assertIn("至少击杀 1 次", text)
                    self.assertNotIn("识别击杀 0", text)
                    self.assertNotIn("未识别到击杀", text)
                    self.assertTrue(any(c.kwargs.get("notice") == "kill_confirmed" for c in log.call_args_list))
            self.assertTrue(all(r["kills"] == 0 and r["units"] == 0 for r in progress.data["receipts"].values()))
