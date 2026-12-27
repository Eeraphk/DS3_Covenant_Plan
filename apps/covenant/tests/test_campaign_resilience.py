"""Exercise real scheduling, time limits and receipts. No hooks or game inputs."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import cv2 as cv
import numpy as np

from concord_route import Game, GameFocusLost, GameWindowUnavailable, RecoverableRouteStop, RouteCancelled, RouteRepairError, RouteStop
from farm_campaign import (
    FINAL_RETRY_DELAY, MAX_FAILED_VISITS, MAX_HOME_ATTEMPTS, MAX_SETTLEMENT_ATTEMPTS,
    FarmJob, FarmRoute, IncompleteCampaign, run_campaign,
)
from farm_evidence import RoundEvidence
from farm_progress import FarmProgress
from game_frames import WindowFrameError, WindowFrameSource, WindowFrameStale
from material_routes import (
    ROUTE_MATERIALS, WeaponUnavailable, matches_scene, material_landing, run_material_farm, switch_material_grip,
)
from recovery_loop import Recovery, SlotNotConfirmed
from tests.test_material_routes import field, loadout
from travel_route import TravelLeg, TravelStep, approach_bonfire, follow_leg


class FakeClock:
    def __init__(self):
        self.now = 0.

    def wait(self, seconds):
        assert seconds > 0
        self.now += seconds

    def install(self, case):
        case.enterContext(patch("time.monotonic", side_effect=lambda: self.now))
        case.enterContext(patch("time.perf_counter_ns", side_effect=lambda: int(self.now * 1e9)))
        return self


class SharedObservationTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock().install(self)
        self.game = Mock(screen=None, np=np)
        self.game.wait.side_effect = self.clock.wait
        self.rec = Recovery(self.game, None, Mock(cv=cv, np=np), Mock())

    def test_wrong_departure_after_wait_does_not_move_or_confirm(self):
        self.game.frame.return_value = "not the hub"
        self.rec.vision.field_hud.return_value = True
        self.rec.vision.bonfire_menu.return_value = False
        leg = TravelLeg("出发", "hub", "target", (TravelStep("w", .25, None, approach=True),))
        with self.assertRaises(RecoverableRouteStop):
            follow_leg(leg, lambda _: True, self.rec, Mock(), departure_confirmed=True,
                       departure=lambda f: f == "hub")
        self.game.tap.assert_not_called()
        self.game.key.assert_not_called()

    def test_approach_and_supplement_do_not_sleep_beyond_key_release(self):
        events = []
        self.game.key.side_effect = lambda key, down: events.append((key, down, self.clock.now))
        self.game.frame.return_value = "field"
        with self.assertRaisesRegex(RecoverableRouteStop, "篝火提示"):
            approach_bonfire(Mock(), TravelStep("w", .252, None), self.rec, lambda _: True, lambda _: False, Mock())
        self.assertEqual([(key, down) for key, down, _ in events], [("w", True), ("w", False)] * 2)
        self.assertAlmostEqual(events[1][2] - events[0][2], .452)
        self.assertAlmostEqual(events[3][2] - events[2][2], .25)
        self.game.tap.assert_not_called()

    def test_stale_picture_cannot_trigger_second_step_or_advance_any_predicate(self):
        screen = self.game.screen = WindowFrameSource.__new__(WindowFrameSource)
        screen.last_grab_ns = 10
        observed = Mock(return_value=True)
        self.assertIsNone(self.rec.observe(observed, .45))
        self.assertEqual(observed.call_count, 1)
        with self.assertRaisesRegex(RecoverableRouteStop, "新画面"):
            approach_bonfire(Mock(), TravelStep("w", .252, None), self.rec, lambda _: True, lambda _: False, Mock())
        self.assertEqual(self.game.key.call_args_list, [call("w", True), call("w", False)])
        self.game.tap.assert_not_called()

    def test_focus_loss_or_stop_during_move_always_releases(self):
        for error in (RouteCancelled("F10"), GameFocusLost()):
            with self.subTest(error=error):
                self.game.key.reset_mock()
                self.game.frame.side_effect = error
                with self.assertRaises(type(error)):
                    approach_bonfire(Mock(), TravelStep("w", .252, None), self.rec, lambda _: True, lambda _: False, Mock())
                self.assertEqual(self.game.key.call_args_list, [call("w", True), call("w", False)])
                self.game.tap.assert_not_called()

    def test_one_lost_direction_key_is_retried_but_changed_or_unsafe_state_is_not(self):
        for outcome, expected in (("lost", 2), ("late", 1), ("unsafe", 1), ("unchanged", 2)):
            with self.subTest(outcome=outcome):
                self.clock.now = 0.
                self.game.tap.reset_mock()

                def frame():
                    if outcome == "late" and self.clock.now >= 1.12 or outcome == "lost" and self.game.tap.call_count == 2:
                        return "wanted"
                    return "menu" if outcome == "unsafe" else "original"

                self.game.frame.side_effect = frame
                def select():
                    return self.rec.select_slot("original", "左手装备", "arrow_left", 3,
                                                lambda f: f != "menu", lambda f: f == "wanted",
                                                same_icon=lambda a, b: a == b)
                if outcome in ("lost", "late"):
                    self.assertEqual(select(), "wanted")
                else:
                    with self.assertRaises(SlotNotConfirmed):
                        select()
                self.assertEqual(self.game.tap.call_args_list, [call("arrow_left")] * expected)

    def test_missing_grip_update_can_be_late_or_lost(self):
        for late in (True, False):
            with self.subTest(late=late), patch("material_routes.active_hands", side_effect=lambda f: f):
                self.game.tap.reset_mock()
                self.clock.now = 0.
                self.game.frame.side_effect = lambda: (
                    (False, True) if self.game.tap.call_count == 2 or late and self.clock.now >= 1.55 else (True, True))
                self.assertEqual(switch_material_grip(self.rec, (True, True), lambda _: True), (False, True))
                self.assertEqual(self.game.tap.call_args_list, [call("f")] * (1 if late else 2))

    def test_transient_capture_stall_retries_only_when_idle(self):
        live = np.zeros((3, 3, 4), np.uint8)
        game = Game.__new__(Game)
        game.info = SimpleNamespace(x=0, y=0, width=3, height=3)
        game.guard, game.wait, game.np = Mock(), self.clock.wait, np
        for active, recording, exc, retries in (
            (False, False, WindowFrameStale("暂未更新"), 1),
            (True, False, WindowFrameStale("暂未更新"), 0),
            (False, True, WindowFrameStale("暂未更新"), 0),
            (False, False, WindowFrameError("窗口位置变化"), 0),
        ):
            with self.subTest(active=active, recording=recording, error=exc):
                game.held = {"w"} if active else set()
                game.screen = Mock()
                game.screen.grab.side_effect = [exc, live]
                if retries:
                    self.assertEqual(game.frame().shape, (3, 3, 3))
                else:
                    with self.assertRaises(GameWindowUnavailable):
                        game.frame(game.screen if recording else None)
                self.assertEqual(game.screen.grab.call_count, retries + 1)
        game.screen.grab.side_effect = WindowFrameStale("暂未更新")
        with self.assertRaises(GameWindowUnavailable):
            game.frame()
        self.assertEqual(game.screen.grab.call_count, 7)
        game.wait = Mock(side_effect=RouteCancelled("F10"))
        with self.assertRaises(RouteCancelled):
            game.frame()

    def test_lighting_fallback_requires_strong_independent_evidence_on_both_sides(self):
        placeholders = ((0, 0, 0), (0, 0, 0))
        for scores, expected in [
            ((.99, .74, .84, .98, .82, .97), True),
            ((.99, .74, .80, .98, .82, .97), False),
            ((.99, .74, .84, .98, .82, .84), False),
            ((.99, .97, .99, .90, .82, .84), False),
        ]:
            with self.subTest(scores=scores), patch("material_routes.image_score", side_effect=scores * 2):
                self.assertFalse(matches_scene(placeholders, placeholders, cv))
                self.assertEqual(matches_scene(placeholders, placeholders, cv, allow_lighting=True), expected)

    def test_wrong_map_after_preparation_never_starts_replay_or_receipt(self):
        anchor = loadout(field(5), right_weapon=2)
        wrong = loadout(field(6), right_weapon=2)
        self.game.frame.return_value = wrong
        vision = Mock(cv=cv, np=np)
        vision.bonfire_menu.return_value = False
        vision.sees.return_value = False
        manager = Mock()
        landing = material_landing("tongue", cv, anchor)
        self.assertFalse(landing(wrong))
        with TemporaryDirectory() as tmp, patch("material_routes.play_replay") as play, \
             self.assertRaisesRegex(RecoverableRouteStop, "目标营火"):
            run_material_farm(self.game, "tongue", None, Path(tmp), cv, Mock(), managed=manager,
                              prepared=(Mock(), anchor, {}, Mock()), vision=vision, initial_frame=anchor,
                              landing=landing)
        play.assert_not_called()
        manager.begin.assert_not_called()
        self.game.tap.assert_not_called()

    def test_wrong_map_before_coin_cannot_consume_or_switch_items(self):
        anchor = loadout(field(5), right_weapon=2)
        self.game.frame.return_value = loadout(field(6), right_weapon=2)
        vision = Mock(cv=cv, np=np)
        vision.bonfire_menu.return_value = vision.sees.return_value = False
        manager = Mock()
        with TemporaryDirectory() as tmp, patch("material_routes.play_replay") as play, \
             self.assertRaises(RecoverableRouteStop):
            run_material_farm(self.game, "tongue", None, Path(tmp), cv, Mock(), managed=manager, coin=anchor,
                              prepared=(Mock(), anchor, {}, Mock()), vision=vision, initial_frame=anchor,
                              landing=material_landing("tongue", cv, anchor))
        play.assert_not_called()
        manager.begin.assert_not_called()
        self.game.tap.assert_not_called()

    def test_low_disk_space_is_passive_bounded_and_cancellable(self):
        self.game.stopped.wait.side_effect = self.clock.wait
        with TemporaryDirectory() as tmp, patch("material_routes.shutil.disk_usage", return_value=Mock(free=0)), \
             patch("material_routes.play_replay") as play:
            manager = Mock()
            for cancel in (False, True):
                self.game.check_stop.side_effect = RouteCancelled("F10") if cancel else None
                with self.assertRaises(RouteCancelled if cancel else RouteRepairError):
                    run_material_farm(self.game, "tongue", None, Path(tmp), cv, Mock(), managed=manager,
                                      prepared=(Mock(), field(12), {}, Mock()), vision=Mock(), initial_frame=field(12))
            self.assertEqual(self.clock.now, 300)
            manager.begin.assert_not_called()
            play.assert_not_called()


class CampaignResilienceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.clock = FakeClock().install(self)
        self.game = Mock(np=np)
        self.game.stopped.is_set.return_value = False
        self.game.stopped.wait.side_effect = self.clock.wait
        self.game.wait.side_effect = self.clock.wait
        self.log = Mock()
        self.progress = FarmProgress(self.root / "progress.json")
        self.progress.edit({key: {"bag": 0, "offered": 0, "target": 1} for key in ROUTE_MATERIALS})
        self.hub = "hub"
        self.live = self.hub

        def stub(name, **kwargs):
            return self.enterContext(patch("farm_campaign." + name, **kwargs))

        stub("open_battle_recording")
        stub("load_calibrated_vision")
        self.load_leg = stub("load_leg", return_value=Mock(start=self.hub))
        stub("same_firelink_arrival", side_effect=lambda _, f, __: f == self.hub)
        stub("prepare_material_farm", side_effect=lambda key, *_: (Mock(first_ns=0, duration_ns=1), key, {}, None))
        self.validate = stub("validate_material_travel", side_effect=lambda key, *_, **kw: {
            "inbound": SimpleNamespace(start=self.hub, finish=key),
            "outbound": SimpleNamespace(start=key, finish=self.hub)})
        stub("material_landing", side_effect=lambda key, *_: lambda f: f == key)
        stub("material_field_ready", return_value=True)
        stub("arrival_title_visible", return_value=False)
        self.reader = stub("FarmSamples").return_value.load.return_value
        self.reader.review.return_value = RoundEvidence(1, 1, 1, 1, False, ())
        self.game.frame.side_effect = lambda: self.live
        self.home = stub("return_to_firelink", side_effect=self.go_home)
        self.follow = stub("follow_leg", side_effect=self.travel)
        self.farm = stub("run_material_farm", side_effect=self.collect)
        self.visits = []

    def go_home(self, *_args, **_kw):
        self.live = self.hub
        return self.live

    def travel(self, leg, predicate, *_args, **_kw):
        self.assertEqual(self.live, leg.start)
        self.live = leg.finish
        self.assertTrue(predicate(self.live))
        return self.live

    def collect(self, _game, key, _battle, folder, *_args, managed, **_kw):
        self.visits.append(key)
        receipt = folder / "round_000001"
        managed.begin(receipt)
        self.assertTrue(managed.finish(receipt, None, True))

    def campaign(self, *keys, unlimited=False):
        routes = tuple(FarmRoute(key, None, {}, None) for key in keys)
        self.job = FarmJob(routes, None, self.progress, rotate_on_drop=len(keys) > 1, unlimited=unlimited)
        return run_campaign(self.game, self.job, self.root, cv, self.log)

    def test_bad_recordings_are_isolated_during_automatic_preflight(self):
        self.load_leg.side_effect = [RouteStop("缺首段"), Mock(start=self.hub)]
        valid = self.validate.side_effect

        def validate(key, *args, **kwargs):
            if key == "tongue":
                raise RouteStop("录像结束位置不符")
            return valid(key, *args, **kwargs)
        self.validate.side_effect = validate
        routes = tuple(FarmRoute(k, None, {"inbound": k}, None) for k in ("tongue", "dregs"))
        job = FarmJob(routes, "tongue", self.progress, rotate_on_drop=True,
                      unavailable=(RouteRepairError("缺战斗录像", "battle_missing", "sunlight"),))
        with self.assertRaises(IncompleteCampaign) as result:
            run_campaign(self.game, job, self.root, cv, self.log)
        self.assertEqual([(e.material, e.area) for e in result.exception.issues],
                         [("sunlight", "battle_missing"), ("tongue", "travel")])
        self.assertEqual(self.visits, ["dregs"])
        self.assertEqual(len(self.progress.data["receipts"]), 1)
        self.assertEqual(self.load_leg.call_count, 2)
        self.assertFalse(any("刷取完成" in c.args[0] for c in self.log.call_args_list))

    def test_all_preflight_failures_and_cancellation_do_not_touch_game(self):
        for error, expected in [(RouteStop("坏录像"), IncompleteCampaign),
                                (RouteCancelled("F10"), RouteCancelled)]:
            with self.subTest(error=error):
                self.validate.side_effect = error
                with self.assertRaises(expected):
                    self.campaign("tongue", "dregs")
                self.game.frame.assert_not_called()
                self.follow.assert_not_called()
                self.home.assert_not_called()

    def test_one_consecutive_failure_on_every_route_recovers_without_duplicates(self):
        attempts = set()

        def farm(*args, **kwargs):
            if args[1] not in attempts:
                attempts.add(args[1])
                raise RecoverableRouteStop("延迟")
            self.collect(*args, **kwargs)
        self.farm.side_effect = farm
        self.campaign(*tuple(ROUTE_MATERIALS))
        self.assertEqual(self.visits, list(ROUTE_MATERIALS))
        self.assertEqual(len(self.progress.data["receipts"]), 6)
        self.assertEqual(self.job.watch.failed_visits, {})
        self.assertTrue(all(row["remaining"] == 0 for row in self.progress.snapshot()[0]))
        self.assert_scoped_returns(tuple(ROUTE_MATERIALS) * 2)

    def assert_scoped_returns(self, expected):
        self.assertEqual(len(self.home.call_args_list), len(expected))
        for invocation, key in zip(self.home.call_args_list, expected):
            leg, = invocation.args[2]
            self.assertEqual(leg.start, key)
            self.assertIn(ROUTE_MATERIALS[key][0], invocation.kwargs["label"])

    def test_demo_failure_after_arrival_returns_by_fragment(self):
        keys = tuple(reversed(ROUTE_MATERIALS))
        self.farm.side_effect = RecoverableRouteStop("复活后菜单延迟")
        job = FarmJob(tuple(FarmRoute(key, None, {}, None) for key in keys), None, None, demo=True)
        issues = run_campaign(self.game, job, self.root, cv, self.log)
        self.assertEqual([issue.material for issue in issues], list(keys))
        self.assert_scoped_returns([key for key in keys for _ in range(2)])
        self.assertEqual(self.farm.call_count, 12)
        self.assertFalse(self.progress.data["receipts"])

    def demo(self, *keys):
        job = FarmJob(tuple(FarmRoute(key, None, {}, None) for key in keys), None, None, demo=True)
        return run_campaign(self.game, job, self.root, cv, self.log)

    def test_demo_uses_fresh_arrivals_and_counts_first_and_retry_separately(self):
        self.farm.side_effect = [False, True, True, False, False, True]
        issues = self.demo("tongue", "sunlight", "swordgrass", "dregs")
        self.assertEqual([e.material for e in issues], ["swordgrass"])
        sequence = ["tongue", "tongue", "sunlight", "swordgrass", "swordgrass", "dregs"]
        self.assert_scoped_returns(sequence)
        self.assertEqual([c.args[1] for c in self.farm.call_args_list], sequence)
        self.assertEqual([c.kwargs["initial_frame"] for c in self.farm.call_args_list], sequence)
        self.assertEqual(self.follow.call_count, 6)
        results = [c.kwargs["demo_result"] for c in self.log.call_args_list if "demo_result" in c.kwargs]
        self.assertEqual([row["status"] for row in results],
                         ["首次未完成", "重试完成", "首次完成", "首次未完成", "两次未完成", "首次完成"])
        self.assertEqual([row["attempt"] for row in results], [1, 2, 1, 1, 2, 1])
        self.assertEqual([row["material"] for row in results if row.get("retrying")], ["tongue", "swordgrass"])
        self.assertFalse(self.progress.data["receipts"])

    def assert_no_combat_retry_hint(self):
        self.assertFalse(any(c.kwargs.get("demo_result", {}).get("retrying") for c in self.log.call_args_list))

    def test_demo_travel_error_can_recover_without_spending_an_extra_battle(self):
        def first_trip_fails(*args, **kwargs):
            if self.follow.call_count == 1:
                raise RecoverableRouteStop("菜单未响应")
            return self.travel(*args, **kwargs)

        self.follow.side_effect = first_trip_fails
        self.farm.side_effect = [True]
        self.assertEqual(self.demo("tongue"), ())
        self.assert_scoped_returns(["tongue", "tongue"])
        self.farm.assert_called_once()
        self.assert_no_combat_retry_hint()

    def test_missing_weapon_does_not_repeat_travel_or_block_manual_routes(self):
        self.farm.side_effect = [WeaponUnavailable("未找到可用的左手装备"), True]
        issues = self.demo("tongue", "dregs")
        self.assertEqual([e.material for e in issues], ["tongue"])
        self.assert_scoped_returns(["tongue", "dregs"])
        self.assert_no_combat_retry_hint()
        self.farm.side_effect = WeaponUnavailable("未找到可用的右手装备")
        with self.assertRaises(IncompleteCampaign) as error:
            self.campaign("concord", unlimited=True)
        self.assertIn("右手装备", str(error.exception.issues[0]))
        self.assertEqual(self.farm.call_count, 3)
        self.assertFalse(self.progress.data["receipts"])

    def test_demo_cancel_during_combat_never_travels_or_retries(self):
        self.farm.side_effect = RouteCancelled("F10")
        with self.assertRaises(RouteCancelled):
            self.demo("tongue", "sunlight")
        self.home.assert_not_called()
        self.farm.assert_called_once()

    def test_demo_stopped_after_return_never_reenters(self):
        self.farm.side_effect = [False]

        def cancel_at_hub(*args, **kwargs):
            self.game.check_stop.side_effect = RouteCancelled("F10")
            return self.go_home(*args, **kwargs)

        self.home.side_effect = cancel_at_hub
        with self.assertRaises(RouteCancelled):
            self.demo("tongue", "sunlight")
        self.farm.assert_called_once()
        self.follow.assert_called_once()

    def test_demo_failed_combat_cannot_restart_before_confirmed_return(self):
        self.farm.side_effect = [False]
        self.home.side_effect = RecoverableRouteStop("无法回到传火祭祀场")
        with self.assertRaises(RouteRepairError) as error:
            self.demo("dregs", "tongue")
        self.assertEqual(error.exception.area, "hub")
        self.assertEqual(self.home.call_count, MAX_HOME_ATTEMPTS)
        self.farm.assert_called_once()
        self.follow.assert_called_once()
        self.assert_no_combat_retry_hint()

    def test_sixth_round_and_drop_only_retry_fragment_across_rotation(self):
        keys = tuple(ROUTE_MATERIALS)

        def follow(leg, *args, **kwargs):
            if leg.finish == self.hub:
                self.assertEqual(leg.start, self.live)
                self.fail("不能回放返程录像")
            return self.travel(leg, *args, **kwargs)

        def home(*args, **kwargs):
            if self.home.call_count % 2:
                raise RecoverableRouteStop("传送列表延迟")
            return self.go_home(*args, **kwargs)

        def farm(*args, managed, **kwargs):
            self.assertEqual(managed.between_rounds(6), args[1])
            self.collect(*args, managed=managed, **kwargs)

        self.follow.side_effect = follow
        self.home.side_effect = home
        self.farm.side_effect = farm
        self.campaign(*keys)
        self.assert_scoped_returns([key for key in keys for _ in range(4)])
        self.assertEqual(self.visits, list(keys))
        self.assertEqual(len(self.progress.data["receipts"]), len(keys))

    def test_demo_retries_only_fragment_and_never_replays_battle(self):
        routes = (FarmRoute("sunlight", None, {}, None),)
        job = FarmJob(routes, None, None, demo=True)
        self.farm.side_effect = None
        self.farm.return_value = True
        self.home.side_effect = (RecoverableRouteStop("残骸菜单延迟"), self.hub)
        self.assertEqual(run_campaign(self.game, job, self.root, cv, self.log), ())
        self.farm.assert_called_once()
        self.follow.assert_called_once()
        self.assert_scoped_returns(["sunlight"] * 2)

    def test_demo_exhausted_return_budget_does_not_restart_recovery(self):
        job = FarmJob((FarmRoute("sunlight", None, {}, None),), None, None, demo=True)
        self.farm.side_effect = None
        self.home.side_effect = RecoverableRouteStop("未确认残骸")
        with self.assertRaises(RouteRepairError) as error:
            run_campaign(self.game, job, self.root, cv, self.log)
        self.assertEqual(error.exception.area, "hub")
        self.assertEqual(self.home.call_count, MAX_HOME_ATTEMPTS)
        self.follow.assert_called_once()

    def test_position_recovery_reenters_same_map_with_its_own_templates(self):
        keys = ("concord", "sunlight", "tongue")

        def farm(*args, recover_position, managed, **kwargs):
            self.assertEqual(recover_position(), args[1])
            self.collect(*args, managed=managed, **kwargs)

        self.farm.side_effect = farm
        self.campaign(*keys)
        self.assert_scoped_returns([key for key in keys for _ in range(2)])
        self.assertEqual(self.visits, list(keys))

    def test_persistent_wrong_map_is_deferred_healthy_routes_finish_without_false_success(self):
        def follow(leg, *args, **kwargs):
            if leg.finish == "swordgrass":
                self.live = "wrong"
                return self.live
            return self.travel(leg, *args, **kwargs)
        self.follow.side_effect = follow
        keys = tuple(ROUTE_MATERIALS)
        with self.assertRaises(IncompleteCampaign) as result:
            self.campaign(*keys)
        self.assertEqual(self.visits, [k for k in keys if k != "swordgrass"])
        self.assertEqual(len(self.progress.data["receipts"]), 5)
        self.assertIsNone(self.progress.snapshot()[1])
        self.assertEqual(self.job.watch.failed_visits["swordgrass"], MAX_FAILED_VISITS + 1)
        issue, = result.exception.issues
        self.assertEqual((issue.area, issue.material), ("travel", "swordgrass"))
        self.assertTrue(any(c.args == (FINAL_RETRY_DELAY,) for c in self.game.stopped.wait.call_args_list))
        self.assertFalse(any("刷取完成" in c.args[0] for c in self.log.call_args_list))

    def test_all_blocked_routes_are_finite_and_single_never_expands_selection(self):
        self.farm.side_effect = RecoverableRouteStop("配装未确认")
        for keys in (("tongue",), ("sunlight", "concord", "dregs")):
            with self.subTest(keys=keys), self.assertRaises(IncompleteCampaign) as result:
                self.farm.reset_mock()
                self.home.reset_mock()
                self.campaign(*keys, unlimited=len(keys) == 1)
            self.assertEqual([i.material for i in result.exception.issues], list(keys))
            self.assertEqual([c.args[1] for c in self.farm.call_args_list], list(keys) * (MAX_FAILED_VISITS + 1))
            self.assert_scoped_returns(list(keys) * MAX_FAILED_VISITS + [keys[0], *keys])

    def test_final_retry_can_succeed_and_only_progress_on_this_route_clears_failures(self):
        def farm(*args, **kwargs):
            if args[1] == "tongue" and self.job.watch.failed_visits["tongue"] < MAX_FAILED_VISITS:
                raise RecoverableRouteStop("画面暂未稳定")
            return self.collect(*args, **kwargs)
        self.farm.side_effect = farm
        self.campaign("tongue", "sunlight")
        self.assertEqual(self.visits, ["sunlight", "tongue"])
        self.assertEqual(self.job.watch.failed_visits, {})
        self.assertEqual(len(self.progress.data["receipts"]), 2)

    def test_permanent_hub_error_is_bounded_and_stops_before_next_map(self):
        self.farm.side_effect = RecoverableRouteStop("未确认配装")
        self.home.side_effect = RecoverableRouteStop("菜单不可用")
        with self.assertRaises(RouteRepairError) as result:
            self.campaign("tongue", "sunlight")
        self.assertEqual(result.exception.area, "hub")
        self.assertEqual(self.home.call_count, MAX_HOME_ATTEMPTS)
        self.farm.assert_called_once()
        self.assertEqual(self.game.release.call_count, MAX_HOME_ATTEMPTS + 1)

    def test_cancel_during_last_cooldown_does_not_resume(self):
        def wait(seconds):
            if seconds == FINAL_RETRY_DELAY:
                self.game.check_stop.side_effect = RouteCancelled("F10")
            self.clock.wait(seconds)
        self.game.stopped.wait.side_effect = wait
        self.farm.side_effect = RecoverableRouteStop("配装未确认")
        with self.assertRaisesRegex(RouteCancelled, "F10"):
            self.campaign("sunlight")
        self.assertEqual(self.farm.call_count, MAX_FAILED_VISITS)
        self.assertEqual(self.home.call_count, MAX_FAILED_VISITS)

    def test_interruption_after_pickup_is_settled_once_before_hub_even_if_hub_fails(self):
        def fail(*args, managed, **kw):
            managed.begin(args[3] / "round_000001")
            raise RecoverableRouteStop("加载异常")
        self.farm.side_effect = fail
        self.home.side_effect = RecoverableRouteStop("未识别位置")
        with self.assertRaises(RouteRepairError):
            self.campaign("tongue")
        saved = FarmProgress(self.progress.path)
        self.assertEqual(saved.data["materials"]["tongue"]["bag"], 1)
        self.assertIsNone(saved.snapshot()[1])
        self.reader.review.assert_called_once()
        self.assert_scoped_returns(["tongue"] * MAX_HOME_ATTEMPTS)

    def test_mid_round_recovery_failure_settles_without_starting_another_home_loop(self):
        def lose_position(*args, managed, recover_position, **kw):
            managed.begin(args[3] / "round_000001")
            recover_position()
        self.farm.side_effect = lose_position
        self.home.side_effect = RecoverableRouteStop("未知场景")
        with self.assertRaises(RouteRepairError):
            self.campaign("swordgrass")
        self.assertEqual(self.home.call_count, MAX_HOME_ATTEMPTS)
        self.assertIsNone(self.progress.snapshot()[1])
        self.assertEqual(self.progress.data["materials"]["swordgrass"]["bag"], 1)
        self.reader.review.assert_called_once()

    def test_busy_ledger_retries_in_place_without_another_fight_or_duplicate(self):
        import os
        replace_file = os.replace
        attempts = []

        def occupied(src, dst):
            attempts.append(dst)
            if len(attempts) in (1, 3):
                raise PermissionError("账本被短暂占用")
            replace_file(src, dst)
        with patch("capture.os.replace", side_effect=occupied):
            self.campaign("tongue")
        self.assertEqual(len(attempts), 4)
        self.farm.assert_called_once()
        self.home.assert_called_once()
        self.reader.review.assert_called_once()
        saved = FarmProgress(self.progress.path)
        self.assertEqual(saved.data["materials"]["tongue"]["bag"], 1)
        self.assertEqual(len(saved.data["receipts"]), 1)
        self.assertIsNone(saved.snapshot()[1])

    def test_permanently_locked_commit_preserves_pending_without_extra_input(self):
        with patch.object(self.progress, "commit", side_effect=PermissionError("占用")) as commit, \
             self.assertRaises(RouteRepairError) as result:
            self.campaign("tongue")
        self.assertEqual(result.exception.area, "files")
        self.assertEqual(commit.call_count, MAX_SETTLEMENT_ATTEMPTS)
        self.farm.assert_called_once()
        self.home.assert_not_called()
        self.assertEqual(FarmProgress(self.progress.path).snapshot()[1]["material"], "tongue")

    def test_cancel_during_local_save_backoff_does_not_repeat_or_enter_combat(self):
        def stop(seconds):
            self.game.check_stop.side_effect = RouteCancelled("F10")
        self.game.stopped.wait.side_effect = stop
        with patch.object(self.progress, "begin", side_effect=PermissionError("占用")) as begin, \
             self.assertRaises(RouteCancelled):
            self.campaign("tongue")
        begin.assert_called_once()
        self.reader.review.assert_not_called()
        self.home.assert_not_called()
        self.assertIsNone(FarmProgress(self.progress.path).snapshot()[1])

    def test_persistent_save_error_leaves_pending_and_never_starts_a_second_fight(self):
        self.progress.begin("tongue", "old/round_000001")
        with patch.object(self.progress, "commit", side_effect=OSError("disk full")) as commit, \
             self.assertRaises(RouteRepairError) as result:
            self.campaign("tongue")
        self.assertEqual(result.exception.area, "files")
        self.assertEqual(commit.call_count, MAX_SETTLEMENT_ATTEMPTS)
        self.assertEqual(self.progress.snapshot()[1]["id"], "old/round_000001")
        self.follow.assert_not_called()
        self.farm.assert_not_called()
