"""Empty slots, two-handed grips and unavailable HUDs. All frames and input are simulated."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2 as cv
import numpy as np

from concord_route import GameFocusLost, RecoverableRouteStop, RouteCancelled
from environment_check import field_issue, scan_loadout
from material_routes import (
    ONE_HAND_EACH, RIGHT_TWO_HANDED, ROUTE_MATERIALS, WeaponUnavailable,
    active_hands, material_slot_target, restore_material_start,
)
from recovery_loop import SLOTS
from tests.test_material_routes import field, loadout


def empty(image, *sides):
    image = image.copy()
    for side in sides:
        x = 105 if side == 0 else 354
        image[750:920, x:x + 101] = 18
    return image


class WeaponRecoveryTests(TestCase):
    def setUp(self):
        self.t = 0.
        self.enterContext(patch("time.monotonic", side_effect=lambda: self.t))
        self.enterContext(patch("time.perf_counter_ns", side_effect=lambda: int(self.t * 1e9)))
        self.game = Mock(screen=None, np=np)
        self.game.wait.side_effect = self.wait
        self.base = loadout(field(1), right_weapon=2)
        self.dual = loadout(field(1), right_weapon=2, two_handed=True)
        self.vision = SimpleNamespace(cv=cv, np=np, bonfire_menu=lambda _: False,
                                      sees=lambda _, name: name == "return_item")
        self.keys = []
        self.game.tap.side_effect = self.tap
        self.game.frame.side_effect = lambda: self.live

    def wait(self, seconds):
        self.t += seconds

    def tap(self, key):
        self.keys.append(key)
        if key == "f":
            if self.live is self.dual:
                self.live = self.base
            elif active_hands(self.live) == ONE_HAND_EACH:
                self.live = self.dual
            else:
                self.fail("F must not be used on an empty hand")
        else:
            self.assertIn(key, ("arrow_left", "arrow_right"))
            x = 105 if key == "arrow_left" else 354
            self.live[750:920, x:x + 101] = self.base[750:920, x:x + 101]

    def inspect(self, target=None):
        anchor = self.base if target is None else target
        expected = {name: material_slot_target(anchor, name, cv, self.vision) for name, _, _ in SLOTS}
        targets = {key: (active_hands(anchor), expected) for key in ROUTE_MATERIALS}
        rows = []
        scan_loadout(self.game, self.vision, self.live, targets, {}, None, Mock(), rows)
        return {row["name"]: row for row in rows}

    def restore(self, target=None, **kwargs):
        return restore_material_start(self.game, self.base if target is None else target,
                                      self.live, cv, Mock(), vision=self.vision, **kwargs)

    def test_one_or_both_empty_with_preloaded_weapon_in_both_modes(self):
        for empty_slots, keys in [((0,), ["arrow_left"]), ((1,), ["arrow_right"]),
                                  ((0, 1), ["arrow_right", "arrow_left"])]:
            for inspect in (True, False):
                with self.subTest(empty=empty_slots, inspect=inspect):
                    self.live = empty(self.base, *empty_slots)
                    self.keys.clear()
                    if inspect:
                        rows = self.inspect()
                        self.assertIn("已切出", rows["槽位恢复"]["detail"])
                        for label, *_ in ROUTE_MATERIALS.values():
                            self.assertEqual(rows[label]["tone"], "success")
                    else:
                        self.restore()
                    self.assertEqual(self.keys, keys)
                    self.assertEqual(active_hands(self.live), ONE_HAND_EACH)

    def test_unlit_offhand_with_matching_icon_restores_grip_without_cycling(self):
        self.live = self.dual
        self.inspect()
        self.assertEqual(self.keys, ["f", "f"])
        self.assertEqual(active_hands(self.live), RIGHT_TWO_HANDED)
        self.keys.clear()
        self.restore(self.dual)
        self.assertEqual(self.keys, [])
        self.restore()
        self.assertEqual(self.keys, ["f"])

    def test_empty_slot_replaced_before_confirming_right_two_handed_grip(self):
        for index, key in enumerate(("arrow_left", "arrow_right")):
            self.live = empty(self.base, index)
            self.keys.clear()
            self.restore(self.dual)
            self.assertEqual(self.keys, [key, "f"])
            self.assertEqual(active_hands(self.live), RIGHT_TWO_HANDED)

    def test_lost_key_and_slow_first_update_are_not_confused(self):
        for late in (False, True):
            self.t = 0.
            self.keys.clear()
            self.live = empty(self.base, 1)

            def tap(key):
                self.keys.append(key)
                if len(self.keys) == 2:
                    self.live = self.base

            def frame():
                if late and self.t >= 1.0:
                    self.live = self.base
                return self.live

            self.game.tap.side_effect = tap
            self.game.frame.side_effect = frame
            self.restore()
            self.assertEqual(self.keys, ["arrow_right"] * (1 if late else 2))

    def test_unavailable_hands_continue_reporting_but_never_start_combat(self):
        self.game.tap.side_effect = self.keys.append
        for sides in ((0,), (1,), (0, 1)):
            self.live = empty(self.base, *sides)
            expected = [SLOTS[side][1] for side in reversed(sides) for _ in range(2)]
            self.keys.clear()
            rows = self.inspect(self.dual)
            self.assertEqual(self.keys, expected)
            self.assertEqual(rows["槽位恢复"]["tone"], "warning")
            self.assertEqual(rows["螺旋剑残骸"]["tone"], "success")
            self.assertIn("生锈硬币", rows)
            self.assertNotIn("F 键", str(rows))
            for name, *_ in ROUTE_MATERIALS.values():
                self.assertEqual(rows[name]["tone"], "warning")
                for side in sides:
                    self.assertIn(SLOTS[side][0], rows[name]["detail"])
            self.keys.clear()
            with self.assertRaisesRegex(WeaponUnavailable, "预装武器"):
                self.restore()
            self.assertEqual(self.keys, expected)

    def test_both_dark_require_independent_hud_evidence(self):
        self.vision.sees = lambda *_: False
        self.live = empty(self.base, 0, 1)
        self.restore()
        self.assertEqual(self.keys, ["arrow_right", "arrow_left"])
        self.keys.clear()
        self.live = field(31)
        self.assertIn("未确认", field_issue(self.live, self.vision))
        with self.assertRaises(RecoverableRouteStop):
            self.restore()
        self.assertFalse(self.keys)

    def test_probe_does_not_press_again_after_cancel_focus_loss_or_menu(self):
        for error in (RouteCancelled("F10"), GameFocusLost(), None):
            for inspect in (False, True):
                with self.subTest(error=error, inspect=inspect):
                    self.live = empty(self.base, 0)
                    self.keys.clear()
                    self.game.tap.side_effect = self.keys.append
                    self.vision.bonfire_menu = lambda _: bool(self.keys and error is None)

                    def frame():
                        if self.keys and error is not None:
                            raise error
                        return self.live

                    self.game.frame.side_effect = frame
                    with self.assertRaises(type(error) if error else RecoverableRouteStop):
                        (self.inspect if inspect else self.restore)()
                    self.assertEqual(self.keys, ["arrow_left"])

    def test_wrong_landing_or_manual_route_never_probes_weapons(self):
        self.live = empty(self.base, 0)
        with self.assertRaises(RecoverableRouteStop):
            self.restore(landing=lambda _: False)
        self.restore(auto_loadout=False)
        self.assertEqual(self.keys, [])

    def test_both_modes_can_cross_an_empty_slot_but_only_select_an_active_target(self):
        for side, key in enumerate(("arrow_left", "arrow_right")):
            for inspect in (True, False):
                with self.subTest(side=side, inspect=inspect):
                    original = self.base.copy()
                    x = 105 if side == 0 else 354
                    original[770:890, x:x + 100] = 60
                    self.live = original
                    self.keys.clear()
                    order = iter([empty(original, side), self.base, original])

                    def advance(button):
                        self.keys.append(button)
                        self.live = next(order)

                    self.game.tap.side_effect = advance
                    if inspect:
                        rows = self.inspect()
                        self.assertIs(self.live, original)
                        self.assertEqual(rows["约定之证"]["tone"], "success")
                        self.assertEqual(self.keys, [key] * 3)
                    else:
                        self.restore()
                        self.assertIs(self.live, self.base)
                        self.assertEqual(self.keys, [key] * 2)

    def test_a_transient_unlit_bar_does_not_create_a_phantom_two_handed_grip(self):
        self.live = empty(self.base, 0)
        self.game.frame.side_effect = lambda: self.base
        result = self.inspect()
        self.assertEqual(result["槽位恢复"]["tone"], "success")
        self.assertFalse(self.keys)
