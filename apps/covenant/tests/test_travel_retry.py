import unittest
from unittest.mock import Mock, call, patch
from types import SimpleNamespace
import cv2 as cv
import numpy as np

from concord_route import GameFocusLost, RouteStop, RouteCancelled
from travel_route import (TravelLeg, TravelStep, menu_reference, menu_matches,
                          follow_leg, select_destination, advance_bonfire_menu, confirm_destination,
                          bonfire_option_matches, BONFIRE_HIGHLIGHTS, DESTINATION_HIGHLIGHT)
from game_frames import WindowFrameSource
from recovery_loop import Recovery

def menu(name, y=583, preview=1010, region=460):
    f=np.zeros((1080,1920,3),np.uint8)
    f[65:100,370:405]=170
    f[150:178,region:region+40]=160
    f[y-5:y+6,500:760]=(14,80,183)
    cv.putText(f,name,(468,y-3),cv.FONT_HERSHEY_SIMPLEX,.8,(215,215,215),1,cv.LINE_AA)
    f[440:590,preview:preview+150]=145
    return f

class ScrollAndApproachTests(unittest.TestCase):
    def setUp(self):
        self.vision=SimpleNamespace(cv=cv,np=np)
        self.target_frame=menu("Bonfire A")
        self.target=menu_reference(self.target_frame,bonfire=False,vision=self.vision)

    def test_same_name_preview_shifted_row_not_rejected(self):
        self.assertTrue(menu_matches(self.target,menu("Bonfire A",y=633),self.vision))
        self.assertFalse(menu_matches(self.target,menu("Bonfire B",y=633),self.vision))
        self.assertFalse(menu_matches(self.target,menu("Bonfire B"),self.vision))
        self.assertFalse(menu_matches(self.target,menu("Bonfire A",preview=1150),self.vision))

    def test_scroll_changes_content_at_same_y_and_dropped_key_recovers(self):
        for dropped in (False,True):
            with self.subTest(dropped=dropped):
                a,b,c=menu("Far site",preview=1090),menu("Middle site",preview=1150),menu("Bonfire A",y=633)
                game=Mock(); recovery=Mock(game=game,vision=self.vision)
                live=a; taps=0
                def tap(key):
                    nonlocal live,taps
                    self.assertEqual(key,"up")
                    taps+=1
                    if dropped and taps==1: return
                    live=b if live is a else c
                game.frame.side_effect=lambda:live
                game.tap.side_effect=tap
                recovery.observe.side_effect=lambda check,timeout,**kw: live if check(live) else None
                _,matches=select_destination(self.target,recovery,Mock())
                self.assertTrue(matches(live))
                self.assertEqual(taps,3 if dropped else 2)

    def test_delayed_short_approach_recovers_without_unconfirmed_e(self):
        start,prompt,finish=object(),object(),object()
        for scenario in ("delayed","missing","cancel","unsafe"):
            with self.subTest(scenario=scenario):
                game=Mock(); recovery=Mock(game=game)
                leg=TravelLeg("test",start,finish,(TravelStep("w",.252,start,approach=True),TravelStep("e",.1,prompt)))
                unsafe=object()
                recovery.vision.field_hud.side_effect=lambda f:f is not unsafe
                recovery.vision.bonfire_menu.return_value=False
                recovery.vision.sees.side_effect=lambda f,n:f is prompt
                move_time=0; holding=False; live=start
                def key(k,down):
                    nonlocal holding
                    self.assertEqual(k,"w")
                    holding=down
                game.key.side_effect=key
                game.frame.side_effect=lambda:live
                def observe(check,seconds,**kw):
                    nonlocal move_time,live
                    if holding:
                        if scenario=="cancel" and move_time>0: raise RouteCancelled("F10")
                        move_time+=seconds
                        if scenario=="delayed" and move_time>=.55: live=prompt
                        elif scenario=="unsafe": live=unsafe
                    elif game.tap.called: live=finish
                    return live if check(live) else None
                recovery.observe.side_effect=observe
                if scenario=="delayed":
                    self.assertIs(follow_leg(leg,lambda f:f is finish,recovery,Mock(),departure_confirmed=True),finish)
                    game.tap.assert_called_once_with("e")
                else:
                    with self.assertRaises(RouteStop):
                        follow_leg(leg,lambda f:f is finish,recovery,Mock(),departure_confirmed=True)
                    game.tap.assert_not_called()
                self.assertFalse(holding)
                self.assertLessEqual(move_time,.71)
                if scenario=="unsafe": self.assertEqual(game.key.call_count,2)


    def test_menu_transition_retries_only_if_original_state_is_unchanged(self):
        original, selected, unknown = object(), object(), object()
        for scenario, expected_taps in (("normal",1),("dropped",2),("stuck",2),("changed",1),("cancel",1),("focus",1)):
            with self.subTest(scenario=scenario):
                game=Mock(); recovery=Mock(game=game)
                live=original
                def tap(key):
                    nonlocal live
                    if scenario=="normal" or (scenario=="dropped" and game.tap.call_count==2):
                        live=selected
                    elif scenario=="changed":
                        live=unknown
                game.tap.side_effect=tap
                game.frame.side_effect=lambda:live
                def observe(check,seconds,**kw):
                    if scenario=="cancel": raise RouteCancelled("F10")
                    if scenario=="focus": raise RouteStop("lost focus")
                    return live if check(live) else None
                recovery.observe.side_effect=observe
                args=("test",lambda f:f is original,lambda f:f is selected,recovery,Mock())
                if scenario in ("normal","dropped"):
                    advance_bonfire_menu(*args)
                else:
                    with self.assertRaises(RouteStop):
                        advance_bonfire_menu(*args)
                self.assertEqual(game.tap.call_args_list,[call("e")]*expected_taps)

    def test_late_menu_changes_accept_two_fresh_frames_without_repeating_e(self):
        original, changing, ready = object(), object(), object()
        for phase in ("open", "exit"):
            for case in ("fast", "late", "cached", "wrong", "too_late", "cancel", "focus"):
                with self.subTest(phase=phase, case=case):
                    screen = WindowFrameSource.__new__(WindowFrameSource)
                    game = Mock(screen=screen)
                    clock = Mock()
                    now, pressed = 0., None
                    clock.monotonic.side_effect = lambda: now
                    clock.perf_counter_ns.side_effect = lambda: int(now * 1e9)
                    recovery = Recovery(game, None, Mock(), Mock())
                    recovery.vision.return_loading.side_effect = lambda f: f is ready

                    def wait(seconds):
                        nonlocal now
                        now += seconds

                    def tap(key):
                        nonlocal pressed
                        self.assertIsNone(pressed, "an ambiguous transition must not repeat E")
                        pressed = now

                    def frame():
                        screen.last_grab_ns = int(now * 1e9)
                        if pressed is None:
                            return original
                        elapsed = now - pressed
                        if elapsed >= 2.6:
                            if case == "cancel":
                                raise RouteCancelled("F10")
                            if case == "focus":
                                raise GameFocusLost()
                        delay = {"fast": .1, "too_late": 3.7}.get(case, 2.7)
                        if elapsed < delay or case == "wrong":
                            return changing
                        if case == "cached":
                            screen.last_grab_ns = int((pressed + delay) * 1e9)
                        return ready

                    game.tap.side_effect, game.wait.side_effect, game.frame.side_effect = tap, wait, frame
                    log = Mock()
                    with patch("game_frames.time", clock), patch("travel_route.select_destination", return_value=(
                            lambda f: f is not ready, lambda f: f is original)):
                        def transition():
                            if phase == "open":
                                return advance_bonfire_menu("test", lambda f: f is original,
                                                            lambda f: f is ready, recovery, log)
                            return confirm_destination("test", object(), recovery, log)

                        if case in ("fast", "late"):
                            result = transition()
                            if phase == "exit":
                                self.assertTrue(result)
                            self.assertLess(now - pressed, .5 if case == "fast" else 3.5)
                        else:
                            error = {"cancel": RouteCancelled, "focus": GameFocusLost}.get(case, RouteStop)
                            with self.assertRaises(error):
                                transition()
                            self.assertLessEqual(now - pressed, 3.51)
                    game.tap.assert_called_once_with("e")

    def test_destination_missing_or_wrong_region_cannot_confirm(self):
        for scenario in ("missing","region_changed","cancel","focus"):
            with self.subTest(scenario=scenario):
                wrong=menu("Far site",preview=1150)
                other_region=menu("Bonfire A",region=560)
                game=Mock(); recovery=Mock(game=game,vision=self.vision)
                live=wrong
                def tap(key):
                    nonlocal live
                    if scenario=="region_changed":
                        live=other_region
                game.frame.side_effect=lambda:live
                game.tap.side_effect=tap
                def observe(check,timeout,**kw):
                    if game.tap.called and scenario=="cancel": raise RouteCancelled("F10")
                    if game.tap.called and scenario=="focus": raise RouteStop("lost focus")
                    return live if check(live) else None
                recovery.observe.side_effect=observe
                log=Mock()
                with self.assertRaises(RouteStop):
                    select_destination(self.target,recovery,log)
                self.assertNotIn(call("e"),game.tap.call_args_list)
                self.assertLessEqual(game.tap.call_count,4)
                if scenario in ("missing","region_changed"):
                    self.assertTrue(any(len(c.args)>1 for c in log.call_args_list))

    def test_existing_prompt_skips_walk(self):
        prompt,finish=object(),object()
        game=Mock(); recovery=Mock(game=game)
        recovery.vision.field_hud.return_value=True
        recovery.vision.bonfire_menu.return_value=False
        recovery.vision.sees.side_effect=lambda f,n:f is prompt
        leg=TravelLeg("test",prompt,finish,(TravelStep("w",.252,prompt,approach=True),TravelStep("e",.1,prompt)))
        recovery.observe.side_effect=lambda check,timeout,**kw: (finish if game.tap.called else prompt) if check(finish if game.tap.called else prompt) else None
        self.assertIs(follow_leg(leg,lambda f:f is finish,recovery,Mock(),departure_confirmed=True),finish)
        game.key.assert_not_called()
        game.tap.assert_called_once_with("e")

    def test_cached_pre_action_frames_do_not_count_as_stable(self):
        screen=WindowFrameSource.__new__(WindowFrameSource)
        game=Mock(); game.screen=screen
        recovery=Recovery(game,None,None,Mock())
        target,wrong=object(),object()
        for samples,expected in (
            ([(9,target),(11,target),(11,target),(11,target)],None),
            ([(9,target),(11,target),(11,target),(12,target),(13,target)],target),
            ([(11,target),(12,wrong),(13,target),(14,target)],None),
        ):
            with self.subTest(samples=samples):
                frames = iter(samples)
                def grab():
                    screen.last_grab_ns, image = next(frames, samples[-1])
                    return image
                game.frame.side_effect=grab
                with patch("game_frames.time.perf_counter_ns",return_value=10), \
                     patch("game_frames.time.monotonic",return_value=0) as clock:
                    game.wait.side_effect=lambda secs:setattr(clock,"return_value",clock.return_value+secs)
                    self.assertIs(recovery.observe(lambda f:f is target,1),expected)

    def test_bonfire_travel_option_requires_correct_layout_icon_and_selection(self):
        rng=np.random.default_rng(12)
        for box, icon in zip(BONFIRE_HIGHLIGHTS,((173,126,233,187),(72,58,133,119))):
            with self.subTest(box=box):
                left,top,right,bottom=box
                x1,y1,x2,y2=icon
                f=np.zeros((1080,1920,3),np.uint8)
                f[y1:y2,x1:x2]=rng.integers(5,220,(y2-y1,x2-x1,3),dtype=np.uint8)
                y=top+15
                f[y-5:y+6,left+30:right-30]=(14,80,183)
                cv.putText(f,"Travel",(left+80,y-3),cv.FONT_HERSHEY_SIMPLEX,.6,(220,220,220),1)
                cue=menu_reference(f,bonfire=True,vision=self.vision)
                self.assertEqual(cue.highlight,box)
                self.assertTrue(bonfire_option_matches(cue,f,self.vision))
                wrong=f.copy(); wrong[y1:y2,x1:x2]=0
                self.assertFalse(bonfire_option_matches(cue,wrong,self.vision))
                wrong=f.copy(); wrong[y-10:y+10,left:right]=0
                self.assertFalse(bonfire_option_matches(cue,wrong,self.vision))
