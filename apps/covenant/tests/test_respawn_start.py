"""Exercise the real death -> settlement -> next opening path without game input."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2 as cv
import numpy as np

from concord_route import GameFocusLost, RecoverableRouteStop, RouteCancelled
from material_routes import ROUTE_MATERIALS, material_landing, run_material_farm
from replay_route import RoundInterrupted
from tests.test_material_routes import field, loadout


class RespawnStartTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        self.anchor = loadout(field(8), right_weapon=2)
        self.other = loadout(field(9), right_weapon=2)
        self.changed = self.anchor.copy()
        # One nearby effect covers two of the original right-hand crops. The
        # upper walls on both sides remain unchanged and the player hasn't moved.
        self.changed[552:828, 1100:1820] = self.other[552:828, 1100:1820]
        self.game = Mock(np=np)
        self.game.frame.return_value = self.anchor
        self.game.wait.side_effect = self.wait
        self.game.tap.side_effect = AssertionError("no input expected")
        self.vision = Mock(cv=cv, np=np, sees=Mock(return_value=False), bonfire_menu=Mock(return_value=False))
        self.manager = Mock()
        self.manager.between_rounds.return_value = None
        self.log = Mock()
        self.home = Mock(side_effect=AssertionError("unexpected trip"))
        self.replay = Mock(side_effect=[RoundInterrupted("death", died=True), RouteCancelled("second replay")])
        self.enterContext(patch("time.monotonic", side_effect=lambda: self.now))
        self.enterContext(patch("material_routes.play_replay", self.replay))
        self.enterContext(patch("material_routes.shutil.disk_usage", return_value=SimpleNamespace(free=10**12)))

    def wait(self, seconds):
        self.now += seconds

    def start(self, next_screen, *, key="tongue", settle=3.17, manual=False, coin=None):
        def finish(*args, **kwargs):
            self.assertTrue(kwargs["died"])
            self.wait(settle)
            self.after = self.now
            self.game.frame.side_effect = next_screen if callable(next_screen) else None
            self.game.frame.return_value = next_screen
            return False

        self.manager.finish.side_effect = finish
        with TemporaryDirectory() as tmp:
            run_material_farm(self.game, key, None, Path(tmp), cv, self.log,
                              managed=self.manager, prepared=(Mock(), self.anchor, {}, Mock()),
                              vision=self.vision, initial_frame=self.anchor, recover_position=self.home,
                              landing=material_landing(key, cv, self.anchor), auto_loadout=not manual, coin=coin)

    def test_six_routes_can_start_after_local_scenery_changes(self):
        for key in ROUTE_MATERIALS:
            with self.subTest(key=key):
                self.assertFalse(material_landing(key, cv, self.anchor)(self.changed))
                self.replay.side_effect = [RoundInterrupted("death", died=True), RouteCancelled("second replay")]
                self.game.frame.return_value = self.anchor
                self.manager.reset_mock()
                with self.assertRaisesRegex(RouteCancelled, "second replay"):
                    self.start(self.changed, key=key)
                self.assertEqual(self.manager.begin.call_count, 2)
                self.manager.finish.assert_called_once()
                self.assertLess(self.now - self.after, 1.)
                self.game.tap.assert_not_called()
                self.home.assert_not_called()

    def test_wrong_map_never_begins_a_second_receipt(self):
        with self.assertRaisesRegex(RecoverableRouteStop, "营火位置或视角不符"):
            self.start(self.other)
        self.assertEqual(self.manager.begin.call_count, 1)
        self.assertEqual(self.replay.call_count, 1)
        self.game.tap.assert_not_called()

    def test_optional_screenshot_failure_does_not_cancel_recovery(self):
        def save(message, frame=None, **_kw):
            if "复活后未确认开局" in message and frame is not None:
                raise OSError("image unavailable")

        self.log.side_effect = save
        with self.assertRaisesRegex(RecoverableRouteStop, "营火位置或视角不符"):
            self.start(self.other)
        self.assertIn("诊断截图未能保存", self.log.call_args.args[0])
        self.manager.begin.assert_called_once()

    def test_no_local_reference_before_strict_respawn_confirmation(self):
        def die(*_args, **_kwargs):
            self.game.frame.return_value = self.changed
            raise RoundInterrupted("death", died=True)

        self.replay.side_effect = die
        self.home.side_effect = RouteCancelled("recover normally")
        with self.assertRaisesRegex(RouteCancelled, "recover normally"):
            self.start(self.changed)
        self.home.assert_called_once()
        self.manager.finish.assert_not_called()
        self.replay.assert_called_once()
        self.game.tap.assert_not_called()

    def test_only_fresh_frames_after_settlement_decide_when_to_start(self):
        title = self.anchor.copy()
        title[544:560, 440:1480] = 0
        title[550:553, 440:1480] = 220

        def transient():
            age = self.now - self.after
            if age < 7.:
                return title
            # One good glimpse cannot clear a new interruption.
            if 7.12 < age < 8.:
                return self.other
            return self.changed

        with self.assertRaisesRegex(RouteCancelled, "second replay"):
            self.start(transient)
        self.assertGreaterEqual(self.now - self.after, 8.)
        self.assertLess(self.now - self.after, 9.)
        self.assertFalse(any("开局配装中断" in msg.args[0] for msg in self.log.call_args_list))
        self.game.tap.assert_not_called()

    def test_missing_hud_or_dialog_is_logged_with_the_actual_failed_frame(self):
        for reason in ("血条", "地名", "装备栏", "营火菜单", "残骸返程菜单", "拾取提示", "收纳上限"):
            with self.subTest(reason=reason):
                image = self.changed.copy()
                if reason == "血条":
                    image[76:80, 196:220] = 0
                elif reason == "地名":
                    image[544:560, 440:1480] = 0
                    image[550:553, 440:1480] = 220
                elif reason == "装备栏":
                    image[902:916, :465] = 0
                self.game.frame.return_value = self.anchor
                self.vision.bonfire_menu.side_effect = lambda f: f is image and reason == "营火菜单"
                self.vision.sees.side_effect = lambda f, k: f is image and k == "return_dialog" and reason == "残骸返程菜单"
                self.replay.side_effect = [RoundInterrupted("death", died=True), AssertionError("unsafe replay")]
                self.manager.reset_mock()
                self.log.reset_mock()
                with patch("material_routes.pickup_popup", side_effect=lambda f, _: f is image and reason == "拾取提示"), \
                     patch("material_routes.storage_limit_dialog", side_effect=lambda f, *_: f is image and reason == "收纳上限"), \
                     self.assertRaisesRegex(RecoverableRouteStop, reason):
                    self.start(image)
                self.assertLessEqual(self.now - self.after, 12.01)
                self.assertIs(self.log.call_args.args[1], image)
                self.assertIn("未确认", self.log.call_args.args[0])
                self.manager.begin.assert_called_once()
                self.game.tap.assert_not_called()

    def test_clock_expires_without_extending_the_reference(self):
        with self.assertRaises(RecoverableRouteStop):
            self.start(self.changed, settle=31.)
        self.manager.begin.assert_called_once()
        self.game.tap.assert_not_called()

    def test_focus_loss_discards_the_previous_spawn(self):
        def lose_once():
            self.game.frame.side_effect = None
            self.game.frame.return_value = self.changed
            raise GameFocusLost()
        with self.assertRaises(RecoverableRouteStop):
            self.start(lose_once)
        self.game.recover_focus.assert_called_once()
        self.manager.begin.assert_called_once()
        self.game.tap.assert_not_called()

    def test_intervening_travel_needs_its_own_position(self):
        self.manager.between_rounds.return_value = self.changed
        with self.assertRaises(RecoverableRouteStop):
            self.start(self.changed)
        self.manager.begin.assert_called_once()
        self.game.tap.assert_not_called()

    def test_manual_loadout_keeps_the_quick_item_check(self):
        # Do not erase the selected item between the two durability bars.
        self.changed[902:916, 113:202] = 0
        self.changed[902:916, 359:448] = 0
        with self.assertRaisesRegex(RouteCancelled, "second replay"):
            self.start(self.changed, manual=True)
        self.assertEqual(self.manager.begin.call_count, 2)
        self.game.tap.assert_not_called()

    def test_coin_and_final_check_use_fresh_position_and_never_repeat_coin(self):
        from recovery_loop import Recovery

        def coin(_reference, *, at_start, **kwargs):
            self.assertTrue(at_start(self.game.frame()))
            if use.call_count == 2:
                self.game.frame.return_value = self.other

        with patch.object(Recovery, "use_coin", side_effect=coin) as use, \
             self.assertRaisesRegex(RecoverableRouteStop, "开打前未确认"):
            self.start(self.changed, coin=self.anchor)
        self.assertEqual(use.call_count, 2)
        self.manager.begin.assert_called_once()
        self.game.tap.assert_not_called()

    def test_cached_window_frame_cannot_supply_a_second_observation(self):
        from game_frames import WindowFrameSource

        source = object.__new__(WindowFrameSource)

        def freeze_after_settlement(_number):
            self.game.screen = source
            source.last_grab_ns = 101

        self.manager.between_rounds.side_effect = freeze_after_settlement
        with patch("time.perf_counter_ns", return_value=100), \
             self.assertRaisesRegex(RecoverableRouteStop, "画面未连续稳定"):
            self.start(self.changed)
        self.manager.begin.assert_called_once()
        self.game.tap.assert_not_called()

    def test_stop_during_the_new_observation_propagates(self):
        def stop():
            raise RouteCancelled("F10")
        with self.assertRaisesRegex(RouteCancelled, "F10"):
            self.start(stop)
        self.assertEqual(self.manager.begin.call_count, 1)
        self.game.tap.assert_not_called()
        self.home.assert_not_called()
