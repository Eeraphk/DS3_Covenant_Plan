"""Farming tests with temporary ledgers and no live game inputs."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from concord_route import (GameFocusLost, GameFocusTimeout, GameWindowUnavailable, RecoverableRouteStop,
                           RouteCancelled, RouteStop)
from farm_campaign import (
    MATERIAL_ARRIVAL_GRACE, FarmJob, FarmRoute, FarmStalled, ManagedRoute, RestartRoute, return_to_firelink, run_campaign,
    return_with_retries, settle_interrupted_round, wait_for_farm_window,
)
from farm_evidence import EvidenceReader, RoundEvidence, UnreadableRoundEvidence, save_recovery_pickup
from replay_route import NS, pickup_rows
from farm_progress import FarmProgress
from material_routes import ROUTE_MATERIALS


class ProgressTests(unittest.TestCase):
    def test_old_pickup_receipts_count_one_positive_without_changing_inventory_or_ledger(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "progress.json"
            progress = FarmProgress(path)
            progress.edit({key: {"bag": 4, "offered": 0} for key in ROUTE_MATERIALS})
            progress.begin("dregs", "attempt/round1")
            progress.commit("attempt/round1", units=2, kills=1, drops=0, evidence=("proof.png",))
            progress.begin("dregs", "attempt/round2")
            progress.commit("attempt/round2", units=1, kills=2, drops=1, evidence=("proof2.png",))
            before = path.read_bytes()
            row = next(row for row in FarmProgress(path).snapshot()[0] if row["id"] == "dregs")
            self.assertEqual((row["bag"], row["kills"], row["drops"]), (7, 4, 2))
            self.assertEqual(path.read_bytes(), before)

    def test_round_receipt_is_idempotent_and_inventory_is_independent_of_rate(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "progress.json"
            progress = FarmProgress(path)
            rows = {row["id"]: {"bag": 0, "offered": 0}
                    for row in progress.snapshot()[0]}
            rows["concord"].update(bag=10, offered=2)
            progress.edit(rows)
            progress.begin("concord", "attempt/round1")
            self.assertEqual(progress.commit("attempt/round1", units=2, kills=3, drops=1), 16)
            progress = FarmProgress(path)
            progress.commit("attempt/round1", units=2, kills=3, drops=1)
            row = progress.snapshot()[0][0]
            self.assertEqual((row["bag"], row["kills"], row["drops"]), (12, 3, 1))

    def test_interrupted_round_survives_restart_and_reconciles_once(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "progress.json"
            progress = FarmProgress(path)
            rows = {key: {"bag": 0, "offered": 0} for key in ROUTE_MATERIALS}
            progress.edit(rows)
            progress.begin("concord", "attempt/round1")
            progress = FarmProgress(path)
            self.assertEqual(progress.snapshot()[1]["id"], "attempt/round1")
            with self.assertRaises(RouteStop):
                progress.begin("sunlight", "attempt/round2")
            rows["concord"]["bag"] = 2
            progress.edit(rows, reconcile=True)
            self.assertIsNone(progress.snapshot()[1])
            self.assertTrue(progress.data["receipts"]["attempt/round1"]["reconciled"])
            with self.assertRaises(RouteStop):
                progress.begin("concord", "attempt/round1")

    def test_old_settled_round_with_pending_marker_keeps_receipt_and_allows_next_round(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "progress.json"
            progress = FarmProgress(path)
            progress.edit({key: {"bag": 0, "offered": 0} for key in ROUTE_MATERIALS})
            old_id = "attempt/round1"
            progress.begin("tongue", old_id)
            progress.commit(old_id, units=1, kills=1, drops=1, evidence=("proof.png",))
            data = json.loads(path.read_text(encoding="utf-8"))
            data["pending"] = {"id": old_id, "material": "tongue", "evidence": ["proof.png"]}
            path.write_text(json.dumps(data), encoding="utf-8")
            before = path.read_bytes()

            progress = FarmProgress(path)
            rows, pending = progress.snapshot()
            self.assertIsNone(pending)
            self.assertEqual(next(row["bag"] for row in rows if row["id"] == "tongue"), 1)
            self.assertEqual(path.read_bytes(), before)
            with self.assertRaises(RouteStop):
                progress.begin("tongue", old_id)
            progress.begin("dregs", "attempt/round2")
            self.assertEqual(progress.data["receipts"][old_id], data["receipts"][old_id])
            self.assertEqual(progress.snapshot()[1]["id"], "attempt/round2")

    def test_old_and_submitted_custom_goals_use_achievement_targets(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "progress.json"
            rows = {key: {"bag": 3, "offered": 1, "goal": 1} for key in ROUTE_MATERIALS}
            progress = FarmProgress(path)
            progress.edit(rows)
            self.assertEqual([row["goal"] for row in progress.snapshot()[0]], [30, 30, 30, 30, 10, 10])
            old = json.loads(path.read_text(encoding="utf-8"))
            old["materials"]["tongue"].update(goal=99, kills=5, drops=2)
            path.write_text(json.dumps(old), encoding="utf-8")

            progress = FarmProgress(path)
            tongue = next(row for row in progress.snapshot()[0] if row["id"] == "tongue")
            self.assertEqual((tongue["remaining"], tongue["kills"], tongue["drops"]), (6, 5, 2))
            progress.begin("tongue", "attempt/round1")
            self.assertEqual(progress.commit("attempt/round1", units=6, kills=1, drops=1), 0)


class EvidenceTests(unittest.TestCase):
    @staticmethod
    def pickup_screen(*rows):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        for slot, (name, number) in enumerate(rows):
            y = 849 - slot * 120
            cv2.putText(frame, name, (750, y), cv2.FONT_HERSHEY_SIMPLEX, .9, (235,) * 3, 2)
            cv2.putText(frame, name[0], (646, y), cv2.FONT_HERSHEY_SIMPLEX, .9, (235,) * 3, 2)
            cv2.putText(frame, number, (1264, y), cv2.FONT_HERSHEY_SIMPLEX, .65, (235,) * 3, 2)
        return frame

    def test_reference_sets_expected_kills_from_observed_events(self):
        reader = EvidenceReader.__new__(EvidenceReader)
        reader.expected_kills = 2
        reader.kill_events = lambda frames, **_: ((stamp, None, hit) for stamp, hit in frames)
        guard = Mock()
        self.assertEqual(reader.calibrate_kills([False, True, False, True, False, True], guard), 3)
        self.assertEqual(reader.expected_kills, 3)
        self.assertEqual(guard.call_count, 6)
        with self.assertRaisesRegex(RouteStop, "战斗参考录像未识别到击杀"):
            reader.calibrate_kills([False, False], guard)

    def test_thin_pickup_digit_can_fill_its_thresholded_bounding_box(self):
        reader = EvidenceReader.__new__(EvidenceReader)
        reader.cv = cv2
        reader.np = np
        model = np.full((24, 16), 255, dtype=np.uint8)
        reader.quantities = {"1": [reader.pad_digit(model, 2)]}
        image = np.zeros((36, 62, 3), dtype=np.uint8)
        image[10:24, 29:31] = 255
        self.assertEqual(reader.read_number(image), 1)
        self.assertIsNone(reader.read_number(np.zeros_like(image)))

    def test_scrolling_retains_a_confirmed_quantity_only_for_the_same_row(self):
        reader = EvidenceReader.__new__(EvidenceReader)
        reader.cv = cv2
        reader.np = np
        reader.ink_kernel = np.ones((3, 3), np.uint8)

        screen = self.pickup_screen
        proof, shard, armor = ("Proof", "1"), ("Shard", "1"), ("Armor", "1")
        old = screen(proof, shard, armor, ("Helm", "1"))
        old_rows = 1, 0, 0, 0
        new_rows = 0, 0, None, 0, 0
        new = screen(shard, ("Shield", "1"), proof, shard, armor)
        self.assertEqual((pickup_rows(old, cv2), pickup_rows(new, cv2)), (4, 5))
        self.assertEqual(reader.recover_scrolled_pickups(old, old_rows, new, new_rows), (0, 0, 1, 0, 0))

        changed_quantity = screen(shard, ("Shield", "1"), ("Proof", "2"), shard, armor)
        self.assertEqual(reader.recover_scrolled_pickups(old, old_rows, changed_quantity, new_rows), new_rows)
        broken_alignment = screen(shard, ("Shield", "1"), proof, armor, shard)
        self.assertEqual(reader.recover_scrolled_pickups(old, old_rows, broken_alignment, new_rows), new_rows)

        extra_pickup = screen(proof, ("Shield", "1"), proof, shard, armor)
        two_unclear = None, 0, None, 0, 0
        self.assertEqual(reader.recover_scrolled_pickups(old, old_rows, extra_pickup, two_unclear),
                         (None, 0, 1, 0, 0))

    def test_existing_pickup_row_stays_confirmed_when_ordinary_items_are_added_above_it(self):
        reader = EvidenceReader.__new__(EvidenceReader)
        reader.cv, reader.expected_kills = cv2, 2
        reader.ink_kernel = np.ones((3, 3), np.uint8)
        reader.kill_events = lambda frames, **_: iter(frames)
        screen = self.pickup_screen
        orb, tongue = ("Orb", "1"), ("Tongue", "1")
        empty, old = screen(), screen(orb, tongue)
        vision = SimpleNamespace(sees=lambda *_: False)
        for new, rows, units, uncertain in (
                (screen(orb, tongue, ("Sword", "1"), ("Mask", "1"), ("Armor", "1")), (0, 1, 0, 0, 0), 1, False),
                (screen(("Ring", "1"), tongue, ("Armor", "1")), (0, 1, 0), 1, True),
                (screen(orb, tongue, tongue), (0, 1, 1), 2, False)):
            with self.subTest(rows=rows):
                by_frame = {id(empty): (), id(old): (0, 1), id(new): rows}
                reader.pickup = lambda frame: by_frame[id(frame)]
                result = reader.scan(((0, old, True), (1, old, False), (2, empty, False),
                                      (3, empty, True), (4, new, False), (5, new, False)), vision, True)
                self.assertEqual((result.units, result.uncertain), (units, uncertain))

    def scan(self, sequence, expected=2, complete=True):
        reader = EvidenceReader.__new__(EvidenceReader)
        reader.expected_kills = expected
        reader.kill_events = lambda frames, **_: iter(frames)
        reader.pickup = lambda frame: frame[0]
        reader.retains_pickup_stack = Mock(return_value=False)
        vision = SimpleNamespace(sees=lambda frame, kind: frame[1] == kind)
        return reader.scan(((index, (rows, screen), kill)
                            for index, (rows, screen, kill) in enumerate(sequence)), vision, complete)

    def test_reappearing_popup_and_stacked_quantity(self):
        empty = (), "", False
        kill = (), "", True
        pickup = (2,), "", False
        result = self.scan([kill, kill, empty, pickup, pickup, empty, empty, pickup, pickup])
        self.assertEqual(result.units, 2)
        self.assertFalse(result.uncertain)
        # The popup proves one positive result. The other kill remains ambiguous.
        self.assertEqual((result.kills, result.drops), (1, 1))
        result = self.scan([kill, pickup, pickup, empty, empty, pickup, pickup], expected=1)
        self.assertEqual((result.units, result.kills, result.drops), (2, 1, 1))

    def test_interrupted_pickup_frames_extend_the_same_round(self):
        reader = EvidenceReader.__new__(EvidenceReader)
        reader.cv, reader.np, reader.expected_kills = cv2, np, 1
        kill = np.zeros((1080, 1920, 3), dtype=np.uint8)
        first = kill.copy()
        first[0, 0] = 1
        second = first.copy()
        reader.kill_events = lambda frames, **_: ((stamp, frame, stamp == 1) for stamp, frame in frames)
        reader.pickup = lambda frame: (int(frame[0, 0, 0]),) if frame[0, 0, 0] else ()
        vision = SimpleNamespace(sees=lambda *_: False)
        for final_quantity in (1, 2):
            with self.subTest(final_quantity=final_quantity), TemporaryDirectory() as directory:
                folder = Path(directory)
                (folder / "frames.jsonl").write_text(json.dumps({"t_ns": NS}) + "\n", encoding="utf-8")
                second[0, 0] = final_quantity
                save_recovery_pickup(folder, ((2 * NS, first), (3 * NS, second)), cv2)
                stream = Mock()
                stream.read.return_value = (True, kill)
                with patch.object(cv2, "VideoCapture", return_value=stream), \
                     patch("farm_evidence.pickup_rows", return_value=1):
                    result = reader.review(folder, vision, False, Mock())
                self.assertEqual(result.observed_kills, 1)
                if final_quantity == 1:
                    self.assertEqual((result.units, result.kills, result.drops), (1, 1, 1))
                    self.assertFalse(result.uncertain)
                else:
                    self.assertTrue(result.uncertain)

    def test_partial_replay_keeps_a_pickup_confirmed_before_the_broken_frame(self):
        reader = EvidenceReader.__new__(EvidenceReader)
        reader.cv, reader.np = cv2, np
        reader.kill_events = lambda frames, **_: ((stamp, frame, stamp == 1) for stamp, frame in frames)
        reader.pickup = lambda frame: (1,) if frame == "pickup" else ()
        vision = SimpleNamespace(sees=lambda *_: False)
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            journal = folder / "frames.jsonl"
            journal.write_text("".join(json.dumps({"t_ns": index * NS}) + "\n" for index in range(1, 4)) + "{",
                               encoding="utf-8")
            stream = Mock()
            for allow_partial in (False, True):
                stream.read.side_effect = ((True, "kill"), (True, "pickup"), (True, "pickup"))
                with patch.object(cv2, "VideoCapture", return_value=stream):
                    if allow_partial:
                        result = reader.review(folder, vision, False, Mock(), allow_partial=True)
                        self.assertEqual((result.units, result.kills, result.drops, result.uncertain), (1, 1, 1, True))
                    else:
                        with self.assertRaises(UnreadableRoundEvidence):
                            reader.review(folder, vision, False, Mock())

    def test_corpse_and_same_quantity_after_new_kill_remain_uncertain(self):
        empty = (), "", False
        kill = (), "", True
        pickup = (0, 1), "", False
        stacked = (0, 1, 0, 0, 0), "", False
        result = self.scan([kill, pickup, pickup, empty, empty, kill, stacked, stacked])
        self.assertEqual(result.units, 1)
        self.assertTrue(result.uncertain)
        result = self.scan([kill, ((), "corpse", False)], expected=1)
        self.assertEqual(result.kills, 0)
        self.assertEqual(self.scan([kill, empty], expected=1).kills, 1)
        self.assertEqual(self.scan([kill, empty], expected=1, complete=False).kills, 0)

    def test_only_a_new_readable_stack_resolves_a_search_prompt(self):
        kill = (), "", True
        search = (), "corpse", False
        other = (0,), "", False
        empty = (), "", False
        result = self.scan([kill, search, other, other], expected=1)
        self.assertEqual((result.observed_kills, result.kills, result.drops, result.units), (1, 1, 0, 0))
        self.assertFalse(result.uncertain)
        result = self.scan([kill, search, other, other, kill, search])
        self.assertEqual((result.observed_kills, result.kills), (2, 1))
        result = self.scan([kill, other, ((0,), "corpse", False), other], expected=1)
        self.assertEqual((result.observed_kills, result.kills), (1, 0))
        result = self.scan([kill, search] + [empty] * 13 + [kill, search, other, other])
        self.assertEqual((result.observed_kills, result.kills), (2, 1))
        unclear = (None,), "", False
        result = self.scan([kill, search, unclear, unclear], expected=1)
        self.assertTrue(result.uncertain)
        self.assertEqual(result.kills, 0)
        mixed = (None, 1), "", False
        result = self.scan([kill, search, mixed, mixed], expected=1)
        self.assertTrue(result.uncertain)
        self.assertEqual((result.units, result.kills, result.drops), (1, 1, 1))
        result = self.scan([kill, search, other, other] + [empty] * 13 + [kill, search, unclear, unclear])
        self.assertTrue(result.uncertain)
        self.assertEqual((result.observed_kills, result.kills), (2, 1))


class CampaignTests(unittest.TestCase):
    def test_consecutive_zero_kills_include_interruptions_and_settle_once_before_restarting(self):
        with TemporaryDirectory() as temp, patch("farm_campaign.time.monotonic", return_value=100) as clock:
            root = Path(temp)
            progress = FarmProgress(root / "progress.json")
            progress.edit({key: {"bag": 0, "offered": 0} for key in ROUTE_MATERIALS})
            job = FarmJob((), None, progress)
            reader = Mock()
            job.watch.reset()
            for sequence in (("lost", "lost", "lost"), ("died", "lost", "complete")):
                runner = ManagedRoute("shackle", Mock(), job, Mock(), Mock(), Mock(), reader)
                for index, kind in enumerate(("lost", "lost", "kill", *sequence), 1):
                    clock.return_value += 25
                    folder = root / f"visit_{sequence[0]}" / f"round_{index}"
                    runner.begin(folder)
                    # A real kill can be seen during a partial replay even if rate statistics exclude it.
                    reader.review.return_value = RoundEvidence(0, int(kind == "kill"), 0, 0, False, ())
                    if index < 6:
                        self.assertFalse(runner.finish(folder, None, kind == "complete", died=kind == "died"))
                    else:
                        with self.assertRaisesRegex(RestartRoute, "连续 3 轮"):
                            runner.finish(folder, None, kind == "complete", died=kind == "died")
                self.assertEqual(job.watch.seconds_without_kill(), 75)
                self.assertIsNone(progress.snapshot()[1])
            self.assertEqual(len(FarmProgress(progress.path).data["receipts"]), 12)

    def test_no_kill_clock_survives_switches_and_ignores_old_receipts(self):
        with TemporaryDirectory() as temp, patch("farm_campaign.time.monotonic", return_value=0) as clock:
            progress = Mock(path=Path(temp) / "progress.json")
            progress.commit.return_value = 9
            job = FarmJob((), None, progress)
            job.watch.stall_minutes = 30
            job.watch.shutdown_enabled = True
            self.assertFalse(job.watch.rotation_due())
            job.watch.reset()
            reader = Mock()
            reader.review.return_value = RoundEvidence(0, 1, 0, 0, False, ())
            pending = {"id": "past/round_1", "material": "dregs"}
            clock.return_value = 599
            settle_interrupted_round(Mock(), job, pending, {"dregs": reader}, Mock(), Mock(), current_run=False)
            self.assertFalse(job.watch.rotation_due())
            for elapsed in (600, 1200):
                clock.return_value = elapsed
                self.assertTrue(job.watch.rotation_due())
                job.watch.rotated()
                self.assertFalse(job.watch.rotation_due())
            clock.return_value = 1799
            job.watch.check_stall()
            clock.return_value = 1800
            with self.assertRaises(FarmStalled):
                job.watch.check_stall()
            job.watch.shutdown_enabled = False
            self.assertTrue(job.watch.rotation_due())
            settle_interrupted_round(Mock(), job, pending, {"dregs": reader}, Mock(), Mock())
            self.assertEqual(job.watch.seconds_without_kill(), 0)
            self.assertFalse(job.watch.rotation_due())

    def test_stuck_window_protection_is_opt_in_and_f10_wins(self):
        for enabled, cancel in ((False, False), (True, False), (True, True)):
            with self.subTest(enabled=enabled, cancel=cancel), patch("farm_campaign.time.monotonic", return_value=0) as clock:
                game = Mock()
                job = FarmJob((), None, Mock())
                job.watch.shutdown_enabled = enabled
                job.watch.reset()
                def wait(seconds):
                    clock.return_value += seconds
                    if cancel and clock.return_value >= 300:
                        game.check_stop.side_effect = RouteCancelled("F10")
                def guard():
                    if clock.return_value < 28800:
                        raise GameFocusLost()
                game.guard.side_effect = guard
                game.recover_focus.side_effect = GameWindowUnavailable("等待前台超时")
                game.stopped.wait.side_effect = wait
                if enabled:
                    with self.assertRaises(RouteCancelled if cancel else FarmStalled):
                        wait_for_farm_window(game, Mock(), watch=job.watch)
                    self.assertEqual(clock.return_value, 300)
                else:
                    with self.assertRaisesRegex(RouteStop, "原游戏窗口连续"):
                        wait_for_farm_window(game, Mock(), watch=job.watch)
                    self.assertEqual(clock.return_value, 300)
                game.recover_focus.assert_called_once()
                game.tap.assert_not_called()

    def test_three_interruptions_reenter_then_ten_minutes_rotates_only_selected_routes(self):
        for keys in (("shackle", "dregs"), ("shackle",)):
            with self.subTest(keys=keys), TemporaryDirectory() as temp:
                root = Path(temp)
                routes = tuple(FarmRoute(key, None, {"outbound": key, "inbound": key}, None) for key in keys)
                progress = FarmProgress(root / "progress.json")
                progress.edit({key: {"bag": 0, "offered": 0} for key in ROUTE_MATERIALS})
                job = FarmJob(routes, None, progress, rotate_on_drop=len(keys) > 1)
                prepared = (Mock(first_ns=0, duration_ns=1), object(), {}, None)
                history = []
                def farm(_game, key, _battle, directory, *_args, managed, **_kwargs):
                    history.append(key)
                    if len(history) == 3:
                        raise RouteCancelled("test finished")
                    managed.reader.review.return_value = RoundEvidence(0, 0, 0, 0, False, ())
                    for number in range(1, 4):
                        folder = directory / f"round_{number}"
                        managed.begin(folder)
                        clock.return_value = 30 * number if len(history) == 1 else 600
                        managed.finish(folder, None, False)
                    self.fail("Expected recovery before another coin")
                with patch("farm_campaign.time.monotonic", return_value=0) as clock, \
                     patch("farm_campaign.open_battle_recording"), patch("farm_campaign.load_calibrated_vision"), \
                     patch("farm_campaign.material_landing"), patch("farm_campaign.Recovery"), patch("farm_campaign.load_leg"), \
                     patch("farm_campaign.same_firelink_arrival", return_value=True), patch("farm_campaign.FarmSamples"), \
                     patch("farm_campaign.validate_material_travel", return_value={"inbound": Mock(), "outbound": Mock()}), \
                     patch("farm_campaign.prepare_material_farm", return_value=prepared), \
                     patch("farm_campaign.return_to_firelink") as home, patch("farm_campaign.follow_leg"), \
                     patch("farm_campaign.run_material_farm", side_effect=farm):
                    with self.assertRaisesRegex(RouteCancelled, "test finished"):
                        run_campaign(Mock(), job, root, cv2, Mock())
                self.assertEqual(history, ["shackle", "shackle", keys[-1]])
                self.assertEqual(home.call_count, 2)
                self.assertIsNone(progress.snapshot()[1])
                self.assertEqual(len(progress.data["receipts"]), 4)

    def test_startup_confirms_firelink_choice_and_waits_for_loading(self):
        field, last, firelink, hub, unknown = (object() for _ in range(5))
        for state, inputs, error in (
                (field, ["r", "up", "e"], None),
                (last, ["up", "up", "e"], None),
                (firelink, ["e"], None),
                (hub, [], None),
                (unknown, [], "未识别可操作场景"),
                (None, [], "F10"),
        ):
            with self.subTest(state=state):
                recovery = Mock()
                vision = recovery.vision
                live = state
                vision.bonfire_menu.return_value = False
                vision.sees.side_effect = lambda image, tag: (
                    tag == "return_item" and image is field
                    or tag == "return_dialog" and image in (last, firelink))
                vision.last_bonfire.side_effect = lambda image: image is last
                vision.firelink_bonfire.side_effect = lambda image: image is firelink

                def observe(predicate, _seconds):
                    if live is None:
                        raise RouteCancelled("F10")
                    return live if predicate(live) else None

                def tap(key):
                    nonlocal live
                    if state is last and key == "up" and recovery.game.tap.call_count == 1:
                        return
                    live = {"r": last, "up": firelink, "e": hub}[key]

                recovery.observe.side_effect = observe
                recovery.game.tap.side_effect = tap
                recovery.game.frame.side_effect = lambda: live
                with patch("farm_campaign.material_field_ready", side_effect=lambda image, *_: image in (field, hub)), \
                     patch("farm_campaign.arrival_title_visible", return_value=False), \
                     patch("farm_campaign.health_visible", return_value=False), \
                     patch("farm_campaign.wait_for_material_return", side_effect=lambda *_, **__: live) as loading:
                    if error:
                        with self.assertRaisesRegex(RouteStop, error):
                            return_to_firelink(recovery, lambda image: image is hub, [], Mock())
                    else:
                        self.assertIs(return_to_firelink(recovery, lambda image: image is hub, [], Mock()), hub)
                self.assertEqual(recovery.game.tap.call_args_list, [call(key) for key in inputs])
                self.assertEqual(recovery.select_slot.call_count, int(state is field))
                self.assertEqual(loading.call_count, int(state in (field, last, firelink)))

    def test_recorded_departure_and_open_menus_use_fragment_only(self):
        from travel_route import BONFIRE_HIGHLIGHTS, DESTINATION_HIGHLIGHT
        field, menu, rest, dialog, hub = (object() for _ in range(5))
        leg = SimpleNamespace(start=field, steps=tuple(
            SimpleNamespace(menu=SimpleNamespace(highlight=h))
            for h in (BONFIRE_HIGHLIGHTS[0], DESTINATION_HIGHLIGHT)))
        for start, inputs in ((field, "re"), (menu, "qqre"), (rest, "qre"), (hub, "")):
            with self.subTest(inputs=inputs):
                live = start
                rec = Mock()
                v = rec.vision
                v.sees.side_effect = lambda f, tag: (
                    (tag == "return_dialog" and f is dialog)
                    or (tag in ("return_item", "bonfire_prompt") and f is field))
                v.firelink_bonfire.side_effect = lambda f: f is dialog
                rec.observe.side_effect = lambda pred, *_a, **_kw: live if pred(live) else None
                rec.game.frame.side_effect = lambda: live

                def tap(key):
                    nonlocal live
                    live = {(menu, "q"): rest, (rest, "q"): field,
                            (field, "r"): dialog, (dialog, "e"): hub}[live, key]

                rec.game.tap.side_effect = tap
                with (patch("farm_campaign.material_field_ready", side_effect=lambda f, *_: f in (field, hub)),
                      patch("farm_campaign.arrival_title_visible", return_value=False),
                      patch("farm_campaign.health_visible", return_value=False),
                      patch("farm_campaign.destination_menu_open", side_effect=lambda _, f, __: f is menu),
                      patch("farm_campaign.bonfire_option_matches", side_effect=lambda _, f, __: f is rest),
                      patch("farm_campaign.follow_leg") as follow,
                      patch("farm_campaign.wait_for_material_return", side_effect=lambda *a, **kw: live)):
                    self.assertIs(return_to_firelink(rec, lambda f: f is hub, [leg], Mock()), hub)
                follow.assert_not_called()
                self.assertEqual(rec.game.tap.call_args_list, [call(k) for k in inputs])

    def test_item_or_target_change_prevents_wrong_confirmation(self):
        field, dialog, wrong = object(), object(), object()
        for start in (field, dialog):
            with self.subTest(dialog=start is dialog):
                rec = Mock()
                rec.vision.sees.side_effect = lambda f, tag: (
                    tag == "return_dialog" and f is dialog or tag == "return_item" and f is field)
                rec.vision.firelink_bonfire.side_effect = lambda f: f is dialog
                rec.observe.side_effect = lambda pred, _: start if pred(start) else None
                rec.game.frame.return_value = wrong
                with (patch("farm_campaign.material_field_ready", side_effect=lambda f, *_: f is field),
                      patch("farm_campaign.arrival_title_visible", return_value=False),
                      patch("farm_campaign.health_visible", return_value=False),
                      self.assertRaises(RecoverableRouteStop)):
                    return_to_firelink(rec, lambda f: False, [], Mock())
                rec.game.tap.assert_not_called()

    def test_drop_yields_only_in_rotation_after_confirmed_settlement(self):
        for rotating, uncertain, units, should_yield in (
                (True, False, 0, False), (True, False, 1, True),
                (False, False, 1, False), (True, True, 1, True), (True, True, 0, False)):
            with self.subTest(rotating=rotating, uncertain=uncertain, units=units), TemporaryDirectory() as temp:
                root = Path(temp)
                progress = FarmProgress(root / "progress.json")
                progress.edit({key: {"bag": 0, "offered": 0} for key in ROUTE_MATERIALS})
                reader = Mock()
                reader.review.return_value = RoundEvidence(units, 2, 2, int(bool(units)), uncertain, ())
                reader.review.side_effect = (GameFocusLost(), reader.review.return_value)
                runner = ManagedRoute("dregs", Mock(), SimpleNamespace(progress=progress),
                                      Mock(), Mock(), Mock(), reader, rotate_on_drop=rotating)
                folder = root / "round_1"
                runner.begin(folder)
                self.assertIs(runner.finish(folder, None, True), should_yield)
                self.assertEqual(runner.remaining, 10 - units)
                self.assertIsNone(progress.snapshot()[1])
                self.assertEqual(len(progress.data["receipts"]), 1)
                runner.game.recover_focus.assert_called_once()

    def test_campaign_rotates_through_hub_and_skips_completed_routes(self):
        routes = tuple(FarmRoute(key, None, {"outbound": key + "_out", "inbound": key + "_in"}, None,
                                 auto_loadout=key != "sunlight")
                       for key in ("sunlight", "dregs"))
        progress = Mock()
        progress.snapshot.return_value = ([], None)
        job = FarmJob(routes, None, progress, rotate_on_drop=True)
        outcomes = iter((29, 0, 0))
        history = []
        directories = []
        prepared = (Mock(first_ns=0, duration_ns=1), object(), {}, None)

        def legs(_key, _battle, travel, *_args, **_kwargs):
            return {direction: SimpleNamespace(name=name, start=None, finish=None)
                    for direction, name in travel.items()}

        def follow(leg, *_args, **_kwargs):
            history.append(leg.name)
            return object()

        def farm(_game, key, _battle, directory, *_args, managed, **_kwargs):
            self.assertEqual(_kwargs["auto_loadout"], key != "sunlight")
            self.assertEqual(_kwargs["coin_status"].depleted, bool(directories))
            _kwargs["coin_status"].depleted = True
            history.append(key)
            directories.append((directory.relative_to(root).as_posix(), managed.rotate_on_drop))
            managed.remaining = next(outcomes)

        with TemporaryDirectory() as temp:
            root = Path(temp)
            with patch("farm_campaign.open_battle_recording"), patch("farm_campaign.load_calibrated_vision"), \
                 patch("farm_campaign.Recovery"), patch("farm_campaign.load_leg"), \
                 patch("farm_campaign.same_firelink_arrival", return_value=True), patch("farm_campaign.FarmSamples"), \
                 patch("farm_campaign.validate_material_travel", side_effect=legs), \
                 patch("farm_campaign.prepare_material_farm", return_value=prepared), patch("farm_campaign.material_landing"), \
                 patch("farm_campaign.follow_leg", side_effect=follow), \
                 patch("farm_campaign.return_to_firelink", side_effect=lambda *a, **kw: history.append("hub")), \
                 patch("farm_campaign.run_material_farm", side_effect=farm):
                run_campaign(Mock(), job, root, cv2, Mock())
        self.assertEqual(history, ["sunlight_in", "sunlight", "hub", "dregs_in", "dregs", "hub",
                                   "sunlight_in", "sunlight", "hub"])
        self.assertEqual(directories, [("sunlight/visit_000001", True), ("dregs/visit_000001", True),
                                       ("sunlight/visit_000002", False)])

    def test_demo_retries_interrupted_route_once_and_shares_depleted_coin_state(self):
        routes = tuple(FarmRoute(key, None, {"outbound": key + "_out", "inbound": key + "_in"}, None,
                                 auto_loadout=key != "dregs")
                       for key in ("sunlight", "dregs"))
        coin_path = Path("coin_reference.png")
        job = FarmJob(routes, None, Mock(), coin_path, demo=True)
        coin = object()
        game, history = Mock(), []
        prepared = (Mock(), object(), {}, None)

        def legs(_key, _battle, travel, *_args, **_kwargs):
            return {direction: SimpleNamespace(name=name, start=None, finish=None)
                    for direction, name in travel.items()}

        def follow(leg, *_args, **_kwargs):
            history.append(leg.name)
            return object()

        def farm(_game, key, _battle, directory, *_args, managed, **kwargs):
            history.append(key)
            self.assertEqual(kwargs["auto_loadout"], key != "dregs")
            self.assertIsNone(managed)
            self.assertIs(kwargs["coin"], coin)
            self.assertEqual(kwargs["coin_status"].depleted, len(history) > 2)
            kwargs["coin_status"].depleted = True
            self.assertEqual(directory.name, key)
            if key == "sunlight":
                raise RecoverableRouteStop("回火中断")
            return True

        with TemporaryDirectory() as temp, \
             patch("farm_campaign.load_calibrated_vision"), \
             patch("farm_campaign.material_landing"), patch("farm_campaign.Recovery") as recovery, patch("farm_campaign.load_leg"), \
             patch("farm_campaign.same_firelink_arrival", return_value=True), patch("farm_campaign.FarmSamples") as samples, \
             patch("farm_campaign.validate_material_travel", side_effect=legs), \
             patch("farm_campaign.prepare_material_farm", return_value=prepared), \
             patch("farm_campaign.follow_leg", side_effect=follow), \
             patch("farm_campaign.return_to_firelink", side_effect=lambda *_args, **_kwargs: history.append("hub")), \
             patch("farm_campaign.run_material_farm", side_effect=farm):
            recovery.return_value.load_coin.return_value = coin
            result = run_campaign(game, job, Path(temp), cv2, Mock())
        issue, = result
        self.assertEqual((issue.material, issue.area, str(issue)), ("sunlight", "trial", "回火中断"))
        self.assertEqual(history, ["sunlight_in", "sunlight", "hub"] * 2 + ["dregs_in", "dregs", "hub"])
        self.assertEqual(game.release.call_count, 2)
        job.progress.snapshot.assert_not_called()
        recovery.return_value.load_coin.assert_called_once_with(coin_path)
        samples.assert_not_called()

    def test_zero_kill_guard_uses_observed_kills_and_settles_before_stopping(self):
        for died in (False, True):
            with self.subTest(died=died), TemporaryDirectory() as temp:
                root = Path(temp)
                progress = FarmProgress(root / "progress.json")
                progress.edit({key: {"bag": 0, "offered": 0} for key in ROUTE_MATERIALS})
                reader = Mock()
                runner = ManagedRoute("tongue", Mock(), SimpleNamespace(progress=progress),
                                      Mock(), Mock(), Mock(), reader)
                # Three deaths with kills can continue. A kill also clears a streak of two.
                observed_kills = (1, 1, 1, 0, 0, 1, 0, 0, 0)
                for number, observed in enumerate(observed_kills, 1):
                    folder = root / f"round_{number}"
                    runner.begin(folder)
                    reader.review.return_value = RoundEvidence(units=0, observed_kills=observed, kills=0,
                                                               drops=0, uncertain=False, screenshots=())
                    if number == len(observed_kills):
                        outcome = "死亡且" if died else "回火都"
                        with self.assertRaisesRegex(RouteStop, f"连续 3 轮{outcome}未识别到击杀.*round_{number}"):
                            runner.finish(folder, None, not died, died=died)
                    else:
                        self.assertFalse(runner.finish(folder, None, not died, died=died))
                saved = FarmProgress(progress.path)
                self.assertIsNone(saved.snapshot()[1])
                self.assertEqual(len(saved.data["receipts"]), len(observed_kills))

    def test_sixth_round_returns_to_hub_and_reenters(self):
        legs = Mock()
        runner = ManagedRoute("sunlight", None, None, Mock(), legs.enter, legs.leave, None)
        self.assertIsNone(runner.between_rounds(5))
        self.assertIs(runner.between_rounds(6), legs.enter.return_value)
        self.assertEqual([call[0] for call in legs.mock_calls], ["leave", "enter"])

    def test_campaign_waits_for_a_delayed_title_before_starting_combat(self):
        initial, title, settled, menu = object(), object(), object(), object()
        leg = SimpleNamespace(start=None, finish=None)
        for outcome in ("settled", "repeated", "F10 during wait", "F10 during arrival"):
            with self.subTest(outcome=outcome), TemporaryDirectory() as directory:
                game = Mock()
                progress = Mock()
                progress.snapshot.return_value = ([], None)
                job = FarmJob((FarmRoute("dregs", None, {}, None),), None, progress)
                recovery = Mock()
                vision = Mock()
                vision.field_hud.return_value = True
                vision.bonfire_menu.return_value = False
                if outcome == "F10 during arrival":
                    game.wait.side_effect = RouteCancelled("F10")
                if outcome == "F10 during wait":
                    game.stopped.wait.side_effect = (False, False, RouteCancelled("F10"))

                def observe(predicate, timeout):
                    if timeout == 3.0:
                        return object()
                    game.wait.assert_called_with(MATERIAL_ARRIVAL_GRACE)
                    self.assertFalse(predicate(title))
                    self.assertFalse(predicate(menu))
                    self.assertTrue(predicate(settled))
                    if outcome == "settled" or (outcome == "repeated" and game.wait.call_count == 4):
                        return settled
                    return None

                recovery.observe.side_effect = observe
                prepared = (Mock(first_ns=0, duration_ns=1), object(), {}, None)
                with patch("farm_campaign.open_battle_recording"), patch("farm_campaign.FarmSamples"), \
                     patch("farm_campaign.load_calibrated_vision", return_value=vision), \
                     patch("farm_campaign.Recovery", return_value=recovery), \
                     patch("farm_campaign.load_leg", return_value=leg), \
                     patch("farm_campaign.same_firelink_arrival", return_value=True), \
                     patch("farm_campaign.validate_material_travel", return_value={"outbound": leg, "inbound": leg}), \
                     patch("farm_campaign.prepare_material_farm", return_value=prepared), \
                     patch("farm_campaign.material_field_ready", side_effect=lambda frame, *_: frame is not menu), \
                     patch("farm_campaign.material_landing", return_value=lambda f: f is settled), \
                     patch("farm_campaign.arrival_title_visible", side_effect=lambda frame: frame is title), \
                     patch("farm_campaign.return_to_firelink") as home, \
                     patch("farm_campaign.follow_leg", return_value=initial) as follow, \
                     patch("farm_campaign.run_material_farm") as farm:
                    args = game, job, Path(directory), cv2, Mock()
                    if outcome in ("settled", "repeated"):
                        if outcome == "repeated":
                            home.side_effect = (RecoverableRouteStop("返程菜单未开启"),
                                                RecoverableRouteStop("正在加载"), initial, initial, initial, initial, initial)
                        run_campaign(*args)
                        self.assertIs(farm.call_args.kwargs["initial_frame"], settled)
                        self.assertEqual([args.kwargs["require_loading"] for args in follow.call_args_list],
                                         [True] * (1 if outcome == "settled" else 4))
                    else:
                        with self.assertRaisesRegex(RouteCancelled, "F10"):
                            run_campaign(*args)
                        farm.assert_not_called()
                    self.assertEqual(home.call_count, {"settled": 1, "repeated": 7, "F10 during wait": 2}.get(outcome, 0))

    def test_recovery_polls_original_window_after_activation_budget_without_more_requests(self):
        game = Mock()
        game.guard.side_effect = (GameFocusLost(), GameWindowUnavailable("尺寸变化"), GameFocusLost(), None)
        game.recover_focus.side_effect = GameWindowUnavailable("切回超时")
        log = Mock()
        wait_for_farm_window(game, log)
        game.recover_focus.assert_called_once()
        self.assertEqual(game.stopped.wait.call_count, 3)
        self.assertLessEqual(max(c.args[0] for c in game.stopped.wait.call_args_list), .5)
        self.assertIn("回到前台", log.call_args.args[0])
        game.tap.assert_not_called()

    def test_lost_foreground_during_firelink_return_has_one_recovery_budget(self):
        for reason in ("lost", "exhausted", "stop", "ordinary"):
            with self.subTest(reason=reason):
                game = Mock()
                hub = object()
                first = GameFocusLost()
                if reason == "exhausted":
                    first = GameFocusTimeout("前台超时")
                elif reason == "ordinary":
                    first = RecoverableRouteStop("菜单变化")
                game.guard.side_effect = [None, None] if reason == "ordinary" else [None, GameFocusLost(), None]
                if reason == "stop":
                    game.recover_focus.side_effect = RouteCancelled("F10")
                with patch("farm_campaign.return_to_firelink", side_effect=[first, hub]) as home:
                    def run():
                        return return_with_retries(Mock(game=game), Mock(), [], Mock())

                    if reason == "stop":
                        with self.assertRaises(RouteCancelled):
                            run()
                        self.assertEqual(home.call_count, 1)
                    else:
                        self.assertIs(run(), hub)
                        self.assertEqual(home.call_count, 2)
                    game.release.assert_called_once_with()
                    game.tap.assert_not_called()
                    if reason in ("lost", "stop"):
                        game.recover_focus.assert_called_once()
                        game.stopped.wait.assert_not_called()
                    else:
                        game.recover_focus.assert_not_called()
                        game.stopped.wait.assert_called_once_with(.5 if reason == "exhausted" else 8)

    def test_interrupted_receipt_is_auditable_and_allows_the_next_round(self):
        for units in (0, 1):
            with self.subTest(units=units), TemporaryDirectory() as directory:
                root = Path(directory)
                progress = FarmProgress(root / "farm_progress.json")
                progress.edit({key: {"bag": 0, "offered": 0} for key in ROUTE_MATERIALS})
                receipt = "campaign/dregs/round_000001"
                progress.begin("dregs", receipt)
                _, pending = progress.snapshot()
                game, vision, reader = Mock(), Mock(), Mock()
                reader.review.return_value = RoundEvidence(units, 2, units, units, not units, ())
                job = FarmJob((), None, progress)
                log = Mock()
                for _ in range(2):
                    self.assertEqual(settle_interrupted_round(game, job, pending, {"dregs": reader}, vision, log), 10 - units)
                saved = FarmProgress(progress.path)
                self.assertIsNone(saved.snapshot()[1])
                self.assertEqual(saved.data["materials"]["dregs"]["bag"], units)
                self.assertIn("recovery_note", saved.data["receipts"][receipt])
                reader.review.assert_called_with(root / receipt, vision, False, game.check_stop, allow_partial=True)
                saved.begin("dregs", "campaign/dregs/round_000002")

    def test_second_unusable_route_prevents_any_travel(self):
        game = Mock()
        game.stopped.is_set.return_value = False
        job = FarmJob((FarmRoute("sunlight", None, {}, None), FarmRoute("shackle", None, {}, None)),
                      None, None)
        leg = SimpleNamespace(start=None, finish=None)
        with patch("farm_campaign.open_battle_recording"), patch("farm_campaign.load_calibrated_vision"), \
             patch("farm_campaign.load_leg", return_value=leg), patch("farm_campaign.same_firelink_arrival", return_value=True), \
             patch("farm_campaign.validate_material_travel",
                   side_effect=[{"outbound": leg, "inbound": leg}, RouteStop("起点不符")]), \
              patch("farm_campaign.prepare_material_farm", return_value=(Mock(first_ns=0, duration_ns=1), object(), {}, None)), \
             patch("farm_campaign.FarmSamples"), patch("farm_campaign.follow_leg") as move:
            with self.assertRaisesRegex(RouteStop, "枷锁脊椎骨"):
                run_campaign(game, job, None, None, Mock())
        move.assert_not_called()
