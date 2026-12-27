"""Offline HUD evidence tests with synthetic frames and disposable ledgers."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2 as cv
import numpy as np

from battle_recording import validate_retrievals
from concord_route import RouteStop
from farm_campaign import FarmJob, ManagedRoute
from farm_evidence import EvidenceReader, FarmSamples, SOUL_BOX, crop, write_png
from farm_progress import FarmProgress
from material_routes import ROUTE_MATERIALS
from soul_awards import CompactAwards, confirmed_awards


def scene(amount="", *, banner=False, light=183, dx=0):
    frame = np.zeros((1080, 1920, 3), np.uint8)
    if amount:
        x = 1722 + 85 - len(amount) * 16 + dx
        cv.line(frame, (x - 6, 958), (x + 6, 958), (light,) * 3)
        cv.line(frame, (x, 952), (x, 964), (light,) * 3)
        for i, digit in enumerate(amount):
            cv.putText(frame, digit, (x + 8 + 16 * i, 965), cv.FONT_HERSHEY_SIMPLEX,
                       .82, (light,) * 3, 1, cv.LINE_AA)
    if banner:
        # Bright strokes and spaces of the game-centred recovery notice.
        for x in [534, 590, 626, 670, 706, 858, 930, 1014, 1070, 1142, 1182, 1326, 1394, 1442]:
            cv.line(frame, (x, 490), (x, 585), (220, 205, 153), 8)
    return frame


def make_reader(known="900", expected=1):
    name = np.zeros((37, 313, 3), np.uint8)
    icon = np.zeros((74, 116, 3), np.uint8)
    models = [crop(scene(known), SOUL_BOX)] if known else []
    reader = EvidenceReader(cv, np, name, icon, {}, models)
    reader.expected_kills = expected
    reader.pickup = lambda f: ()
    return reader


def review(reader, frames, complete=True):
    vision = SimpleNamespace(sees=lambda *_: False)
    return reader.scan(((i / 12, frame) for i, frame in enumerate(frames)), vision, complete)


class SoulAwardTests(TestCase):
    def test_only_real_kills_clear_no_kill_rounds_and_timer_for_every_route(self):
        blank = scene()
        lost, kill = scene("2971", banner=True), scene("2971")
        with TemporaryDirectory() as td, patch("farm_campaign.time.monotonic", return_value=0) as clock:
            root = Path(td)
            progress = FarmProgress(root / "progress.json")
            progress.edit({k: {"bag": 0, "offered": 0} for k in ROUTE_MATERIALS})
            job = FarmJob((), None, progress)
            for k in ROUTE_MATERIALS:
                with self.subTest(material=k):
                    reader = make_reader()
                    runner = ManagedRoute(k, Mock(), job, Mock(), Mock(), Mock(), reader)
                    job.watch.reset()
                    for index, image in enumerate((lost, lost, kill), 1):
                        clock.return_value += 20
                        folder = root / k / f"round_{index}"
                        runner.begin(folder)
                        frames = [blank, image, image, image] + [blank] * 6
                        with patch.object(reader, "review", return_value=review(reader, frames, False)):
                            self.assertFalse(runner.finish(folder, None, False, died=True))
                        zero = index if image is lost else 0
                        self.assertEqual((runner.zero_kill_rounds, runner.zero_kill_deaths), (zero, zero))
                        self.assertEqual(job.watch.seconds_without_kill(), 20 * zero)
            rows, pending = progress.snapshot()
            self.assertIsNone(pending)
            self.assertTrue(all(row["bag"] == 0 for row in rows))

    def test_ending_before_banner_or_losing_centre_picture_does_not_count_recovery(self):
        reader = make_reader()
        prompt, reward = scene(), scene("2971")
        reader.soul_hud.retrieval_prompt = lambda f: f is prompt
        prefix = [prompt, prompt, reward, reward]
        self.assertEqual(review(reader, prefix, False).observed_kills, 0)
        self.assertEqual(review(reader, prefix + [reward] * 6).observed_kills, 0)
        reader.soul_hud.retrieval_prompt = lambda f: True
        self.assertEqual(review(reader, prefix + [reward] * 6).observed_kills, 1)

    def test_retrieval_cannot_be_installed_as_an_award(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "input.png"
            write_png(path, scene("2971", banner=True), cv)
            samples = FarmSamples(path.parent / "samples", cv, np)
            with self.assertRaisesRegex(RouteStop, "取回"):
                samples.add("kill", path)
            self.assertFalse(list(samples.path.glob("*")))

    def test_legacy_amount_is_not_a_blacklist_and_context_only_applies_to_calibration(self):
        frames = [scene("6300")] * 8
        reader = make_reader(known="")
        self.assertEqual(reader.calibrate_kills(frames, Mock()), 1)
        with self.assertRaisesRegex(RouteStop, "未识别到击杀"):
            reader.calibrate_kills(CompactAwards(frames, (3,)), Mock())
        self.assertEqual(review(reader, frames).observed_kills, 1)
        for bad in ([3, 3], [8], [-1], [True], [3.0], ["3"], [4, 2], None):
            with self.assertRaises(ValueError):
                validate_retrievals(bad, 8)
        self.assertEqual(validate_retrievals([0, 3, 7], 8), (0, 3, 7))

    def test_simultaneous_recovery_needs_separate_stable_credit_for_another_kill(self):
        kill, blank = scene("750"), scene()
        mixed, bell = scene("750", banner=True), scene(banner=True)
        frames = [kill] * 7 + [blank] * 5 + [mixed] * 7 + [bell] * 31
        for after, expected in ((2250, 2), (1500, 1), (None, 1), (2251, 1)):
            with self.subTest(after=after):
                reader = make_reader(known="", expected=2)
                hud = reader.soul_hud
                hud.gain = lambda *_: 750
                hud.balance = lambda f: 0 if f is kill else (750 if f is mixed else after)
                out = set()
                records = list(confirmed_awards(enumerate(frames), reader.sees_award, hud,
                                                export_retrievals=out))
                self.assertEqual(sum(bool(v) for _, _, v in records), expected)
                self.assertEqual(out, set() if expected == 2 else {12})
                self.assertEqual(review(reader, frames).observed_kills, expected)
                self.assertEqual(reader.calibrate_kills(CompactAwards(frames, tuple(out)), Mock()), expected)
                if expected == 2:
                    self.assertEqual(next(v.stamp for _, _, v in records if hasattr(v, 'stamp')), 13)

    def test_kill_still_rolling_into_wallet_when_retrieving_is_not_counted_twice(self):
        kill, blank = scene("750"), scene()
        lost, bell = scene("6300", banner=True), scene(banner=True)
        frames = [kill] * 6 + [blank] * 4 + [lost] * 7 + [bell] * 32
        for before in (0, None):
            reader = make_reader(known="")
            hud = reader.soul_hud
            hud.gain = lambda f, loc: 750 if f is kill else 6300
            hud.balance = lambda f: before if f is kill else (0 if f is lost else 7050)
            self.assertEqual(review(reader, frames).observed_kills, 1)
            self.assertEqual(reader.calibrate_kills(frames, Mock()), 1)

    def test_no_earlier_kill_or_new_reward_cannot_validate_a_recovery(self):
        kill, blank = scene("750"), scene()
        mixed, bell = scene("750", banner=True), scene(banner=True)
        recover = [mixed] * 7 + [bell] * 9
        reader = make_reader(known="")
        reader.soul_hud.gain = lambda *_: 750
        reader.soul_hud.balance = lambda f: 0 if f is kill else (750 if f is mixed else 2250)
        self.assertEqual(review(reader, recover + [blank] * 40).observed_kills, 0)
        sequence = [kill] * 6 + [blank] * 5 + recover + [kill] * 7 + [blank] * 40
        self.assertEqual(review(reader, sequence).observed_kills, 2)

    def test_different_reward_amount_works_for_custom_recording_and_farming(self):
        for amount in ("95", "480", "525", "750", "2971", "3750", "6000", "19800", "123456"):
            with self.subTest(amount=amount):
                frames = [scene(), scene(amount, dx=-1), scene(amount, dx=1), scene(amount), scene()]
                reader = make_reader()
                row = review(reader, frames)
                self.assertEqual((row.observed_kills, row.kills, row.units, row.drops), (1, 1, 0, 0))
                self.assertEqual(reader.calibrate_kills(frames, Mock()), 1)
                partial = review(reader, frames, complete=False)
                self.assertEqual((partial.observed_kills, partial.kills), (1, 0))

    def test_retrieval_rejects_even_an_exact_amount_despite_late_banner(self):
        for amount in ("900", "2971", "6300"):
            for delay in (0, 2, 3, 4):
                with self.subTest(amount=amount, delay=delay):
                    frames = [scene(amount, banner=i >= delay) for i in range(7)]
                    row = review(make_reader(), frames)
                    self.assertEqual((row.observed_kills, row.kills, row.units), (0, 0, 0))

    def test_retrieval_does_not_swallow_a_later_kill_during_banner_fade(self):
        lost, bell, kill = scene("900", banner=True), scene(banner=True), scene("2971", banner=True)
        frames = [lost] * 6 + [bell] * 8 + [kill] * 4
        events = [t for t, _, value in make_reader().kill_events(enumerate(frames)) if value]
        self.assertEqual(events, [15])

    def test_one_animation_one_award_and_ordinary_award_keeps_original_timestamp(self):
        a, b, blank = scene("900"), scene("2971"), scene()
        frames = [a, a, blank, b, a, blank, blank, b, b] + [blank] * 6 + [b, b]
        result = list(make_reader(expected=2).kill_events(enumerate(frames)))
        self.assertEqual([t for t, _, _ in result], list(range(len(frames))))
        self.assertTrue(all(f is frames[t] for t, f, _ in result))
        self.assertEqual([t for t, _, value in result if value], [1, 16])

    def test_noise_cross_alone_balance_and_a_single_frame_are_not_kills(self):
        empty = scene()
        cross = scene("2971")
        cross[937:968, 1750:1830] = 0
        digits = scene("2971")
        digits[937:968, 1720:1750] = 0
        wallet = np.roll(scene("2971"), 36, axis=0)
        noise = np.random.default_rng(16).integers(0, 256, (41, 137, 3), dtype=np.uint8)
        clutter = scene()
        crop(clutter, SOUL_BOX)[:] = noise
        for visible in (cross, digits, wallet, clutter, scene(banner=True)):
            frames = [visible] * 5 + [empty] * 4 + [scene("2971"), empty]
            self.assertEqual(review(make_reader(), frames).observed_kills, 0)
