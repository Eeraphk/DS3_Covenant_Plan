"""Check round results without using the game window."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import numpy as np

from concord_route import RouteCancelled, RouteStop, run_journaled
from recovery_loop import (
    COIN_ZERO_MASK, CoinStatus, Recovery, SlotNotConfirmed, death_banner, run_recovery_loop, run_travel_check,
    select_return_destination,
)
from replay_route import CONCORD_COLORS, ReturnMenuMissing, RoundInterrupted, concord_icon_errors, play_timeline, review_loot
from travel_route import (
    DESTINATION_HIGHLIGHT, TravelLeg, TravelStep, follow_leg, menu_matches, menu_reference, play_movement, same_firelink_arrival,
    same_scene, travel_actions, travel_segments, wait_for_travel_load,
)


class DeathDetectionTests(unittest.TestCase):
    def test_red_combat_effect_cannot_trigger_death_while_health_is_visible(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        frame[510:560, 630:1290, 2] = 130
        self.assertTrue(death_banner(frame, np))
        frame[76:80, 196:202, 2] = 110
        self.assertFalse(death_banner(frame, np))
        frame[76:80, 196:202, 2] = 0
        frame[510:560, 630:1290, 2] = 0
        self.assertFalse(death_banner(frame, np))


class ReturnSelectionTests(unittest.TestCase):
    def test_direction_retries_only_from_a_known_wrong_highlight(self):
        first, last, unknown = "first", "last", "unknown"
        for outcome, taps in (("retry", 2), ("stuck", 3), ("unknown", 1), ("F10", 1)):
            with self.subTest(outcome=outcome):
                game, vision = Mock(), Mock()
                vision.firelink_bonfire.side_effect = lambda frame: frame == first
                vision.last_bonfire.side_effect = lambda frame: frame == last
                live = first

                def tap(_key):
                    nonlocal live
                    if outcome == "retry" and game.tap.call_count == 2:
                        live = last
                    elif outcome == "unknown":
                        live = unknown

                def observe(predicate, _seconds):
                    if outcome == "F10":
                        raise RouteCancelled("F10")
                    return live if predicate(live) else None

                game.tap.side_effect = tap
                game.frame.side_effect = lambda: live
                if outcome == "retry":
                    self.assertEqual(select_return_destination(game, vision, first, observe, Mock()), last)
                else:
                    with self.assertRaisesRegex(RouteStop, "F10" if outcome == "F10" else "未确认选中"):
                        select_return_destination(game, vision, first, observe, Mock())
                self.assertEqual(game.tap.call_args_list, [call("down")] * taps)


class RecoveryResultsTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name)
        self.plan = SimpleNamespace(folder=self.folder / "route_approved")
        self.game = Mock()
        self.log = Mock()
        self.recovery = self.enterContext(patch("recovery_loop.Recovery")).return_value
        self.recovery.load_coin.return_value = None
        self.enterContext(patch("recovery_loop.load_replay_reference",
                                return_value=(object(), Mock(), (1, 2, 3))))
        self.play = self.enterContext(patch("recovery_loop.play_replay"))
        self.review = self.enterContext(patch("recovery_loop.review_loot", return_value=False))
        reference = ("out", "back")
        self.enterContext(patch("recovery_loop.load_roundtrip", return_value=reference))
        self.travel = self.enterContext(patch("recovery_loop.travel_roundtrip"))

    def run_batch(self):
        run_recovery_loop(self.game, self.plan, self.folder, None, self.log, rounds=10,
                          reference_name="通过录像")

    def read_results(self):
        return json.loads((self.folder / "round_results.json").read_text(encoding="utf-8"))

    def test_records_all_ten_attempts_including_a_recovered_death(self):
        death = RoundInterrupted("已识别死亡", died=True)
        self.play.side_effect = [None, death] + [None] * 8
        self.review.side_effect = [False, False, True] + [False] * 7
        self.run_batch()
        report = self.read_results()
        self.assertEqual((report["reference"], report["reference_name"], report["planned_rounds"]),
                         ("route_approved", "通过录像", 10))
        rounds = report["rounds"]
        self.assertEqual([row["round"] for row in rounds], list(range(1, 11)))
        self.assertEqual([row["outcome"] for row in rounds], ["completed", "recovered"] + ["completed"] * 8)
        self.assertTrue(rounds[1]["died"])
        self.assertEqual(rounds[1]["interruption"], str(death))
        self.assertTrue(rounds[2]["possible_proof"])
        self.assertTrue((self.folder / "round_10").is_dir())
        self.recovery.interrupted.assert_called_once_with(death)
        self.assertEqual(self.recovery.restore_loadout.call_count, 10)

    def test_travel_check_only_confirms_start_and_arrival(self):
        folders = (self.folder / "out", self.folder / "back")
        run_travel_check(self.game, self.plan, folders, None, self.log)
        self.travel.assert_called_once()
        self.recovery.restore_loadout.assert_not_called()

    def test_preserves_completed_attempts_and_records_stop_without_starting_another(self):
        def lose_focus_on_second_attempt(*_args, **_kwargs):
            row = self.read_results()["rounds"][-1]
            if row["round"] == 2:
                self.assertEqual(row["outcome"], "running")
                raise RouteStop("魂3失去焦点")

        self.play.side_effect = lose_focus_on_second_attempt
        with self.assertRaisesRegex(RouteStop, "魂3失去焦点"):
            self.run_batch()
        rounds = self.read_results()["rounds"]
        self.assertEqual([row["outcome"] for row in rounds], ["completed", "stopped"])
        self.assertEqual(rounds[1]["reason"], "魂3失去焦点")
        self.assertIsNone(rounds[1]["possible_proof"])
        self.assertEqual(self.play.call_count, 2)
        self.assertFalse((self.folder / "round_03").exists())

    def test_skips_overdue_input_and_continues_after_recovery(self):
        reports = [SimpleNamespace(ns=ns) for ns in (20_096_050_200, 20_098_408_400, 20_101_000_000)]
        now = 20_096_127_200
        sent = Mock()
        timing = []

        def send(report):
            nonlocal now
            sent(report)
            now = 20_116_573_200

        def playback(*_args, **_kwargs):
            if self.play.call_count == 1:
                play_timeline(reports, 0, self.game.guard, send, timing, clock=lambda: now)
            else:
                self.recovery.interrupted.assert_called_once()

        self.play.side_effect = playback
        run_recovery_loop(self.game, self.plan, self.folder, None, self.log, rounds=2)

        sent.assert_called_once_with(reports[0])
        self.assertEqual(len(timing), 1)
        first, second = self.read_results()["rounds"]
        self.assertEqual((first["outcome"], second["outcome"]), ("recovered", "completed"))
        self.assertIn("已晚 18.16 ms", first["interruption"])

    def journal_farm(self, notify):
        info = SimpleNamespace(width=1920, height=1080, dpi=96)
        with patch("concord_route.DATA", self.folder), patch("concord_route.Game", return_value=self.game), \
             patch("concord_route.open_game_screen") as open_screen, self.assertRaises(RouteCancelled):
            open_screen.return_value.__enter__.return_value = (Mock(), "test capture")
            run_journaled(Mock(), info, Mock(), Mock(), "farm", None, 70, notify, replay=self.plan,
                          travel_folders=(self.folder / "out", self.folder / "back"))
        return next(self.folder.glob("concord_farm_*"))

    def test_formal_run_continues_past_ten_and_keeps_only_drop_evidence(self):
        self.game.guard.side_effect = [None] * 13 + [RouteCancelled("已请求停止")]
        actions = []

        def recorded_round(_game, _plan, folder, *_args, **_kwargs):
            actions.append("play")
            for name in ("replay.avi", "frames.jsonl", "timing.jsonl"):
                (folder / name).write_bytes(b"temporary")
            if self.play.call_count == 2:
                raise RoundInterrupted("已识别死亡", died=True)

        self.play.side_effect = recorded_round
        self.recovery.restore_loadout.side_effect = lambda *_args: actions.append("loadout")
        self.recovery.use_coin.side_effect = lambda *_args: actions.append("coin")
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        travel_after = []
        home = self.enterContext(patch("farm_campaign.return_with_retries"))
        home.side_effect = lambda *_args: travel_after.append(self.play.call_count)
        follow = self.enterContext(patch("travel_route.follow_leg"))
        self.recovery.load_coin.return_value = frame
        self.review.side_effect = lambda *args, on_proof, **kwargs: (
            on_proof(26.8, 2, frame, True) if self.play.call_count == 12 else False
        )
        notify = Mock()
        folder = self.journal_farm(notify)
        screenshot = folder / "proof_round_000012_pickup_2.png"
        self.assertTrue(screenshot.read_bytes().startswith(b"\x89PNG"))
        notify.assert_any_call("proof", (screenshot, True))
        self.assertTrue(all(call.kwargs["stacked_pickups"] for call in self.review.call_args_list))
        self.assertFalse((folder / "working_round").exists())
        self.assertEqual(self.play.call_count, 12)
        self.assertEqual(travel_after, [6, 12])
        self.travel.assert_not_called()
        self.assertEqual([c.args[0] for c in follow.call_args_list], ["back", "back"])
        self.assertEqual(self.recovery.use_coin.call_count, 12)
        self.assertEqual(actions, ["loadout", "coin", "play"] * 12)
        self.recovery.interrupted.assert_called_once()
        journal = (folder / "run.jsonl").read_text(encoding="utf-8")
        self.assertIn(screenshot.name, journal)
        self.assertIn("第 12 轮 · 正常回火", journal)

    def test_cancelling_after_a_pickup_still_saves_the_screenshot(self):
        def interrupted_recording(_game, _plan, folder, *_args, **_kwargs):
            (folder / "frames.jsonl").touch()
            (folder / "replay.avi").touch()
            raise RouteCancelled("已请求停止")

        self.play.side_effect = interrupted_recording
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        self.review.side_effect = lambda *args, on_proof, **kwargs: on_proof(16.8, 1, frame, True)
        notify = Mock()
        folder = self.journal_farm(notify)
        screenshot = folder / "proof_round_000001_pickup_1.png"
        notify.assert_any_call("proof", (screenshot, True))
        self.assertTrue(screenshot.is_file())
        self.assertTrue((folder / "working_round" / "replay.avi").is_file())
        self.assertEqual(self.play.call_count, 1)

    def test_single_replay_and_three_round_trial_publish_saved_proof(self):
        info = SimpleNamespace(width=1920, height=1080, dpi=96)
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)

        def review(directory, *_args, on_proof, **_kwargs):
            if directory.name.startswith("concord_run_") or directory.name == "round_01":
                on_proof(27.68, 1, frame, True)
                return True
            return False

        self.review.side_effect = review
        for mode, rounds in (("replay", 1), ("loop", 3)):
            with self.subTest(mode=mode):
                notify = Mock()
                with patch("concord_route.DATA", self.folder), patch("concord_route.Game", return_value=self.game), \
                     patch("concord_route.open_game_screen") as open_screen:
                    open_screen.return_value.__enter__.return_value = (Mock(), "test capture")
                    run_journaled(Mock(), info, Mock(), Mock(), mode, rounds, 70, notify, replay=self.plan)
                (directory,) = [args[1] for args, _ in notify.call_args_list if args[0] == "path"]
                ((saved_proof, confirmed),) = [args[1] for args, _ in notify.call_args_list if args[0] == "proof"]
                self.assertTrue(confirmed)
                self.assertEqual(saved_proof, directory / "proof_round_000001_pickup_1.png")
                self.assertTrue(saved_proof.is_file())


class PickupReviewTests(unittest.TestCase):
    def test_matches_separate_rows_without_counting_the_same_row_twice(self):
        single = np.zeros((1080, 1920, 3), np.uint8)
        stacked = single.copy()
        for frame, anchors in ((single, (825,)), (stacked, (825, 705))):
            for anchor in anchors:
                for dx, dy, rgb in CONCORD_COLORS:
                    frame[anchor + dy, 680 + dx] = (rgb & 255, rgb >> 8 & 255, rgb >> 16)
        self.assertEqual(concord_icon_errors(stacked, np, 2), [0, 0])
        video = Mock()
        video.read.side_effect = [(True, single)] * 3 + [(True, stacked)] * 4
        vision = Mock(np=np, sees=Mock(return_value=False))
        vision.cv.VideoCapture.return_value = video
        on_proof = Mock()
        rows = [{"t_ns": index * 100_000_000} for index in range(7)]
        with TemporaryDirectory() as directory:
            with patch("replay_route.CONCORD_PICKUP_NAME", Path(directory) / "absent.png"), \
                 patch("replay_route.read_jsonl", return_value=rows), \
                 patch("replay_route.loot_rows", side_effect=[1] * 3 + [2] * 4):
                self.assertTrue(review_loot(Path("unused"), vision, Mock(), on_proof=on_proof))
        vision.cv.imdecode.assert_not_called()
        self.assertEqual([(call.args[0], call.args[1], call.args[3]) for call in on_proof.call_args_list],
                         [(0.1, 1, False), (0.4, 2, False)])

    def test_a_moving_proof_row_counts_once_and_a_new_popup_counts_again(self):
        base, shifted, empty = (np.zeros((1080, 1920, 3), np.uint8) for _ in range(3))
        frames = [base, base, shifted, shifted, empty, empty, base, base]
        vision = Mock(np=np, sees=Mock(return_value=False))
        vision.cv.VideoCapture.return_value.read.side_effect = [(True, frame) for frame in frames]
        rows = [{"t_ns": index * 100_000_000} for index in range(len(frames))]
        on_proof = Mock()
        with patch("replay_route.read_jsonl", return_value=rows), \
             patch("replay_route.pickup_rows", side_effect=[1, 1, 2, 2, 0, 0, 1, 1]), \
             patch("replay_route.concord_name_matches",
                   side_effect=lambda frame, _cv, _template, slot: slot == int(frame is shifted)):
            self.assertTrue(review_loot(Path("unused"), vision, Mock(), on_proof=on_proof))
        self.assertEqual([(call.args[0], call.args[1], call.args[3]) for call in on_proof.call_args_list],
                         [(0.1, 1, True), (0.7, 2, True)])

    def test_stacked_route_counts_reappearing_rows_once_and_counts_two_distinct_rows(self):
        first, blank, shifted, double = (np.zeros((1080, 1920, 3), np.uint8) for _ in range(4))
        for second, expected in ((shifted, 1), (double, 2)):
            with self.subTest(expected=expected):
                frames = [first, first, blank, blank, second, second]
                vision = Mock(np=np, sees=Mock(return_value=False))
                vision.cv.VideoCapture.return_value.read.side_effect = [(True, frame) for frame in frames]
                rows = [{"t_ns": index * 100_000_000} for index in range(len(frames))]
                on_proof = Mock()
                with patch("replay_route.read_jsonl", return_value=rows), \
                     patch("replay_route.pickup_rows", side_effect=[1, 1, 0, 0, 2, 2]), \
                     patch("replay_route.concord_name_matches",
                           side_effect=lambda frame, _cv, _template, slot:
                           frame is double or slot == int(frame is shifted)):
                    self.assertTrue(review_loot(Path("unused"), vision, Mock(), on_proof=on_proof,
                                                stacked_pickups=True))
                self.assertEqual([(call.args[1], call.args[3]) for call in on_proof.call_args_list],
                                 [(index, True) for index in range(1, expected + 1)])


class TravelAndCoinTests(unittest.TestCase):
    def test_recovery_closes_the_pickup_before_using_the_return_item(self):
        loot, field, dialog, choice, start = (object() for _ in range(5))
        frames = (loot, field, dialog, choice, start)
        game = Mock()
        game.frame.side_effect = lambda: frames[game.tap.call_count]
        vision = Mock()
        vision.sees.side_effect = lambda frame, cue: (
            (cue == "return_dialog" and frame in (dialog, choice))
            or (cue == "return_item" and frame is field)
        )
        vision.last_bonfire.side_effect = lambda frame: frame is choice
        recovery = Recovery(game, start, vision, Mock())
        with patch.object(recovery, "start_screen", side_effect=lambda frame: frame is start), \
             patch.object(recovery, "safe_field", side_effect=lambda frame: frame in (loot, field)), \
             patch.object(recovery, "dead", return_value=False), \
             patch("recovery_loop.pickup_popup", side_effect=lambda frame, _vision: frame is loot):
            self.assertIs(recovery.interrupted(ReturnMenuMissing("缺少菜单")), start)
        self.assertEqual(game.tap.call_args_list, [call("e"), call("r"), call("down"), call("e")])

    def test_loadout_switches_left_hand_once_and_checks_the_result(self):
        import cv2

        anchor = np.zeros((1080, 1920, 3), dtype=np.uint8)
        cv2.rectangle(anchor, (102, 749), (187, 893), (34, 111, 170), 4)
        cv2.line(anchor, (122, 840), (169, 772), (240, 240, 240), 5)
        for x, y in ((395, 810), (263, 717), (263, 891)):
            cv2.circle(anchor, (x, y), 14, (230, 230, 230), -1)
        wrong = anchor.copy()
        wrong[754:869, 109:183] = 0
        cv2.line(wrong, (162, 840), (146, 772), (240, 240, 240), 5)
        game = Mock()
        game.frame.side_effect = lambda: anchor if game.tap.called else wrong
        vision = Mock(cv=cv2, np=np)
        recovery = Recovery(game, anchor, vision, Mock())
        with patch.object(recovery, "start_screen", return_value=True):
            self.assertIs(recovery.restore_loadout(wrong), anchor)
            game.tap.assert_called_once_with("arrow_left")
            game.tap.reset_mock()
            game.frame.return_value = anchor
            game.frame.side_effect = None
            self.assertIs(recovery.restore_loadout(anchor), anchor)
            game.tap.assert_not_called()

    def test_travel_extracts_only_single_safe_navigation_keys(self):
        scans = [(0x11, False), (0x12, False), (0x50, True), (0x12, False), (0x12, False)]
        rows = []
        for stamp, (scan, extended) in enumerate(scans, 1):
            for key_up in (False, True):
                rows.append({"kind": "key_up" if key_up else "key_down",
                             "t_ns": stamp * 1_000_000_000 + (100_000_000 if key_up else 0),
                             "scan": scan, "flags": int(key_up) + 2 * int(extended)})
        self.assertEqual([step[0] for step in travel_actions(rows)], ["w", "e", "down", "e", "e"])
        rows[-3]["scan"] = rows[-4]["scan"] = 0x11
        with self.assertRaisesRegex(ValueError, "打开篝火菜单后"):
            travel_actions(rows)

    def test_travel_stops_before_sending_input_when_menu_does_not_match(self):
        reference = object()
        bonfire_cue = SimpleNamespace(highlight=(205, 252, 650, 301))
        leg = TravelLeg("去程", reference, reference, (TravelStep("e", .1, reference, bonfire_cue),))
        recovery = Mock()
        recovery.observe.return_value = None
        with self.assertRaisesRegex(RouteStop, "已在输入前停止"):
            follow_leg(leg, Mock(), recovery, Mock())
        recovery.game.tap.assert_not_called()

    def test_travel_finds_target_from_another_tab_before_confirming(self):
        import cv2

        def screen(region, row, preview):
            image = np.zeros((1080, 1920, 3), np.uint8)
            image[65:100, 370:405] = 170
            image[150:178, region:region+40] = 160
            image[row:row+12, 500:760] = (14, 80, 183)
            image[440:590, preview:preview+150] = 145
            return image

        first = screen(555, 430, 1010)
        other_row = screen(460, 430, 1010)
        target = screen(460, 480, 1120)
        finish = np.zeros_like(target)
        vision = SimpleNamespace(cv=cv2, np=np, return_loading=lambda frame: frame is finish)
        leg = TravelLeg("返程", first, finish, (
            TravelStep("e", .1, target, menu_reference(target, bonfire=False, vision=vision)),
        ))
        for reaches_target in (True, False):
            with self.subTest(reaches_target=reaches_target):
                recovery = Mock(vision=vision)
                live = first

                def tap(key):
                    nonlocal live
                    if key == "arrow_right":
                        live = other_row
                    elif key == "down" and reaches_target:
                        live = target
                    elif key == "e":
                        self.assertIs(live, target)
                        live = finish

                recovery.game.tap.side_effect = tap
                recovery.game.frame.side_effect = lambda: live
                recovery.observe.side_effect = lambda check, _, **kwargs: live if check(live) else None
                if reaches_target:
                    self.assertIs(follow_leg(leg, lambda frame: frame is finish, recovery, Mock()), finish)
                    self.assertEqual(recovery.game.tap.call_args_list,
                                     [call("arrow_right"), call("up"), call("up"), call("down"), call("e")])
                else:
                    with self.assertRaisesRegex(RouteStop, "未找到目标篝火"):
                        follow_leg(leg, Mock(), recovery, Mock())
                    self.assertNotIn(call("e"), recovery.game.tap.call_args_list)
                self.assertEqual(recovery.game.key.call_args_list, [call("shift", True), call("shift", False)])

    def test_diagonal_approach_releases_keys_before_e_or_on_stop(self):
        events = (
            (1000, 0x1E, False), (1050, 0x11, False), (1250, 0x12, False),
            (1260, 0x1E, True), (1300, 0x11, True), (1380, 0x12, True),
            (2000, 0x12, False), (2100, 0x12, True), (3000, 0x12, False), (3100, 0x12, True),
        )
        rows = [{"kind": "key_up" if up else "key_down", "t_ns": ms * 1_000_000, "scan": scan,
                 "flags": int(up)} for ms, scan, up in events]
        segments = list(travel_segments(travel_actions(rows)))
        self.assertEqual([segment[0] for segment in segments], ["a", "e", "e", "e"])
        edges = segments[0][-1]
        self.assertEqual([(down, key) for _, down, key in edges],
                         [(True, "a"), (True, "w"), (False, "a"), (False, "w")])
        self.assertAlmostEqual(edges[1][0], .05)
        self.assertEqual(edges[2][0], .25)
        self.assertEqual(edges[3][0], .25)

        game = Mock()
        play_movement(game, edges)
        self.assertEqual(game.key.call_args_list, [call("a", True), call("w", True), call("a", False), call("w", False)])

        game = Mock()
        game.wait.side_effect = [None, RouteStop("stopped")]
        with self.assertRaisesRegex(RouteStop, "stopped"):
            play_movement(game, edges)
        self.assertEqual(game.key.call_args_list, [call("a", True), call("w", True), call("w", False), call("a", False)])

    def test_travel_opens_bonfire_from_the_rest_prompt_after_approaching(self):
        start, prompt, no_prompt = object(), object(), object()
        leg = TravelLeg("去程", start, object(), (
            TravelStep("w", .52, start, approach=True),
            TravelStep("e", .12, object()),
        ))
        for standing_frame in (prompt, no_prompt):
            with self.subTest(rest_prompt=standing_frame is prompt):
                recovery = Mock()
                recovery.vision.field_hud.return_value = True
                recovery.vision.bonfire_menu.return_value = False
                recovery.vision.sees.side_effect = lambda frame, name: frame is prompt and name == "bonfire_prompt"
                frames = iter((start, prompt, standing_frame, leg.finish))

                def observe(check, _timeout, **_kwargs):
                    frame = next(frames)
                    return frame if check(frame) else None

                recovery.observe.side_effect = observe
                arrival = lambda frame: frame is leg.finish
                with patch("travel_route.same_scene", side_effect=lambda anchor, frame, vision, **_: anchor is frame):
                    if standing_frame is prompt:
                        self.assertIs(follow_leg(leg, arrival, recovery, Mock()), leg.finish)
                        recovery.game.tap.assert_called_once_with("e")
                    else:
                        with self.assertRaisesRegex(RouteStop, "未按 E"):
                            follow_leg(leg, arrival, recovery, Mock())
                        recovery.game.tap.assert_not_called()

    def test_confirmed_departure_requires_the_rest_prompt_without_checking_scene_again(self):
        reference, live, arrival = object(), object(), object()
        leg = TravelLeg("回祭祀场", reference, arrival, (TravelStep("e", .1, reference),))
        for prompt_ok, field_ok, menu_open in (
            (True, True, False), (False, True, False), (True, False, False), (True, True, True),
        ):
            with self.subTest(prompt=prompt_ok, field=field_ok, menu=menu_open):
                recovery = Mock()
                recovery.vision.field_hud.return_value = field_ok
                recovery.vision.bonfire_menu.return_value = menu_open
                recovery.vision.sees.return_value = prompt_ok
                frames = iter((live, arrival))

                def observe(check, _timeout):
                    frame = next(frames)
                    return frame if check(frame) else None

                recovery.observe.side_effect = observe
                with patch("travel_route.same_scene", return_value=False) as generic_scene:
                    if prompt_ok and field_ok and not menu_open:
                        self.assertIs(follow_leg(leg, lambda frame: frame is arrival, recovery, Mock(),
                                                 departure_confirmed=True), arrival)
                        recovery.game.tap.assert_called_once_with("e")
                    else:
                        with self.assertRaisesRegex(RouteStop, "未按 E"):
                            follow_leg(leg, lambda frame: frame is arrival, recovery, Mock(),
                                       departure_confirmed=True)
                        recovery.game.tap.assert_not_called()
                generic_scene.assert_not_called()

    def test_travel_waits_for_loading_and_playable_frames_without_scenery(self):
        field, blackout, blocked, landing = (object() for _ in range(4))
        for samples, already_loading, expected in (
                ((field, field, field), False, None),
                ((field, blackout, blocked, landing, landing, landing), False, landing),
                ((landing, landing, landing), True, landing)):
            with self.subTest(samples=samples):
                recovery = Mock()
                recovery.vision.return_loading.side_effect = lambda image: image is blackout

                def observe(predicate, _seconds):
                    consecutive = 0
                    for image in samples:
                        consecutive = consecutive + 1 if predicate(image) else 0
                        if consecutive == 3:
                            return image
                    return None

                recovery.observe.side_effect = observe
                self.assertIs(wait_for_travel_load(recovery, lambda image: image in (field, landing),
                                                   loading_seen=already_loading), expected)

    def test_travel_arrival_ignores_location_title_but_still_checks_scenery(self):
        import cv2

        vision = SimpleNamespace(cv=cv2, field_hud=lambda _: True, bonfire_menu=lambda _: False)
        rng = np.random.default_rng(4)
        clear = rng.integers(0, 80, (1080, 1920, 3), dtype=np.uint8)
        titled = clear.copy()
        titled[450:510, 730:1190] = 240
        self.assertTrue(same_firelink_arrival(titled, clear, vision))
        self.assertFalse(same_scene(titled, clear, vision, arrival=True))

        wrong_scene = clear.copy()
        wrong_scene[160:430, 1120:1610] = 100
        self.assertFalse(same_firelink_arrival(titled, wrong_scene, vision))

    def test_firelink_arrival_ignores_shoulder_weapon_before_confirmed_departure(self):
        import cv2

        vision = SimpleNamespace(cv=cv2, field_hud=lambda _: True, bonfire_menu=lambda _: False)
        rng = np.random.default_rng(3)
        start = rng.integers(40, 180, (1080, 1920, 3), dtype=np.uint8)
        start[907:955, 668:1170] = 15
        without_prompt = start.copy()
        without_prompt[907:955, 668:1170] = 200
        with_weapon = without_prompt.copy()
        cv2.line(with_weapon, (808, 216), (1017, 525), (255, 255, 255), 24)
        self.assertTrue(same_firelink_arrival(start, with_weapon, vision))
        wrong_scene = with_weapon.copy()
        wrong_scene[128:430, 380:770] = 100
        self.assertFalse(same_firelink_arrival(start, wrong_scene, vision))
        finish = object()
        leg = TravelLeg("返程", start, finish, (TravelStep("w", .25, start),))

        for frame, confirmed, passes in (
            (with_weapon, True, True), (without_prompt, False, False),
        ):
            with self.subTest(confirmed=confirmed, passes=passes):
                recovery = Mock()
                recovery.vision = vision
                frames = iter((frame, finish))

                def observe(check, _timeout):
                    candidate = next(frames)
                    return candidate if check(candidate) else None

                recovery.observe.side_effect = observe
                arrival = lambda candidate: candidate is finish
                if passes:
                    self.assertIs(follow_leg(leg, arrival, recovery, Mock(), departure_confirmed=confirmed), finish)
                    self.assertEqual(recovery.game.key.call_args_list, [call("w", True), call("w", False)])
                else:
                    with self.assertRaisesRegex(RouteStop, "已在输入前停止"):
                        follow_leg(leg, arrival, recovery, Mock(), departure_confirmed=confirmed)
                    recovery.game.key.assert_not_called()

    def test_travel_menu_distinguishes_changed_destination_region(self):
        import cv2

        vision = SimpleNamespace(cv=cv2, np=np)
        previous = np.zeros((1080, 1920, 3), np.uint8)
        selected = previous.copy()
        previous[680:692, 500:760] = (14, 80, 183)
        selected[881:893, 500:760] = (14, 80, 183)
        previous[440:570, 980:1360] = 135
        selected[490:620, 1010:1360] = 170
        expected = menu_reference(selected, bonfire=False, vision=vision)
        self.assertTrue(menu_matches(expected, selected, vision))
        self.assertFalse(menu_matches(expected, previous, vision))
        wrong_preview = previous.copy()
        wrong_preview[680:692, 500:760] = 0
        wrong_preview[881:893, 500:760] = (14, 80, 183)
        self.assertFalse(menu_matches(expected, wrong_preview, vision))

    def test_travel_menu_recognizes_first_destination_row(self):
        import cv2

        vision = SimpleNamespace(cv=cv2, np=np)
        first = np.zeros((1080, 1920, 3), np.uint8)
        first[440:570, 980:1360] = 135
        second = first.copy()
        first[376:387, 500:760] = (14, 80, 183)
        second[427:438, 500:760] = (14, 80, 183)
        expected = menu_reference(first, bonfire=False, vision=vision)
        self.assertEqual(expected.position, 381)
        self.assertTrue(menu_matches(expected, first, vision))
        self.assertFalse(menu_matches(expected, second, vision))

    def test_travel_retries_only_while_the_same_destination_stays_selected(self):
        selected, changed, loading, arrived = [object() for _ in range(4)]
        target = SimpleNamespace(highlight=DESTINATION_HIGHLIGHT)
        leg = TravelLeg("去程", object(), arrived, (TravelStep("e", .1, selected, menu=target),))
        for frames, taps, error in (
            ((loading, arrived), 1, None),
            ((selected, loading, arrived), 2, None),
            ((selected, selected), 2, "仍停留"),
            ((changed,), 1, "菜单发生变化"),
            ((RouteCancelled("F10"),), 1, "F10"),
            ((RouteStop("失去焦点"),), 1, "失去焦点"),
        ):
            with self.subTest(taps=taps, error=error):
                recovery = Mock()
                recovery.game.frame.return_value = selected
                observations = iter(frames)

                def observe(predicate, _timeout, **_kwargs):
                    frame = next(observations)
                    if isinstance(frame, Exception):
                        raise frame
                    return frame if predicate(frame) else None

                recovery.observe.side_effect = observe
                predicates = (lambda frame: frame is selected or frame is changed, lambda frame: frame is selected)
                with patch("travel_route.select_destination", return_value=predicates):
                    if error:
                        with self.assertRaisesRegex(RouteStop, error):
                            follow_leg(leg, lambda frame: frame is arrived, recovery, Mock())
                    else:
                        self.assertIs(follow_leg(leg, lambda frame: frame is arrived, recovery, Mock()), arrived)
                self.assertEqual(recovery.game.tap.call_args_list, [call("e")] * taps)

    @staticmethod
    def empty_slot(brightness=96):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        zero = np.unpackbits(np.frombuffer(COIN_ZERO_MASK, np.uint8)).reshape(24, 14).astype(bool)
        frame[960:984, 319:333][zero] = brightness
        return frame

    def test_only_standalone_zero_counts_across_exposures(self):
        for level in (68, 94, 132, 215):
            with self.subTest(level=level):
                frame = self.empty_slot(level)
                self.assertTrue(Recovery.empty_coin_slot(frame))
                frame[964:980, 310:312] = level  # 10, not 0
                self.assertFalse(Recovery.empty_coin_slot(frame))
                frame[964:980, 310:312] = 0
                frame[965:982, 292:295] = level  # another leading digit
                self.assertFalse(Recovery.empty_coin_slot(frame))
        self.assertFalse(Recovery.empty_coin_slot(self.empty_slot(0)))

    def test_dim_icon_fallback_requires_both_identity_and_a_zero_and_cannot_use_an_item(self):
        import cv2

        frame = self.empty_slot(72)
        recovery = Recovery(Mock(), None, SimpleNamespace(cv=cv2, np=np), Mock())
        status = CoinStatus()

        def observe(predicate, _timeout):
            self.assertFalse(predicate(frame))
            self.assertTrue(all(predicate(frame) for _ in range(3)))
            return frame

        with (patch("recovery_loop.region_score", return_value=.81),
              patch("recovery_loop.image_score", return_value=.97) as name,
              patch.object(recovery, "observe", side_effect=observe),
              patch.object(recovery, "select_slot", return_value=frame) as select):
            self.assertTrue(recovery.coin_matches(frame, frame))
            self.assertFalse(recovery.coin_matches(frame, self.empty_slot(0)))
            name.return_value = .40
            self.assertFalse(recovery.coin_matches(frame, frame))
            name.return_value = .97
            recovery.use_coin(frame, at_start=lambda _: True, optional=True, coin_status=status)
        recovery.game.tap.assert_not_called()
        self.assertTrue(status.depleted)
        self.assertEqual(select.call_args.kwargs["target"], "螺旋剑残骸")

    def test_last_coin_disables_search_across_visits_but_not_the_next_job(self):
        before = self.empty_slot(0)
        before[965:978, 310:312] = 230
        after = self.empty_slot()
        stock = CoinStatus()
        game = Mock()
        recovery = Recovery(game, None, Mock(), Mock())

        def observe(check, timeout):
            live = before if timeout == 2.0 else after
            self.assertTrue([check(live) for _ in range(4)][-1])
            return live

        with (patch.object(recovery, "select_slot", side_effect=[before, after]),
              patch.object(recovery, "coin_matches", return_value=True),
              patch.object(recovery, "observe", side_effect=observe)):
            recovery.use_coin(object(), at_start=lambda _: True, optional=True, coin_status=stock)
        self.assertTrue(stock.depleted)
        game.tap.assert_called_once_with("r")
        self.assertEqual(recovery.log.call_args.kwargs["notice"], "coin_empty")
        for _ in range(5):
            new_visit = Recovery(game, None, Mock(), Mock())
            with patch.object(new_visit, "select_slot") as select:
                new_visit.use_coin(object(), optional=True, coin_status=stock)
                select.assert_not_called()
        next_job = Recovery(game, None, Mock(), Mock())
        with patch.object(next_job, "select_slot", side_effect=RouteCancelled("stop")) as select:
            with self.assertRaises(RouteCancelled):
                next_job.use_coin(object(), optional=True, coin_status=CoinStatus())
            select.assert_called_once()

    def test_coin_search_stops_after_one_lap_and_unknown_does_not_poison_another_visit(self):
        from collections import deque
        import cv2

        rng = np.random.default_rng(25)
        bar = deque(rng.integers(0, 256, (3, 1080, 1920, 3), dtype=np.uint8))
        fragment = bar[0]
        game = Mock()
        game.tap.side_effect = lambda _key: bar.rotate(-1)
        game.frame.side_effect = lambda: bar[0]
        vision = SimpleNamespace(cv=cv2, np=np, sees=lambda image, name: image is fragment and name == "return_item")
        recovery = Recovery(game, None, vision, Mock())
        stock = CoinStatus()
        with (patch.object(recovery, "coin_matches", return_value=False),
              patch.object(recovery, "observe", side_effect=lambda check, *a, **kw: bar[0] if check(bar[0]) else None)):
            for _ in range(2):
                recovery.use_coin(object(), at_start=lambda _: True, optional=True, coin_status=stock)
        self.assertIs(bar[0], fragment)
        self.assertEqual(game.tap.call_args_list, [call("down")] * 3)
        self.assertFalse(stock.depleted)
        self.assertTrue(recovery.skip_coin)
        self.assertEqual(recovery.log.call_args.kwargs["notice"], "coin_skipped")
        self.assertFalse(stock.skip_search)
        for _ in range(5):
            visit = Recovery(game, None, vision, recovery.log)
            with (patch.object(visit, "coin_matches", return_value=False),
                  patch.object(visit, "observe", side_effect=lambda check, *a, **kw: bar[0] if check(bar[0]) else None)):
                visit.use_coin(object(), at_start=lambda _: True, optional=True, coin_status=stock)
        self.assertIs(bar[0], fragment)
        self.assertEqual(game.tap.call_args_list, [call("down")] * 6)
        self.assertFalse(stock.depleted)
        self.assertTrue(stock.skip_search)
        self.assertEqual(recovery.log.call_args.kwargs["notice"], "coin_skipped")

    def test_coin_search_retries_a_miss_in_next_visit_and_resets_on_match_only(self):
        stock = CoinStatus(unconfirmed_visits=1)
        visit = Recovery(Mock(), None, Mock(), Mock())
        with (patch.object(visit, "select_slot", side_effect=[SlotNotConfirmed("硬币"), SlotNotConfirmed("残骸")]),
              self.assertRaisesRegex(SlotNotConfirmed, "残骸")):
            visit.use_coin(object(), optional=True, coin_status=stock)
        self.assertEqual(stock.unconfirmed_visits, 1)
        visit = Recovery(Mock(), None, Mock(), Mock())
        with (patch.object(visit, "select_slot"), patch.object(visit, "observe", return_value=None)):
            visit.use_coin(object(), optional=True, coin_status=stock)
        self.assertFalse(stock.skip_search)
        self.assertEqual(stock.unconfirmed_visits, 0)
        visit.game.tap.assert_not_called()

    def test_coin_matches_name_strokes_across_different_hud_backgrounds(self):
        import cv2

        recovery = Recovery(None, None, SimpleNamespace(cv=cv2), None)
        reference = np.full((1080, 1920, 3), 15, np.uint8)
        live = reference.copy()
        for frame in (reference, live):
            cv2.circle(frame, (275, 903), 30, (80, 110, 180), -1)
        reference[995:1019, 229:274] = 105
        live[995:1019, 274:327] = 105
        for frame in (reference, live):
            cv2.putText(frame, "Coin", (229, 1015), cv2.FONT_HERSHEY_SIMPLEX, .7, (230, 230, 230), 1)
        self.assertTrue(recovery.coin_matches(reference, live))

        other_name = live.copy()
        other_name[995:1019, 229:327] = 15
        cv2.putText(other_name, "Gold", (229, 1015), cv2.FONT_HERSHEY_SIMPLEX, .7, (230, 230, 230), 1)
        self.assertFalse(recovery.coin_matches(reference, other_name))
        live[853:945, 235:323] = 15
        self.assertFalse(recovery.coin_matches(reference, live))

    def test_coin_taps_once_and_restores_only_after_a_quantity_change(self):
        game = Mock()
        recovery = Recovery(game, None, Mock(), Mock())
        before = np.zeros((1080, 1920, 3), np.uint8)
        after = before.copy()
        before[965:978, 309:312] = 230
        after[965:978, 313:316] = 230

        def observe(check, timeout):
            frame = before if timeout == 2.0 else after
            if frame is after:
                self.assertEqual(game.method_calls, [call.frame(), call.wait(.35), call.tap("r"), call.wait(4.0)])
            matches = [check(frame) for _ in range(4)]
            self.assertEqual(matches[-3:], [True, True, True])
            return frame

        with patch.object(recovery, "select_slot", side_effect=(before, after)) as select, \
             patch.object(recovery, "start_screen", return_value=True), \
             patch.object(recovery, "coin_matches", return_value=True), \
             patch.object(recovery, "restore_loadout") as restore, \
             patch.object(recovery, "observe", side_effect=observe):
            recovery.use_coin(object())
        game.tap.assert_called_once_with("r")
        self.assertEqual(select.call_count, 2)
        self.assertIs(select.call_args.args[0], after)
        self.assertEqual(select.call_args.args[1:3], ("快捷道具", "down"))
        restore.assert_not_called()

    def test_optional_coin_skips_a_known_empty_slot_or_unconfirmed_use(self):
        before = np.zeros((1080, 1920, 3), np.uint8)
        before[965:978, 309:312] = 230
        for empty in (False, True):
            with self.subTest(empty=empty):
                game = Mock()
                game.frame.return_value = before
                recovery = Recovery(game, None, SimpleNamespace(np=np), Mock())
                evidence = Mock()

                def observe(check, timeout):
                    if timeout == 2.0:
                        self.assertFalse(check(before))
                        self.assertTrue(check(before))
                        return before
                    self.assertFalse(check(before))
                    return None

                with patch.object(recovery, "select_slot", return_value=before) as select, \
                     patch.object(recovery, "coin_matches", return_value=True), \
                     patch.object(recovery, "empty_coin_slot", return_value=empty), \
                     patch.object(recovery, "observe", side_effect=observe):
                    recovery.use_coin(object(), at_start=lambda _: True, log_evidence=evidence, optional=True)
                    recovery.use_coin(object(), at_start=lambda _: True, log_evidence=evidence, optional=True)
                self.assertEqual(game.tap.call_args_list, [] if empty else [call("r")])
                self.assertEqual(select.call_count, 2)
                self.assertEqual(evidence.call_count, 0 if empty else 2)
                notices = [entry.kwargs["notice"] for entry in recovery.log.call_args_list if "notice" in entry.kwargs]
                self.assertEqual(notices, ["coin_empty" if empty else "coin_skipped"])

    def test_coin_waits_for_stable_count_and_saves_both_frames_if_use_is_unconfirmed(self):
        before = np.zeros((1080, 1920, 3), np.uint8)
        before[965:978, 309:312] = 230
        after = before.copy()
        game = Mock()
        recovery = Recovery(game, None, Mock(), Mock())
        evidence = Mock()

        def observe(check, timeout):
            if timeout == 2.0:
                self.assertFalse(check(before))
                self.assertTrue(all(check(before) for _ in range(3)))
                return before
            self.assertFalse(check(after))
            return None

        with patch.object(recovery, "select_slot", return_value=before) as select, \
             patch.object(recovery, "coin_matches", return_value=True), \
             patch.object(recovery, "observe", side_effect=observe):
            with self.assertRaisesRegex(RouteStop, "已停止并保留使用记录"):
                recovery.use_coin(object(), at_start=lambda _: True, log_evidence=evidence)
        self.assertEqual(game.method_calls[:4], [call.frame(), call.wait(.35), call.tap("r"), call.wait(4.0)])
        select.assert_called_once()
        self.assertEqual(evidence.call_count, 2)
        self.assertIs(evidence.call_args_list[0].args[1], before)
        self.assertIs(evidence.call_args_list[1].args[1], after)

    def test_unstable_coin_count_skips_use_and_restores_the_return_item(self):
        before = np.zeros((1080, 1920, 3), np.uint8)
        after = before.copy()
        before[965:978, 309:312] = 230
        after[965:978, 313:316] = 230
        for cancelled in (False, True):
            with self.subTest(cancelled=cancelled):
                game = Mock()
                recovery = Recovery(game, None, Mock(), Mock())
                if cancelled:
                    game.wait.side_effect = RouteCancelled("F10")

                def observe(check, _timeout):
                    for frame in (before, after, before, after):
                        self.assertFalse(check(frame))
                    return None

                with patch.object(recovery, "select_slot", return_value=before), \
                     patch.object(recovery, "coin_matches", return_value=True), \
                     patch.object(recovery, "observe", side_effect=observe):
                    if cancelled:
                        with self.assertRaisesRegex(RouteCancelled, "F10"):
                            recovery.use_coin(object(), at_start=lambda _: True)
                    else:
                        self.assertIs(recovery.use_coin(object(), at_start=lambda _: True), before)
                        self.assertEqual(recovery.select_slot.call_args.kwargs["target"], "螺旋剑残骸")
                        self.assertIn("本轮跳过硬币", recovery.log.call_args.args[0])
                game.tap.assert_not_called()

    def test_missing_coin_still_requires_restoring_the_return_item(self):
        game = Mock()
        recovery = Recovery(game, None, Mock(), Mock())
        for return_item in (object(), SlotNotConfirmed("残骸不在槽里")):
            with self.subTest(restored=not isinstance(return_item, SlotNotConfirmed)):
                with patch.object(recovery, "select_slot", side_effect=[
                    SlotNotConfirmed("硬币不在槽里"), return_item,
                ]) as select:
                    if isinstance(return_item, SlotNotConfirmed):
                        with self.assertRaisesRegex(SlotNotConfirmed, "残骸不在槽里"):
                            recovery.use_coin(object())
                    else:
                        self.assertIs(recovery.use_coin(object()), return_item)
                    self.assertEqual(select.call_args.kwargs["target"], "螺旋剑残骸")
        game.tap.assert_not_called()

    def test_coin_stops_during_use_animation_before_restoring_quick_item(self):
        game = Mock()
        game.wait.side_effect = [None, RouteCancelled("F10")]
        recovery = Recovery(game, None, Mock(), Mock())
        before = np.zeros((1080, 1920, 3), np.uint8)
        before[965:978, 309:312] = 230
        with patch.object(recovery, "select_slot", return_value=before) as select, \
             patch.object(recovery, "observe", return_value=before) as observe:
            with self.assertRaisesRegex(RouteCancelled, "F10"):
                recovery.use_coin(object())

        game.tap.assert_called_once_with("r")
        select.assert_called_once()
        observe.assert_called_once()
