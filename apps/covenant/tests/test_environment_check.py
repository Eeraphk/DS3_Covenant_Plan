"""Loadout checks with synthetic frames and no real game input."""

from collections import deque
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2 as cv
import numpy as np

from concord_route import RouteStop
from environment_check import field_issue, scan_loadout, scan_slot
from material_routes import ONE_HAND_EACH, RIGHT_TWO_HANDED, ROUTE_MATERIALS
from recovery_loop import SLOTS


class EnvironmentCheckTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(7)
        self.icon_a, self.icon_b, self.icon_c = rng.integers(0, 256, (3, 8, 8), dtype=np.uint8)

    def test_different_hud_theme_still_accepts_visible_weapon_bar(self):
        frame = np.full((1080, 1920, 3), 24, dtype=np.uint8)
        frame[76:80, 196:220] = (0, 0, 100)
        frame[908, 359:448] = (0, 0, 100)
        vision = Mock(cv=cv, np=np, bonfire_menu=Mock(return_value=False),
                      sees=Mock(return_value=False), field_hud=Mock(return_value=False))
        with patch("environment_check.pickup_popup", return_value=False):
            self.assertEqual(field_issue(frame, vision), "")
            vision.bonfire_menu.return_value = True
            self.assertIn("关闭", field_issue(frame, vision))

    def test_slot_scan_visits_past_a_duplicate_and_restores_initial_icon(self):
        order = deque([self.icon_a, self.icon_b, self.icon_a, self.icon_c])
        game = Mock(tap=lambda _key: order.rotate(-1))
        recovery = SimpleNamespace(game=game, vision=SimpleNamespace(cv=cv),
                                   observe=lambda *_args, **_kwargs: order[0])
        seen = []

        def visit(_frame, icon):
            seen.append(icon)
            return icon is self.icon_c

        with patch("environment_check.material_slot_image", side_effect=lambda image, *_args: image):
            frame, unresponsive = scan_slot(order[0], ("法术", "up", 5), recovery, lambda _: True, visit)
        self.assertFalse(unresponsive)
        self.assertIs(frame, self.icon_a)
        self.assertIs(seen[-1], self.icon_c)
        self.assertEqual(game.wait.call_count, 4)
        game.wait.assert_called_with(.45)

    def test_slot_scan_never_switches_when_current_slot_already_satisfies_the_check(self):
        game = Mock()
        recovery = SimpleNamespace(game=game, vision=SimpleNamespace(cv=cv), observe=Mock(return_value=self.icon_a))
        with patch("environment_check.material_slot_image", return_value=self.icon_a):
            frame, unresponsive = scan_slot(self.icon_a, ("左手装备", "arrow_left", 3),
                                            recovery, lambda _: True, Mock(return_value=True))
        game.tap.assert_not_called()
        self.assertIs(frame, self.icon_a)
        self.assertFalse(unresponsive)

    def test_slot_scan_sends_no_input_from_an_unsafe_frame(self):
        game = Mock()
        recovery = SimpleNamespace(game=game, vision=SimpleNamespace(cv=cv), observe=Mock())
        with patch("environment_check.material_slot_image", return_value=self.icon_a):
            with self.assertRaises(RouteStop):
                scan_slot(None, ("快捷道具", "down", 10), recovery, lambda _: False, Mock(return_value=False))
        game.tap.assert_not_called()

    def test_missing_coin_ends_on_first_return_without_declaring_a_slot_missing(self):
        for icons, expected in (([self.icon_a], 2), ([self.icon_a, self.icon_b, self.icon_c], 3)):
            with self.subTest(slots=len(icons)):
                bar = deque(icons)
                game = Mock()
                game.tap.side_effect = lambda _key: bar.rotate(-1)
                vision = Mock(cv=cv, sees=lambda image, name: name == "return_item" and image is self.icon_a)
                recovery = Mock(game=game, vision=vision, coin_matches=Mock(return_value=False))
                recovery.observe.side_effect = lambda *_a, **_kw: bar[0]
                rows = []
                with (
                    patch("environment_check.Recovery", return_value=recovery),
                    patch("environment_check.field_issue", return_value=""),
                    patch("environment_check.material_slot_image", side_effect=lambda image, *_: image),
                ):
                    scan_loadout(game, vision, bar[0], {}, {}, "coin.png", Mock(), rows)
                self.assertIs(bar[0], self.icon_a)
                self.assertEqual(game.tap.call_count, expected)
                coin = next(row for row in rows if row["name"] == "生锈硬币")
                self.assertEqual(coin["tone"], "warning")
                self.assertIn("未确认", coin["detail"])
                self.assertNotIn("预装", coin["detail"])
                self.assertNotIn("0", coin["detail"])

    def test_quick_search_tolerates_one_unchanged_press_and_verifies_the_restored_icon(self):
        order = iter([self.icon_a, self.icon_a, self.icon_b, self.icon_c, self.icon_a])
        game = Mock()
        recovery = SimpleNamespace(game=game, vision=SimpleNamespace(cv=cv),
                                   observe=lambda *_args, **_kwargs: next(order))
        with patch("environment_check.material_slot_image", side_effect=lambda image, *_: image):
            frame, unchanged = scan_slot(self.icon_a, ("快捷道具", "down", 10), recovery, lambda _: True,
                                         lambda _image, icon: icon is self.icon_b)
        self.assertFalse(unchanged)
        self.assertIs(frame, self.icon_a)
        self.assertEqual(game.tap.call_count, 4)

    def test_quick_item_search_stops_when_return_item_and_configured_coin_are_found(self):
        slots = {name: self.icon_a for name, _, _ in SLOTS}
        targets = {key: (ONE_HAND_EACH, slots) for key in ROUTE_MATERIALS}
        targets["concord"] = (ONE_HAND_EACH, {**slots, "快捷道具": None})
        vision = Mock(cv=cv, np=np, sees=lambda frame, name: frame == "return" and name == "return_item")
        recovery = Mock(load_coin=Mock(return_value=self.icon_b),
                        coin_matches=lambda _reference, image: image == "coin",
                        empty_coin_slot=Mock(return_value=True))

        def scan(frame, slot, _recovery, _ready, visit):
            if slot[0] == "快捷道具":
                self.assertFalse(visit("return", self.icon_b))
                self.assertFalse(visit("other", self.icon_a))
                self.assertTrue(visit("coin", self.icon_b))
            else:
                self.assertTrue(visit(frame, self.icon_a))
            return frame, False

        with (
            patch("environment_check.Recovery", return_value=recovery),
            patch("environment_check.field_issue", return_value=""),
            patch("environment_check.active_hands", return_value=ONE_HAND_EACH),
            patch("environment_check.material_slot_image", return_value=self.icon_a),
            patch("environment_check.scan_slot", side_effect=scan),
        ):
            rows = []
            scan_loadout(Mock(), vision, None, targets, {}, "coin.png", Mock(), rows)

        coin = next(row for row in rows if row["name"] == "生锈硬币")
        self.assertIn("数量显示为 0", coin["detail"])
        self.assertIn("已装备", coin["detail"])
        self.assertEqual(next(row for row in rows if row["name"] == "约定之证")["tone"], "success")

    def test_report_matches_each_route_against_reached_slots(self):
        expected = {name: self.icon_a for name, _, _ in SLOTS}
        targets = {
            "concord": (ONE_HAND_EACH, expected),
            "sunlight": (RIGHT_TWO_HANDED, {**expected, "右手装备": self.icon_b}),
            "dregs": (ONE_HAND_EACH, {**expected, "法术": self.icon_c}),
        }
        issues = {key: "缺参考录像" for key in ROUTE_MATERIALS if key not in targets}
        vision = Mock(cv=cv, np=np, sees=lambda frame, name: frame == "return_item" and name == "return_item")
        game, rows = Mock(), []

        def scan(frame, slot, _recovery, _ready, visit):
            name = slot[0]
            visit("return_item" if name == "快捷道具" else "initial", self.icon_a)
            if name == "右手装备":
                visit("second_weapon", self.icon_b)
            return frame, False

        with (
            patch("environment_check.scan_slot", side_effect=scan),
            patch("environment_check.field_issue", return_value=""),
            patch("environment_check.active_hands", side_effect=lambda frame: frame),
            patch("environment_check.ensure_environment_grip", side_effect=[RIGHT_TWO_HANDED, ONE_HAND_EACH]),
        ):
            scan_loadout(game, vision, ONE_HAND_EACH, targets, issues, None, Mock(), rows)

        by_name = {row["name"]: row for row in rows}
        self.assertEqual(by_name["约定之证"]["tone"], "success")
        self.assertEqual(by_name["太阳徽章"]["tone"], "success")
        self.assertIn("法术", by_name["人心沉淀物"]["detail"])
        self.assertIn("缺参考录像", by_name["枷锁脊椎骨"]["detail"])
        self.assertEqual(by_name["螺旋剑残骸"]["tone"], "success")

    def test_manual_only_scans_shared_quick_items_without_touching_weapon_or_spell_slots(self):
        vision = Mock(cv=cv, np=np, sees=lambda frame, name: name == "return_item")
        recovery = Mock()
        recovery.load_coin.return_value = None
        rows = []
        def scan(frame, slot, _recovery, ready, visit):
            self.assertEqual(slot[0], "快捷道具")
            self.assertTrue(ready(frame))
            self.assertTrue(visit(frame, self.icon_a))
            return frame, False

        with (
            patch("environment_check.Recovery", return_value=recovery),
            patch("environment_check.field_issue", return_value="") as field,
            patch("environment_check.active_hands", side_effect=AssertionError),
            patch("environment_check.ensure_environment_grip", side_effect=AssertionError),
            patch("environment_check.scan_slot", side_effect=scan) as spy,
        ):
            scan_loadout(Mock(), vision, "start", {}, {}, None, Mock(), rows)
        spy.assert_called_once()
        self.assertTrue(all(call.kwargs["check_hands"] is False for call in field.call_args_list))
        self.assertEqual(next(row["tone"] for row in rows if row["name"] == "螺旋剑残骸"), "success")

    def test_shared_spell_searches_only_if_needed_and_restores_original(self):
        slots = {name: self.icon_a for name, _, _ in SLOTS}
        targets = {key: (ONE_HAND_EACH, slots) for key in ROUTE_MATERIALS}
        vision = Mock(cv=cv, np=np, sees=lambda _, name: name == "return_item")
        a, b, c = self.icon_a, self.icon_b, self.icon_c
        for spells, taps, tone in (([a], 0, "success"), ([a,b,c], 0, "success"),
                                   ([b,c,a], 3, "success"), ([b], 2, "warning"),
                                   ([b,c], 4, "warning")):
            order = deque(spells)
            game = Mock()
            game.tap.side_effect = lambda _: order.rotate(-1)
            def stable(_recovery, name, _ready, **_kw):
                return order[0], order[0] if name == "法术" else a
            with (
                self.subTest(taps=taps, tone=tone),
                patch("environment_check.field_issue", return_value=""),
                patch("environment_check.active_hands", return_value=ONE_HAND_EACH),
                patch("environment_check.material_slot_image", side_effect=lambda *_: order[0]),
                patch("environment_check.wait_stable_slot", side_effect=stable),
            ):
                rows = []
                scan_loadout(game, vision, order[0], targets, {}, None, Mock(), rows)
                self.assertIs(order[0], spells[0])
                self.assertEqual([c.args[0] for c in game.tap.call_args_list], ["up"] * taps)
                by_name = {row["name"]: row for row in rows}
                for label, _, _ in ROUTE_MATERIALS.values():
                    self.assertEqual(by_name[label]["tone"], tone)
                    if tone == "warning":
                        self.assertIn("法术", by_name[label]["detail"])
