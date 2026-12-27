"""Regression tests for safe equipment-check retries; all game I/O is simulated."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock
import os
import unittest

import cv2 as cv
import numpy as np

from concord_route import RouteStop, GameFocusLost, GameWindowUnavailable
from environment_check import scan_slot, wait_stable_slot, environment_slot_matches, same_slot_icon, ensure_environment_grip, GripNotChanged, scan_loadout
from recovery_loop import Recovery, SLOTS
from material_routes import ROUTE_MATERIALS, ONE_HAND_EACH, RIGHT_TWO_HANDED, material_slot_matches
from game_frames import WindowFrameSource
from replay_route import image_score


class Clock:
    def __init__(self):
        self.t = 0.0
    def monotonic(self):
        return self.t
    def perf_counter_ns(self):
        return int(self.t * 1_000_000_000)


class GameMock:
    def __init__(self, clock, icons, *, initial_return=None, ignore_taps=0):
        self.clock = clock
        self.icons = icons
        self.initial_return = initial_return
        self.ignore_taps = ignore_taps
        self.current = 0
        self.taps = 0
        self.reads = 0
        self.screen = None
    def tap(self, _):
        self.taps += 1
        if self.taps > self.ignore_taps:
            self.current = (self.current + 1) % len(self.icons)
        self.wait(.1)
    def wait(self, seconds):
        self.clock.t += seconds
    def frame(self):
        self.reads += 1
        if self.current == 0 and self.taps and self.initial_return is not None:
            return self.initial_return
        return self.icons[self.current]


class EquipmentRetryTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(42)
        self.a, self.b, self.c = rng.integers(15, 200, (3, 64, 48), dtype=np.uint8)
    def run_check(self, game, visit):
        rec = Recovery.__new__(Recovery)
        rec.game = game
        rec.vision = SimpleNamespace(cv=cv)
        with (
            patch("recovery_loop.time.monotonic", side_effect=game.clock.monotonic),
            patch("environment_check.time.perf_counter_ns", side_effect=game.clock.perf_counter_ns),
            patch("environment_check.material_slot_image", side_effect=lambda frame, *_: frame),
        ):
            return scan_slot(game.icons[0], ("左手装备", "arrow_left", 3), rec, lambda _: True, visit)

    def test_actual_highlighted_same_weapon_restores(self):
        fixture = os.environ.get("DS3_LOCAL_HUD_FIXTURES")
        if not fixture:
            self.skipTest("Optional private local fixture, not distributed")
        a, lit, b = (cv.imdecode(np.frombuffer((Path(fixture) / (name + ".png")).read_bytes(), np.uint8), cv.IMREAD_GRAYSCALE)
                     for name in ("original", "highlighted", "different"))
        self.assertLess(image_score(a, lit, cv), .94)
        self.assertGreater(image_score(a[6:-6, 6:-6], lit[6:-6, 6:-6], cv), .98)
        self.assertLess(image_score(a, b, cv), .8)
        # Only the selection border varies. The old farm check rejected all
        # three cases even though inspection was able to restore this weapon.
        for delta in (10, 15, 20):
            brighter = lit.copy()
            for border in (np.s_[:4, :], np.s_[4:, :4]):
                brighter[border] = cv.add(brighter[border], delta)
            self.assertLess(image_score(a, brighter, cv), .90)
            for hand in ("左手装备", "右手装备"):
                self.assertTrue(environment_slot_matches(hand, a, brighter, cv))
                self.assertTrue(material_slot_matches(hand, a, brighter, cv))
                self.assertFalse(material_slot_matches(hand, a, b, cv))
            for name in ("快捷道具", "法术"):
                self.assertFalse(material_slot_matches(name, a, brighter, cv))
        game = GameMock(Clock(), [a, b], initial_return=lit)
        self.run_check(game, lambda *_: False)
        self.assertEqual(game.current, 0)

    def test_retry_when_first_full_scan_did_not_reach_required_weapon(self):
        game = GameMock(Clock(), [self.a, self.b], ignore_taps=3)
        seen = []
        def visit(_, icon):
            seen.append(icon)
            return np.array_equal(icon, self.b)
        self.run_check(game, visit)
        self.assertTrue(any(np.array_equal(icon, self.b) for icon in seen))
        self.assertEqual(game.current, 0)
        self.assertGreaterEqual(game.taps, 5)
        self.assertLessEqual(game.taps, 18)

    def test_real_distinct_weapon_cannot_pass_highlight_fallback(self):
        self.assertFalse(environment_slot_matches("左手装备", self.a, self.b, cv))
        self.assertFalse(same_slot_icon("左手装备", self.a, self.b, cv, .94))
        self.assertTrue(environment_slot_matches("左手装备", self.a, self.a, cv))
        fixture = os.environ.get("DS3_LOCAL_HUD_FIXTURES")
        if fixture:
            a, lit, b = (cv.imdecode(np.frombuffer((Path(fixture) / (name + ".png")).read_bytes(), np.uint8), cv.IMREAD_GRAYSCALE)
                         for name in ("original", "highlighted", "different"))
            self.assertTrue(environment_slot_matches("左手装备", a, lit, cv))
            self.assertFalse(environment_slot_matches("左手装备", a, b, cv))
            self.assertFalse(same_slot_icon("左手装备", a, b, cv, .94))

    def test_three_fresh_timestamped_frames_required(self):
        clock = Clock()
        game = GameMock(clock, [self.a, self.b])
        screen = WindowFrameSource.__new__(WindowFrameSource)
        screen.last_grab_ns = None
        game.screen = screen
        samples = iter([(1,self.a),(1,self.a),(2,self.b),(2,self.b),(3,self.b),(4,self.b)])
        def frame():
            game.reads += 1
            stamp, icon = next(samples)
            screen.last_grab_ns = stamp
            return icon
        game.frame = frame
        rec = Recovery.__new__(Recovery)
        rec.game = game
        rec.vision = SimpleNamespace(cv=cv)
        with (
            patch("recovery_loop.time.monotonic", side_effect=clock.monotonic),
            patch("environment_check.time.perf_counter_ns", side_effect=clock.perf_counter_ns),
            patch("environment_check.material_slot_image", side_effect=lambda image,*_:image),
        ):
            _, icon = wait_stable_slot(rec, "左手装备", lambda _:True, after_ns=0)
        self.assertTrue(np.array_equal(icon, self.b))
        self.assertEqual(game.reads, 6)
        self.assertEqual(game.taps, 0)

    def test_delayed_ready_does_not_repeat_key_before_fresh_read(self):
        class LateGame(GameMock):
            def frame(self):
                self.reads += 1
                if self.taps and self.clock.t < 1.0:
                    return self.icons[0]
                return self.icons[self.current]
        game = LateGame(Clock(), [self.a,self.b])
        seen=[]
        self.run_check(game, lambda _, icon: seen.append(icon) or np.array_equal(icon,self.b))
        self.assertTrue(any(np.array_equal(icon,self.b) for icon in seen))
        self.assertEqual(game.current,0)
        self.assertEqual(game.taps,2)

    def test_wrong_weapon_remains_missing_after_two_bounded_searches(self):
        game=GameMock(Clock(),[self.a,self.b])
        seen=[]
        self.run_check(game,lambda _,icon: seen.append(icon) or np.array_equal(icon,self.c))
        self.assertFalse(any(np.array_equal(icon,self.c) for icon in seen))
        self.assertEqual(game.current,0)
        self.assertEqual(game.taps,8)

    def test_cannot_restore_is_bounded_and_does_not_claim_success(self):
        class LostInitial(GameMock):
            def tap(self,_):
                self.taps+=1
                self.current=1 if self.current !=1 else 2
                self.wait(.1)
        game=LostInitial(Clock(),[self.a,self.b,self.c])
        with self.assertRaisesRegex(RouteStop,"未确认已切回原来的左手装备"):
            self.run_check(game,lambda *_:False)
        self.assertEqual(game.taps,9)

    def test_unstable_capture_times_out_without_sending_input(self):
        class Unstable(GameMock):
            def frame(self):
                self.reads+=1
                return self.icons[self.reads%2]
        game=Unstable(Clock(),[self.a,self.b])
        with self.assertRaisesRegex(RouteStop,"仍未确认装备栏稳定"):
            self.run_check(game,lambda *_:False)
        self.assertEqual(game.taps,0)

    def test_grip_first_tap_missed_then_retry(self):
        game=GameMock(Clock(),[ONE_HAND_EACH,RIGHT_TWO_HANDED],ignore_taps=1)
        rec=Recovery.__new__(Recovery);rec.game=game;rec.vision=SimpleNamespace(cv=cv)
        with (
            patch("recovery_loop.time.monotonic",side_effect=game.clock.monotonic),
            patch("environment_check.time.perf_counter_ns",side_effect=game.clock.perf_counter_ns),
            patch("environment_check.active_hands",side_effect=lambda x:x),
        ):
            result=ensure_environment_grip(rec,ONE_HAND_EACH,lambda _:True,RIGHT_TWO_HANDED)
        self.assertEqual(result,RIGHT_TWO_HANDED)
        self.assertEqual(game.taps,2)

    def test_grip_does_not_retoggle_after_delayed_display(self):
        class LateGrip(GameMock):
            def frame(self):
                if self.taps and self.clock.t < 1.0:
                    return ONE_HAND_EACH
                return self.icons[self.current]
        game=LateGrip(Clock(),[ONE_HAND_EACH,RIGHT_TWO_HANDED])
        rec=Recovery.__new__(Recovery);rec.game=game;rec.vision=SimpleNamespace(cv=cv)
        with (
            patch("recovery_loop.time.monotonic",side_effect=game.clock.monotonic),
            patch("environment_check.time.perf_counter_ns",side_effect=game.clock.perf_counter_ns),
            patch("environment_check.active_hands",side_effect=lambda x:x),
        ):
            result=ensure_environment_grip(rec,ONE_HAND_EACH,lambda _:True,RIGHT_TWO_HANDED)
        self.assertEqual(result,RIGHT_TWO_HANDED)
        self.assertEqual(game.taps,1)

    def test_grip_focus_loss_never_retries_input(self):
        class FocusLoss(GameMock):
            def frame(self):
                if self.taps:
                    raise GameFocusLost()
                return self.icons[self.current]
        game=FocusLoss(Clock(),[ONE_HAND_EACH,RIGHT_TWO_HANDED])
        rec=Recovery.__new__(Recovery);rec.game=game;rec.vision=SimpleNamespace(cv=cv)
        with (
            patch("recovery_loop.time.monotonic",side_effect=game.clock.monotonic),
            patch("environment_check.time.perf_counter_ns",side_effect=game.clock.perf_counter_ns),
            patch("environment_check.active_hands",side_effect=lambda x:x),
        ):
            with self.assertRaises(GameFocusLost):
                ensure_environment_grip(rec,ONE_HAND_EACH,lambda _:True,RIGHT_TWO_HANDED)
        self.assertEqual(game.taps,1)

    def test_full_loadout_check_valid_and_missing_route(self):
        """All six routes, real scan/restore logic and a dropped first traversal."""
        a,b,c=self.a,self.b,self.c
        for missing in (False,True):
            slots={"左手装备":[a,b],"右手装备":[a,b,c],"法术":[b,c,a] if missing else [a],"快捷道具":[a,b]}
            if missing:
                slots["右手装备"]=[a,b]
            class FullGame:
                screen=None
                def __init__(self):
                    self.clock=Clock()
                    self.pos={name:0 for name in slots};self.hand=ONE_HAND_EACH
                    self.count={name:0 for name in slots};self.total=0
                def wait(self,sec):self.clock.t+=sec
                def tap(self,key):
                    self.total+=1
                    if key=="f":
                        self.hand=RIGHT_TWO_HANDED if self.hand==ONE_HAND_EACH else ONE_HAND_EACH
                    else:
                        name=next(name for name,k,_ in SLOTS if k==key)
                        self.count[name]+=1
                        if name!="左手装备" or self.count[name]>3:
                            self.pos[name]=(self.pos[name]+1)%len(slots[name])
                    self.wait(.1)
                def frame(self):
                    return SimpleNamespace(hand=self.hand,icons={name:items[self.pos[name]] for name,items in slots.items()},
                                           return_item=self.pos["快捷道具"]==0,coin=self.pos["快捷道具"]==1)
            game=FullGame()
            vision=Mock(cv=cv,np=np,sees=lambda frame,name:name=="return_item" and frame.return_item)
            rec=Recovery.__new__(Recovery);rec.game=game;rec.vision=vision
            rec.load_coin=Mock(return_value=b)
            rec.coin_matches=lambda _,frame:frame.coin
            rec.empty_coin_slot=lambda frame:False
            rec.coin_quantity=lambda frame:np.ones((5,5),dtype=np.uint8)
            targets={}
            for i,key in enumerate(ROUTE_MATERIALS):
                targets[key]=(RIGHT_TWO_HANDED if i%2 else ONE_HAND_EACH,
                              {"左手装备":a if i%2 else b,"右手装备":[a,b,c][i%3],"法术":a,"快捷道具":None})
            rows=[]
            with (
                patch("recovery_loop.time.monotonic",side_effect=game.clock.monotonic),
                patch("environment_check.time.perf_counter_ns",side_effect=game.clock.perf_counter_ns),
                patch("environment_check.Recovery",return_value=rec),
                patch("environment_check.field_issue",return_value=""),
                patch("environment_check.active_hands",side_effect=lambda frame:frame.hand),
                patch("environment_check.material_slot_image",side_effect=lambda frame,name,_:frame.icons[name]),
            ):
                scan_loadout(game,vision,game.frame(),targets,{}, "coin.png",Mock(),rows)
            by_name={row["name"]:row for row in rows}
            self.assertEqual(by_name["槽位恢复"]["tone"],"success")
            self.assertTrue(all(i==0 for i in game.pos.values()))
            self.assertEqual(game.hand,ONE_HAND_EACH)
            for i,key in enumerate(ROUTE_MATERIALS):
                self.assertEqual(by_name[ROUTE_MATERIALS[key][0]]["tone"],"warning" if missing and i%3==2 else "success")
            self.assertGreater(game.count["左手装备"],3)
            self.assertEqual(game.count["法术"], 3 if missing else 0)

    def test_temporary_stale_capture_is_passively_retried(self):
        class OneStale(GameMock):
            def frame(self):
                if self.reads==0:
                    self.reads+=1
                    raise GameWindowUnavailable("游戏窗口画面暂未更新。")
                return super().frame()
        game=OneStale(Clock(),[self.a,self.b])
        self.run_check(game,lambda _,icon:np.array_equal(icon,self.a))
        self.assertEqual(game.taps,0)
        self.assertGreaterEqual(game.reads,4)

    def test_initial_window_geometry_change_is_not_retried(self):
        class BadGeometry(GameMock):
            def frame(self):
                raise GameWindowUnavailable("魂3窗口位置、尺寸或 DPI 发生变化，或无法确认窗口")
        game=BadGeometry(Clock(),[self.a,self.b])
        with self.assertRaises(GameWindowUnavailable):
            self.run_check(game,lambda *_:False)
        self.assertEqual(game.taps,0)

    def test_neutral_edge_highlight_fallback_and_other_icon(self):
        # Keep the core identical but perturb only border brightness.
        a=np.full((64,48),35,dtype=np.uint8)
        a[6:-6,6:-6]=self.a[6:-6,6:-6]
        lit=a.copy()
        lit[:4,:]=100
        lit[:,:4]=100
        self.assertTrue(same_slot_icon("左手装备",a,lit,cv,.94))
        self.assertFalse(same_slot_icon("左手装备",a,self.b,cv,.94))
