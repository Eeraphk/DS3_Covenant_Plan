from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from battle_recording import BATTLE_FRAMES, CompactBattle, battle_kill_frames, open_battle_recording
from capture import MATERIAL_CLIP_SECONDS, SessionFiles, WindowInfo
from concord_route import (Game, GameFocusLost, GameFocusTimeout, Recording, RecoverableRouteStop,
                           RouteCancelled, RouteStop)
from farm_evidence import SOUL_BOX, crop
from material_routes import (
    DEATH_BANNER_WAIT, FARM_REPLAY_SHIFT_NS, MATERIAL_REPLAY_SHIFT_NS, MATERIAL_START_REGIONS,
    ROUTE_MATERIALS, WEAPON_HUD, export_material_battle, loading_checks, matches_scene, prepare_reference,
    prepare_material_farm,
    restore_material_start, run_material_farm, run_material_trial, scene,
    wait_for_material_return,
)
from recovery_loop import RETURN_TIMEOUT, death_banner
from replay_route import (
    NS, START_REGIONS, DemoTrace, ReplayCheck, ReplayChecks, ReplayFocusLost, ReplayInput, ReplayPlan, ReplayTimingExceeded, Report,
    RoundInterrupted, decode_report, play_replay, play_timeline, replay_metadata, wait_until,
)


def field(seed):
    tones = np.random.default_rng(seed).integers(25, 190, (18, 32), dtype=np.uint8)
    image = np.repeat(np.repeat(tones, 60, axis=0), 60, axis=1)
    frame = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    frame[74:83, 185:230] = (10, 10, 220)
    return frame


def loadout(frame, *, right_weapon, two_handed=False):
    image = frame.copy()
    for name, (left, top, right, bottom) in START_REGIONS.items():
        seed = right_weapon if name == "右手装备" else 1
        tones = np.random.default_rng(seed).integers(16, 216, (8, 8), dtype=np.uint8)
        icon = cv2.resize(tones, (right - left, bottom - top), interpolation=cv2.INTER_NEAREST)
        if two_handed and name == "左手装备":
            icon //= 3
        image[top:bottom, left:right] = icon[:, :, None]
    for hand, (left, top, right, bottom) in enumerate(WEAPON_HUD):
        image[top:bottom, left:right] = 16
        if two_handed and hand == 0:
            image[top + 1:top + 3, left + 16:right - 8] = (40, 48, 55)
        elif hand == 1 and right_weapon % 2:
            image[top + 1:top + 3, left + 4:right - 4] = (120, 145, 165)
        else:
            image[top + 3:top + 5, left + 4:right - 4] = (120, 145, 165)
    image[908, 113:202] = (10, 8, 14) if two_handed else (5, 5, 60)
    image[908, 359:448] = (5, 5, 60)
    return image


class MaterialReplayTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory)
        self.start = field(8)
        self.different = field(9)

    def write_reference(self, *, end=None, last_ns=3_300_000_000, material_id="sunlight",
                        first_input=NS, black_end=False, reason="user_stop"):
        info = WindowInfo(1, 2, 0, 0, 1920, 1080, 96)
        metadata = {"material": ROUTE_MATERIALS[material_id][1], "material_route_id": material_id}
        recording = SessionFiles(self.path, "capture", info, metadata, 0)
        writer = cv2.VideoWriter(str(recording.path / "route.avi"), cv2.VideoWriter_fourcc(*"MJPG"), 12, (1920, 1080))
        try:
            self.assertTrue(writer.isOpened())
            for index, stamp in enumerate((100_000_000, 800_000_000, 1_100_000_000, last_ns)):
                writer.write(end if index == 3 and end is not None else self.start)
                recording.append("frame", stamp, index=index, black_candidate=black_end and index == 3)
            recording.append("key_down", first_input, scan=17, flags=0)
            recording.append("key_up", 1_500_000_000, scan=17, flags=1)
        finally:
            writer.release()
            elapsed = MATERIAL_CLIP_SECONDS + .01 if reason == "duration_limit" else 4
            recording.finish(reason, elapsed, True)
        self.assertEqual(recording.meta["maximum_seconds"], MATERIAL_CLIP_SECONDS)
        return recording.path

    def test_trial_and_equipment_inspection_read_each_timeline_once(self):
        folder = self.write_reference()
        expected = ReplayPlan.load(folder, material_trial=True)
        for opening_only in (False, True):
            counts = {"inputs.jsonl": 0, "frames.jsonl": 0}
            original = Path.open

            def tracked(path, *args, **kwargs):
                if path.parent == folder and path.name in counts:
                    counts[path.name] += 1
                return original(path, *args, **kwargs)

            with self.subTest(opening_only=opening_only), patch.object(Path, "open", tracked):
                plan, _, _ = prepare_reference(folder, "sunlight", cv2, np, opening_only=opening_only)
                self.assertEqual(counts, {"inputs.jsonl": 1, "frames.jsonl": 1})
                self.assertEqual(plan.start_frame, expected.start_frame)
                self.assertEqual([r.ns for r in plan.reports], [r.ns for r in expected.reports])

    def test_trial_still_rejects_missing_input_rows(self):
        folder = self.write_reference()
        (folder / "inputs.jsonl").write_text("", encoding="utf-8")
        with self.assertRaisesRegex(RouteStop, "输入日志条数"):
            prepare_reference(folder, "sunlight", cv2, np)

    def test_rebinding_requires_one_matching_bonfire_and_preserves_input(self):
        from material_routes import MATERIAL_SCENE_REGIONS, recorded_bonfire
        folder = self.write_reference(material_id="tongue")
        old = {p.name: p.read_bytes() for p in folder.iterdir()}
        def template(key, cv):
            frame = self.start if key in matches else self.different
            return scene(frame, cv, MATERIAL_START_REGIONS.get(key, MATERIAL_SCENE_REGIONS))
        with patch("material_routes._bonfire_template", side_effect=template):
            matches = {"swordgrass"}
            self.assertEqual(recorded_bonfire(folder, "tongue"), "swordgrass")
            plan = prepare_reference(folder, "tongue", cv2, np)[0]
            for opening in (True, False):
                rebound = prepare_reference(folder, "swordgrass", cv2, np, opening_only=opening)[0]
                self.assertEqual([(r.ns, bytes(r.input_batch)) for r in plan.reports],
                                 [(r.ns, bytes(r.input_batch)) for r in rebound.reports])
            for matches in (set(), {"tongue", "swordgrass"}, {"sunlight"}):
                with self.assertRaisesRegex(RouteStop, "不属于"):
                    prepare_reference(folder, "swordgrass", cv2, np)
                prepare_reference(folder, "tongue", cv2, np)
            with patch("material_routes._bonfire_template", side_effect=RouteStop("no navigation")):
                self.assertIsNone(recorded_bonfire(folder, "tongue"))
                prepare_reference(folder, "tongue", cv2, np)
        self.assertEqual(old, {p.name: p.read_bytes() for p in folder.iterdir()})

    def test_accepts_own_closed_loop_and_keeps_it_out_of_legacy_replay(self):
        folder = self.write_reference()
        plan, _, checks = prepare_reference(folder, "sunlight", cv2, np)
        self.assertEqual(plan.folder, folder)
        self.assertEqual(len(plan.reports), 2)
        self.assertFalse(checks)
        with self.assertRaisesRegex(ValueError, "材料路线"):
            replay_metadata(folder)
        with self.assertRaisesRegex(RouteStop, "不属于"):
            prepare_reference(folder, "concord", cv2, np)

    def test_all_materials_accept_short_holds_and_different_ending_for_manual_review(self):
        for key in ROUTE_MATERIALS:
            with self.subTest(key=key):
                folder = self.write_reference(material_id=key, first_input=190_000_000,
                                              last_ns=1_600_000_000, end=self.different)
                hints = []
                plan, _, _ = prepare_reference(folder, key, cv2, np, hints=hints)
                self.assertEqual(hints, ["起步较快", "收尾停留较短", "起点和终点画面有差异"])
                self.assertEqual([r.ns for r in plan.reports], [0, 1_310_000_000])

    def test_first_input_before_capture_and_dark_end_do_not_discard_recording(self):
        folder = self.write_reference(first_input=10_000_000, black_end=True,
                                      end=np.zeros_like(self.start), reason="duration_limit")
        hints = []
        plan, _, _ = prepare_reference(folder, "sunlight", cv2, np, hints=hints)
        self.assertEqual((plan.start_frame, plan.first_ns), (0, 10_000_000))
        self.assertIn("首尾画面未看清", hints)
        self.assertTrue(any("时长上限" in note for note in hints))
        with self.assertRaisesRegex(RouteStop, "未完成|已完成|不完整"):
            prepare_reference(self.write_reference(reason="focus_lost"), "sunlight", cv2, np)

    def test_material_clip_edges_only_release_our_inputs_and_preserve_motion_and_logs(self):
        recording = SessionFiles(self.path, "capture", WindowInfo(1, 2, 0, 0, 1920, 1080, 96), {}, 0)
        recording.append("frame", 0, index=0, black_candidate=False)
        recording.append("key_up", 100, scan=17, flags=1)
        recording.append("mouse_packet", 200, button_flags=0x002 | 0x004, button_data=0,
                         relative=True, x=7, y=10)
        recording.append("key_down", 300, scan=17, flags=0)
        recording.append("key_down", 400, scan=17, flags=0)
        recording.append("frame", 500, index=1, black_candidate=False)
        recording.finish("user_stop", 1, True)
        source = recording.path / "inputs.jsonl"
        original = source.read_bytes()
        hints = []
        plan = ReplayPlan.load(recording.path, material_trial=True, hints=hints)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(len(hints), 2)
        self.assertEqual([r.ns for r in plan.reports], [0, 100, 200, NS - 200])
        mouse = plan.reports[0].packets[0].data.mouse
        self.assertEqual((mouse.x, mouse.y), (7, 10))
        self.assertEqual(mouse.flags & 0x1E, 0x8)
        self.assertEqual(len(plan.reports[-1].edges), 2)
        self.assertTrue(all(not down for _, _, down in plan.reports[-1].edges))
        for stop_early in (False, True):
            game = Mock()
            game.send_input.side_effect = lambda n, *_: n
            sender = ReplayInput(game)
            for report in plan.reports[:-1] if stop_early else plan.reports:
                sender.send(report)
            sender.release()
            self.assertFalse(sender.held)
            self.assertEqual(game.send.call_count, 2 if stop_early else 0)
        with self.assertRaisesRegex(RouteStop, "未松开"):
            ReplayPlan.load(recording.path)

    def test_live_end_mismatch_still_allows_review_without_video(self):
        anchor = loadout(self.start, right_weapon=2)
        game = Mock(np=np)
        log = Mock()
        game.frame.side_effect = [anchor, anchor, self.different]
        with (
            patch("material_routes.prepare_reference", return_value=(Mock(), anchor, {})),
            patch("material_routes.play_replay") as playback,
            patch("capture.Recorder.verify_video", side_effect=AssertionError("no trial video")),
        ):
            run_material_trial(game, "sunlight", self.path, self.path, cv2, log)
        self.assertIsNone(playback.call_args.args[2])
        self.assertIn("自行核对", log.call_args.args[0])

    def test_compact_battle_preserves_raw_timing_and_pixels_and_requires_matching_logs(self):
        folder = self.write_reference()
        vision = Mock(sees=Mock(return_value=True))
        returns = ReplayChecks({1_200_000_000: ReplayCheck(0, lambda frame: True, "回火")})
        with patch("material_routes.recorded_return_checks", return_value=returns):
            raw_combat, raw_anchor, _, _ = prepare_material_farm("sunlight", folder, cv2, np, vision)
            export_material_battle("sunlight", folder, folder / BATTLE_FRAMES, cv2, np, vision)
            with closing(open_battle_recording(folder, cv2, np)) as recording:
                self.assertIsInstance(recording, Recording)
                original_crops = [crop(frame, SOUL_BOX).copy()
                                  for frame in battle_kill_frames(recording, 1.0, 2.2)]
            (folder / "route.avi").rename(self.path / "original.avi")
            compact_combat, compact_anchor, _, _ = prepare_material_farm("sunlight", folder, cv2, np, vision)
        self.assertEqual((compact_combat.first_ns, compact_combat.duration_ns),
                         (raw_combat.first_ns, raw_combat.duration_ns))
        self.assertEqual([(report.ns, bytes(report.input_batch)) for report in compact_combat.reports],
                         [(report.ns, bytes(report.input_batch)) for report in raw_combat.reports])
        np.testing.assert_array_equal(compact_anchor, raw_anchor)
        with closing(open_battle_recording(folder, cv2, np)) as recording:
            self.assertIsInstance(recording, CompactBattle)
            bundled_crops = [crop(frame, SOUL_BOX).copy()
                             for frame in battle_kill_frames(recording, 1.0, 2.2)]
        np.testing.assert_array_equal(bundled_crops, original_crops)
        logs = folder / "inputs.jsonl"
        logs.write_bytes(logs.read_bytes() + b"\n")
        with self.assertRaisesRegex(RouteStop, "时间轴不匹配"):
            open_battle_recording(folder, cv2, np)

    def test_accepts_return_title_and_animation_and_waits_for_the_recorded_reset(self):
        end = self.start.copy()
        end[425:560] = 240
        for start, stop in ((115, 610), (1290, 1790)):
            end[125:370, start:stop] = self.different[125:370, start:stop]
        folder = self.write_reference(end=end, last_ns=3_900_000_000)
        plan, _, _ = prepare_reference(folder, "sunlight", cv2, np)
        self.assertEqual(plan.duration_ns, 2_900_000_000)

    def test_environment_reads_only_the_opening_picture_used_for_the_trial(self):
        from environment_check import load_targets
        folder = self.write_reference(end=self.different)
        with patch("material_routes.loading_checks", side_effect=AssertionError), \
                patch("material_routes.read_frame", return_value=self.start) as read:
            targets, issues = load_targets({"sunlight": folder}, cv2, np, Mock())
        self.assertFalse(issues)
        self.assertEqual(list(targets), ["sunlight"])
        read.assert_called_once()
        self.assertEqual(read.call_args.args[1]["index"], 1)

    def test_manual_trial_ignores_different_grip_weapons_and_spell_but_keeps_actual_replay(self):
        anchor = loadout(self.start, right_weapon=2, two_handed=True)
        current = loadout(self.start, right_weapon=3)
        left, top, right, bottom = START_REGIONS["法术"]
        current[top:bottom, left:right] = 0
        game = Mock(np=np)
        game.frame.return_value = current
        plan = object()
        with (
            patch("material_routes.prepare_reference", return_value=(plan, anchor, {})),
            patch("material_routes.active_hands", side_effect=AssertionError),
            patch("material_routes.play_replay", return_value=20) as playback,
        ):
            run_material_trial(game, "sunlight", self.path, self.path, cv2, Mock(), auto_loadout=False)
        game.tap.assert_not_called()
        self.assertIs(playback.call_args.args[1], plan)
        self.assertTrue(playback.call_args.kwargs["sync_time"])
        self.assertIsNone(playback.call_args.args[2])

    def test_manual_farm_without_coin_recovers_the_fragment_after_respawn(self):
        game = Mock(np=np)
        game.frame.return_value = self.start
        selected = self.different
        vision = Mock(sees=lambda image, name: name == "return_item" and image is self.start,
                      bonfire_menu=Mock(return_value=False))
        with (
            patch("material_routes.active_hands", side_effect=AssertionError),
            patch("material_routes.material_field_ready", return_value=True),
            patch("material_routes.arrival_title_visible", return_value=False),
        ):
            result = restore_material_start(game, self.start, selected, cv2, Mock(),
                                            vision=vision, auto_loadout=False)
        self.assertIs(result, self.start)
        game.tap.assert_called_once_with("down")

    def test_spell_restores_selected_recording_on_respawn_and_skips_if_already_selected(self):
        anchor = loadout(self.start, right_weapon=2)
        left, top, right, bottom = START_REGIONS["法术"]
        def spell(seed):
            result = anchor.copy()
            icon = np.random.default_rng(seed).integers(12, 180, (12, 8), dtype=np.uint8)
            result[top:bottom, left:right] = cv2.resize(icon, (right-left, bottom-top))[:, :, None]
            return result
        first, second = spell(19), spell(20)
        for selected, cycle in ((anchor, []), (first, [second, anchor]), (second, [anchor])):
            game = Mock(np=np)
            game.frame.return_value = selected
            following = iter(cycle)
            def tap(key):
                self.assertEqual(key, "up")
                game.frame.return_value = next(following)
            game.tap.side_effect = tap
            result = restore_material_start(game, anchor, selected, cv2, Mock())
            self.assertIs(result, anchor)
            self.assertEqual(game.tap.call_count, len(cycle))
        # A different custom build targets its own spell, not the stock one.
        game = Mock(np=np)
        game.frame.return_value = first
        self.assertIs(restore_material_start(game, first, anchor, cv2, Mock()), first)
        game.tap.assert_called_once_with("up")

    def test_six_routes_reselect_spell_after_death_without_toggling_correct_grip(self):
        for key in ROUTE_MATERIALS:
            with self.subTest(route=key):
                anchor = loadout(self.start, right_weapon=2, two_handed=key in ("sunlight", "dregs"))
                respawn = anchor.copy()
                left, top, right, bottom = START_REGIONS["法术"]
                respawn[top:bottom, left:right] = anchor[top:bottom, left:right][:, ::-1]
                game = Mock(np=np)
                game.frame.return_value = anchor
                manager = Mock()
                manager.finish.return_value = False
                manager.between_rounds.return_value = None
                vision = Mock(cv=cv2, np=np, sees=Mock(return_value=False), bonfire_menu=Mock(return_value=False))
                def play(*_args, **kwargs):
                    self.assertTrue(kwargs["sync_time"])
                    if playback.call_count == 1:
                        game.frame.return_value = respawn
                        raise RoundInterrupted("died", died=True)
                    self.assertIs(game.frame.return_value, anchor)
                    raise RouteCancelled("F10")
                def switch(action):
                    self.assertEqual(action, "up")
                    game.frame.return_value = anchor
                game.tap.side_effect = switch
                folder = self.path / key
                folder.mkdir()
                with patch("material_routes.material_field_ready", return_value=True), \
                     patch("material_routes.play_replay", side_effect=play) as playback, \
                     self.assertRaises(RouteCancelled):
                    run_material_farm(game, key, self.path, folder, cv2, Mock(), managed=manager,
                                      prepared=(Mock(), anchor, {}, Mock()), vision=vision,
                                      initial_frame=anchor, landing=lambda _: True)
                self.assertEqual(playback.call_count, 2)
                game.tap.assert_called_once_with("up")

    def test_missing_spell_does_not_cycle_forever_or_start_battle(self):
        anchor = loadout(self.start, right_weapon=2)
        left, top, right, bottom = START_REGIONS["法术"]
        wrong = [anchor.copy(), anchor.copy()]
        for i, frame in enumerate(wrong):
            frame[top:bottom, left:right] = np.roll(anchor[top:bottom, left:right], (i + 1) * 33, axis=0)
        game = Mock(np=np)
        game.frame.return_value = wrong[0]
        game.tap.side_effect = lambda _: setattr(game.frame, "return_value", wrong[game.tap.call_count % 2])
        with patch("material_routes.prepare_reference", return_value=(Mock(), anchor, {})), \
             patch("material_routes.play_replay") as play, self.assertRaisesRegex(RouteStop, "法术"):
            run_material_trial(game, "dregs", self.path, self.path, cv2, Mock())
        self.assertEqual(game.tap.call_args_list, [call("up")] * 4)
        play.assert_not_called()

    def test_wrong_live_start_never_starts_playback(self):
        folder = self.write_reference()
        game = Mock(np=np)
        game.frame.return_value = self.different
        with patch("material_routes.play_replay") as playback, self.assertRaisesRegex(RouteStop, "起点画面"):
            run_material_trial(game, "sunlight", folder, self.path, cv2, Mock())
        playback.assert_not_called()

    def test_restores_weapon_and_grip_before_starting_playback(self):
        anchor = loadout(self.start, right_weapon=2, two_handed=True)
        selected = loadout(self.start, right_weapon=2)
        previous = loadout(self.start, right_weapon=3)
        game = Mock(np=np)
        game.frame.return_value = previous

        def tap(key):
            game.frame.return_value = {"arrow_right": selected, "f": anchor}[key]

        game.tap.side_effect = tap
        def play(*_args, **_kwargs):
            self.assertEqual(game.tap.call_args_list, [call("arrow_right"), call("f")])
            return 20

        with patch("material_routes.prepare_reference", return_value=(Mock(), anchor, {})), \
             patch("material_routes.play_replay", side_effect=play) as playback:
            run_material_trial(game, "sunlight", self.path, self.path, cv2, Mock())
        playback.assert_called_once()

    def test_restores_single_hand_and_dagger_after_a_two_handed_route(self):
        anchor = loadout(self.start, right_weapon=2)
        both_hands_active = loadout(self.start, right_weapon=3)
        previous = loadout(self.start, right_weapon=3, two_handed=True)
        game = Mock(np=np)
        game.frame.return_value = previous

        def tap(key):
            game.frame.return_value = {"f": both_hands_active, "arrow_right": anchor}[key]

        game.tap.side_effect = tap
        result = restore_material_start(game, anchor, previous, cv2, Mock())
        self.assertIs(result, anchor)
        self.assertEqual(game.tap.call_args_list, [call("f"), call("arrow_right")])

    def test_waits_for_area_title_to_clear_before_changing_hands(self):
        anchor = loadout(self.start, right_weapon=2)
        previous = loadout(self.start, right_weapon=2, two_handed=True)
        arrival = previous.copy()
        arrival[550:553, 440:1480] = 165
        for cancel in (False, True):
            with self.subTest(cancel=cancel):
                game = Mock(np=np)
                frames = iter((arrival, previous, previous, previous, anchor, anchor, anchor, anchor))
                game.frame.side_effect = lambda: next(frames)
                if cancel:
                    game.wait.side_effect = RouteCancelled("F10")

                def tap(key):
                    self.assertEqual(key, "f")
                    self.assertEqual(game.frame.call_count, 4)

                game.tap.side_effect = tap
                if cancel:
                    with self.assertRaisesRegex(RouteCancelled, "F10"):
                        restore_material_start(game, anchor, arrival, cv2, Mock())
                    game.tap.assert_not_called()
                else:
                    self.assertIs(restore_material_start(game, anchor, arrival, cv2, Mock()), anchor)
                    game.tap.assert_called_once_with("f")

    def test_correct_grip_and_slots_send_no_input(self):
        anchor = loadout(self.start, right_weapon=2, two_handed=True)
        current = anchor.copy()
        left, top, right, bottom = WEAPON_HUD[1]
        current[top:bottom, left:right] = 16
        current[top + 1:top + 3, left + 4:right - 4] = 185
        game = Mock(np=np)
        game.frame.return_value = current
        self.assertIs(restore_material_start(game, anchor, current, cv2, Mock()), current)
        game.frame.assert_not_called()
        game.tap.assert_not_called()

    def test_open_bonfire_menu_blocks_equipment_changes(self):
        anchor = loadout(self.start, right_weapon=2, two_handed=True)
        previous = loadout(self.start, right_weapon=3)
        game = Mock(np=np)
        vision = Mock()
        vision.bonfire_menu.return_value = True
        game.frame.return_value = previous
        with patch("recovery_loop.time.monotonic", side_effect=(0, 0, 10)), \
             self.assertRaisesRegex(RouteStop, "等待营火画面和装备栏稳定超时"):
            restore_material_start(game, anchor, previous, cv2, Mock(), vision=vision)
        game.tap.assert_not_called()

    def test_farm_refreshes_the_return_frame_before_starting_the_next_round(self):
        anchor = loadout(self.start, right_weapon=2, two_handed=True)
        no_equipment = anchor.copy()
        no_equipment[908, 359:448] = 0
        title = anchor.copy()
        title[550:553, 440:1480] = 165
        dialog = anchor.copy()
        samples = (no_equipment, title, anchor, no_equipment, anchor, anchor, anchor)
        vision = Mock(cv=cv2, np=np)
        vision.bonfire_menu.return_value = False
        vision.sees.side_effect = lambda image, name: image is dialog and name == "return_dialog"
        vision.last_bonfire.side_effect = lambda image: image is dialog

        for cancel in (False, True):
            with self.subTest(cancel=cancel):
                folder = self.path / str(cancel)
                folder.mkdir()
                game = Mock(np=np)
                game.frame.return_value = anchor
                managed = Mock()
                managed.between_rounds.return_value = None
                frames_before_setup = None

                def finish(*_args, **_kwargs):
                    nonlocal frames_before_setup
                    if managed.finish.call_count == 2:
                        return True
                    frames_before_setup = game.frame.call_count
                    game.frame.side_effect = samples
                    if cancel:
                        game.wait.side_effect = RouteCancelled("F10")
                    return False

                def play(_game, _plan, round_dir, *_args, **_kwargs):
                    if managed.begin.call_count == 2:
                        self.assertEqual(game.frame.call_count - frames_before_setup, len(samples))
                        game.frame.side_effect = None
                    for filename in ("replay.avi", "frames.jsonl", "timing.jsonl"):
                        (round_dir / filename).touch()

                game.tap.side_effect = lambda key: setattr(game.frame, "return_value",
                                                           {"r": dialog, "e": anchor}[key])
                managed.finish.side_effect = finish
                prepared = (Mock(), anchor, {}, lambda image: image is anchor)
                with patch("material_routes.play_replay", side_effect=play) as replay, \
                     patch("material_routes.wait_for_material_return", return_value=no_equipment):
                    def run():
                        run_material_farm(game, "swordgrass", self.path, folder, cv2, Mock(), managed=managed,
                                          prepared=prepared, vision=vision, initial_frame=anchor)

                    if cancel:
                        with self.assertRaisesRegex(RouteCancelled, "F10"):
                            run()
                    else:
                        run()
                self.assertEqual(replay.call_count, 1 if cancel else 2)
                self.assertEqual(managed.finish.call_count, replay.call_count)
                self.assertEqual(game.tap.call_args_list, [call("r"), call("e")] * replay.call_count)

    def test_demo_round_omits_video_after_return_and_does_not_repeat(self):
        anchor = loadout(self.start, right_weapon=2, two_handed=True)
        dialog = anchor.copy()
        vision = Mock(cv=cv2, np=np)
        vision.bonfire_menu.return_value = False
        vision.sees.side_effect = lambda image, name: image is dialog and name == "return_dialog"
        vision.last_bonfire.side_effect = lambda image: image is dialog
        game = Mock(np=np)
        game.frame.return_value = anchor
        game.tap.side_effect = lambda key: setattr(game.frame, "return_value", {"r": dialog, "e": anchor}[key])
        prepared = (Mock(), anchor, {}, lambda image: image is anchor)

        def play(_game, _plan, round_dir, *_args, **_kwargs):
            self.assertIsNone(round_dir)

        with patch("material_routes.play_replay", side_effect=play) as replay, \
             patch("material_routes.wait_for_material_return", return_value=anchor):
            self.assertTrue(run_material_farm(game, "swordgrass", self.path, self.path, cv2, Mock(), managed=None,
                                              prepared=prepared, vision=vision, initial_frame=anchor))
        replay.assert_called_once()
        self.assertTrue(replay.call_args.kwargs["demo"])
        self.assertEqual(game.tap.call_args_list, [call("r"), call("e")])
        self.assertFalse((self.path / "round_000001").exists())
        self.assertFalse((self.path / "round_000002").exists())

    def test_demo_only_retries_stable_unchanged_balance_after_a_complete_replay(self):
        anchor = loadout(self.start, right_weapon=2)
        dialog = anchor.copy()
        vision = Mock(cv=cv2, np=np, bonfire_menu=Mock(return_value=False))
        vision.sees.side_effect = lambda image, name: image is dialog and name == "return_dialog"
        vision.last_bonfire.side_effect = lambda image: image is dialog
        prepared = (Mock(), anchor, {}, lambda image: image is anchor)
        game = Mock(np=np)
        game.tap.side_effect = lambda key: setattr(game.frame, "return_value", {"r": dialog, "e": anchor}[key])
        game.wait.side_effect = lambda _: None

        def arrive(_recovery, _field, location, **kwargs):
            for _ in range(3):
                self.assertTrue(location(anchor))
            return anchor

        for samples, expected in (
            ([0, 0, 0, 0, 0], False),
            ([32, 32, None, 32, 32], False),
            ([0, 0, 2971, 2971, 2971], True),
            ([None] * 5, True),
            ([20, 21, 21, 21, 21], True),
            ([23, 23, 23, 24, 23], True),
            ([999_999_999] * 5, True),
            ([ValueError("unreadable")] * 5, True),
        ):
            with (self.subTest(readings=samples), patch("material_routes.SoulHUD") as hud,
                  patch("material_routes.play_replay") as replay,
                  patch("material_routes.wait_for_material_return", side_effect=arrive)):
                game.frame.return_value = anchor
                hud.return_value.balance.side_effect = samples
                finished = run_material_farm(game, "tongue", self.path, self.path, cv2, Mock(), managed=None,
                                             prepared=prepared, vision=vision, initial_frame=anchor,
                                             landing=lambda _: True)
                self.assertEqual(finished, expected)
                self.assertEqual(hud.return_value.balance.call_count, 5)
                replay.assert_called_once()
                self.assertFalse((self.path / "round_000001").exists())

    def test_cancellation_or_focus_loss_during_slot_selection_prevents_grip_change(self):
        anchor = loadout(self.start, right_weapon=2, two_handed=True)
        previous = loadout(self.start, right_weapon=3)
        for error in (RouteCancelled("手动停止"), RouteStop("魂3失去焦点")):
            with self.subTest(error=error):
                game = Mock(np=np)
                game.frame.side_effect = error
                with self.assertRaisesRegex(type(error), str(error)):
                    restore_material_start(game, anchor, previous, cv2, Mock())
                game.tap.assert_called_once_with("arrow_right")

    def test_missing_weapon_blocks_playback(self):
        anchor = loadout(self.start, right_weapon=2)
        other = loadout(self.start, right_weapon=3)
        third = loadout(self.start, right_weapon=4)
        game = Mock(np=np)
        game.frame.side_effect = (other, other, third, third, other, other, third, third)
        with patch("material_routes.prepare_reference", return_value=(Mock(), anchor, {})), \
             patch("material_routes.play_replay") as playback, self.assertRaisesRegex(RouteStop, "右手装备"):
            run_material_trial(game, "concord", self.path, self.path, cv2, Mock())
        playback.assert_not_called()
        self.assertEqual(game.tap.call_args_list, [call("arrow_right")] * 3)

    def test_farm_restarts_only_after_death_and_confirmed_spawn(self):
        game = Mock(np=np)
        game.frame.return_value = self.start
        plan = ReplayPlan(self.path, 0, 0, (Report(0, (), ()), Report(NS, (), ())), 2 * NS, 0)
        returns = SimpleNamespace(checks={NS: ReplayCheck(0, Mock(return_value=True), "")})
        for returns_to_start, auto in ((True, True), (True, False), (False, True), (False, False)):
            with self.subTest(returns_to_start=returns_to_start, auto=auto):
                folder = self.path / f"{returns_to_start}_{auto}"
                folder.mkdir()
                recovery = Mock()
                managed = Mock()
                managed.finish.return_value = False
                managed.between_rounds.return_value = None
                recovery.load_coin.return_value = None
                recovery.observe.side_effect = (self.start, self.start if returns_to_start else None)
                with patch("material_routes.prepare_reference", return_value=(plan, self.start, {})), \
                     patch("material_routes.open_battle_recording"), patch("material_routes.load_calibrated_vision"), \
                     patch("material_routes.recorded_return_checks", return_value=returns), \
                     patch("material_routes.restore_material_start") as restore, \
                     patch("material_routes.Recovery", return_value=recovery), \
                     patch("material_routes.play_replay", side_effect=(
                         RoundInterrupted("died", died=True), RouteCancelled("F10"))) as play:
                    failure = RouteCancelled if returns_to_start else RouteStop
                    with self.assertRaises(failure) as caught:
                        run_material_farm(game, "concord", self.path, folder, cv2, Mock(), managed=managed,
                                          auto_loadout=auto)
                self.assertEqual(play.call_count, 2 if returns_to_start else 1)
                self.assertEqual(restore.call_count, play.call_count)
                self.assertTrue(all(c.kwargs["auto_loadout"] == auto for c in restore.call_args_list))
                self.assertEqual(len(play.call_args.args[1].reports), 1)
                if not returns_to_start:
                    self.assertIn("未确认回到录制起点", str(caught.exception))

    def test_farm_waits_for_delayed_death_banner_without_using_the_return_item(self):
        empty_health = self.start.copy()
        empty_health[74:83, 185:230] = 0
        banner = empty_health.copy()
        banner[500:550, 625:1295] = (5, 5, 90)
        vision = Mock(np=np)
        vision.bonfire_menu.return_value = vision.sees.return_value = False
        for outcome in ("death", "timeout", "F10", "focus lost"):
            with self.subTest(outcome=outcome):
                folder = self.path / outcome
                folder.mkdir()
                game = Mock(np=np)
                game.frame.return_value = empty_health
                recovery = Mock()
                recovery.dead.side_effect = lambda image: death_banner(image, np)
                managed = Mock()
                managed.finish.return_value = True

                def observe(predicate, timeout, **_kwargs):
                    if timeout in (3, RETURN_TIMEOUT):
                        return self.start if predicate(self.start) else None
                    self.assertFalse(predicate(empty_health))
                    if timeout == 2.5:
                        return None
                    self.assertEqual(timeout, DEATH_BANNER_WAIT)
                    if outcome == "death":
                        predicate(banner)
                    if outcome == "F10":
                        raise RouteCancelled("F10")
                    if outcome == "focus lost":
                        raise RouteStop("魂3失去焦点")
                    return None

                recovery.observe.side_effect = observe
                prepared = (Mock(), self.start, {}, lambda _: True)
                with patch("material_routes.Recovery", return_value=recovery), \
                     patch("material_routes.restore_material_start"), patch("material_routes.play_replay"):
                    if outcome == "death":
                        run_material_farm(game, "sunlight", self.path, folder, cv2, Mock(), managed=managed,
                                          prepared=prepared, vision=vision)
                        managed.finish.assert_called_once_with(folder / "round_000001", vision, False, died=True)
                    else:
                        reason = {"timeout": "血条不可见", "F10": "F10", "focus lost": "失去焦点"}[outcome]
                        with self.assertRaisesRegex(RouteStop, reason):
                            run_material_farm(game, "sunlight", self.path, folder, cv2, Mock(), managed=managed,
                                              prepared=prepared, vision=vision)
                        managed.finish.assert_not_called()
                game.tap.assert_not_called()

    def test_farm_interruption_settles_only_after_confirmed_return(self):
        dialog = self.start.copy()
        pickup = self.start.copy()
        vision = Mock(cv=cv2)
        vision.field_hud.return_value = True
        vision.bonfire_menu.return_value = False
        vision.sees.side_effect = lambda frame, name: frame is dialog and name == "return_dialog"
        vision.last_bonfire.side_effect = lambda frame: frame is dialog
        for failure_type, outcome in (("timing", "returned"), ("timing", "unconfirmed"), ("timing", "F10"),
                                      ("focus", "returned"), ("focus", "unconfirmed"), ("focus", "timeout")):
            with self.subTest(outcome=outcome):
                folder = self.path / f"{failure_type}_{outcome}"
                folder.mkdir()
                round_dir = folder / "round_000001"
                game = Mock(np=np)
                game.frame.return_value = pickup
                recovery = Mock()
                recovery.dead.return_value = False
                managed = Mock()
                managed.finish.return_value = False
                managed.between_rounds.return_value = None
                saved_pickup = Mock()
                returned = Mock(return_value=self.start if outcome == "returned" else None)

                def observe(predicate, _timeout, **_kwargs):
                    frame = game.frame()
                    return frame if predicate(frame) else None

                def tap(key):
                    if failure_type == "focus":
                        game.recover_focus.assert_called_once()
                    if key == "e" and game.frame() is pickup:
                        saved_pickup.assert_called_once()
                    game.frame.return_value = dialog if key == "r" else self.start

                def finish(*args, **kwargs):
                    returned.assert_called_once()
                    return False

                def interrupt(*_args, **kwargs):
                    self.assertEqual(kwargs["shift_budget_ns"], FARM_REPLAY_SHIFT_NS)
                    self.assertTrue(kwargs["sync_time"])
                    if managed.begin.call_count == 2:
                        raise RouteCancelled("F10")
                    (round_dir / "replay.avi").touch()
                    if failure_type == "focus":
                        raise ReplayFocusLost(0)
                    raise ReplayTimingExceeded("输入超时", 0)

                recovery.observe.side_effect = observe
                game.tap.side_effect = tap
                managed.finish.side_effect = finish
                if outcome == "F10":
                    returned.side_effect = RouteCancelled("F10")
                if outcome == "timeout":
                    game.recover_focus.side_effect = RouteStop("等待魂3回到前台超时")
                prepared = (Mock(), self.start, {}, lambda frame: frame is self.start)
                with patch("material_routes.Recovery", return_value=recovery), \
                     patch("material_routes.restore_material_start"), \
                     patch("material_routes.pickup_popup", side_effect=lambda frame, _: frame is pickup), \
                     patch("material_routes.save_recovery_pickup", saved_pickup), \
                     patch("material_routes.play_replay", side_effect=interrupt), \
                     patch("material_routes.wait_for_material_return", returned):
                    message = {"unconfirmed": "未确认回火", "timeout": "超时"}.get(outcome, "F10")
                    with self.assertRaisesRegex(RouteStop, message):
                        run_material_farm(game, "shackle", self.path, folder, cv2, Mock(), managed=managed,
                                          prepared=prepared, vision=vision, initial_frame=self.start)
                self.assertEqual(game.tap.call_args_list, [] if outcome == "timeout" else
                                 [call("e"), call("r"), call("e")])
                if outcome == "timeout":
                    returned.assert_not_called()
                self.assertTrue((round_dir / "replay.avi").exists())
                if outcome == "returned":
                    managed.finish.assert_called_once_with(round_dir, vision, False, died=False)
                    self.assertEqual(managed.begin.call_args_list,
                                     [call(round_dir), call(folder / "round_000002")])
                else:
                    managed.finish.assert_not_called()
                    managed.begin.assert_called_once_with(round_dir)

    def test_farm_recovers_when_death_interrupts_bonfire_selection(self):
        dialog = self.start.copy()
        empty_health = self.start.copy()
        empty_health[74:83, 185:230] = 0
        banner = empty_health.copy()
        banner[500:550, 625:1295] = (5, 5, 90)
        game = Mock(np=np)
        game.frame.return_value = self.start
        game.tap.side_effect = lambda key: setattr(game.frame, "return_value", {"r": dialog, "down": empty_health}[key])
        recovery = Mock()
        recovery.dead.side_effect = lambda image: death_banner(image, np)
        vision = Mock(np=np)
        vision.bonfire_menu.return_value = vision.last_bonfire.return_value = False
        vision.sees.side_effect = lambda image, name: image is dialog and name == "return_dialog"
        managed = Mock()
        managed.finish.return_value = True

        def observe(predicate, timeout, **_kwargs):
            frame = {DEATH_BANNER_WAIT: banner, RETURN_TIMEOUT: self.start}.get(timeout, game.frame())
            return frame if predicate(frame) else None

        recovery.observe.side_effect = observe
        prepared = (Mock(), self.start, {}, lambda image: image is self.start)
        with patch("material_routes.Recovery", return_value=recovery), \
             patch("material_routes.restore_material_start"), patch("material_routes.play_replay"):
            run_material_farm(game, "sunlight", self.path, self.path, cv2, Mock(), managed=managed,
                              prepared=prepared, vision=vision)
        self.assertEqual(game.tap.call_args_list, [call("r"), call("down")])
        managed.finish.assert_called_once_with(self.path / "round_000001", vision, False, died=True)

    def test_farm_closes_the_storage_warning_before_using_the_return_item(self):
        dialog = self.start.copy()
        warning = self.different.copy()
        vision = Mock()
        vision.bonfire_menu.return_value = False
        vision.sees.side_effect = lambda frame, name: frame is dialog and name == "return_dialog"
        vision.last_bonfire.side_effect = lambda frame: frame is dialog
        for name, opens_warning, stays_open, taps in (
            ("normal", False, False, ["r", "e"]),
            ("full", True, False, ["e", "r", "e"]),
            ("stuck", True, True, ["e"]),
            ("no_loading", False, False, ["r", "e"]),
            ("reposition_success", False, False, ["r", "e"]),
        ):
            with self.subTest(name=name):
                folder = self.path / name
                folder.mkdir()
                game = Mock(np=np)
                game.frame.return_value = self.start
                recovery = Mock()
                log = Mock()
                recovery.dead.return_value = False
                managed = Mock()
                managed.finish.return_value = True
                reposition = Mock(return_value=self.start) if name == "reposition_success" else None

                def observe(predicate, _timeout, **_kwargs):
                    frame = game.frame()
                    return frame if predicate(frame) else None

                def play(_game, _plan, round_dir, *_args, **_kwargs):
                    for filename in ("replay.avi", "frames.jsonl", "timing.jsonl"):
                        (round_dir / filename).touch()
                    game.frame.return_value = warning if opens_warning else self.start

                def tap(key):
                    frame = game.frame()
                    if key == "r":
                        self.assertIs(frame, self.start)
                        game.frame.return_value = dialog
                    elif not stays_open:
                        game.frame.return_value = self.different if reposition is not None else self.start

                recovery.observe.side_effect = observe
                game.tap.side_effect = tap
                prepared = (Mock(), self.start, {}, lambda frame: frame is self.start)
                with patch("material_routes.Recovery", return_value=recovery), \
                     patch("material_routes.restore_material_start"), \
                     patch("material_routes.play_replay", side_effect=play), \
                     patch("material_routes.wait_for_material_return",
                           return_value=None if name in ("no_loading", "reposition_success") else self.different), \
                     patch("material_routes.storage_limit_dialog", side_effect=lambda frame, *_: frame is warning):
                    if stays_open or name == "no_loading":
                        reason = "未确认持有与收纳上限提示已关闭" if stays_open else "未确认回火加载"
                        with self.assertRaisesRegex(RouteStop, reason):
                            run_material_farm(game, "concord", self.path, folder, cv2, log, managed=managed,
                                              prepared=prepared, vision=vision)
                        managed.finish.assert_not_called()
                    else:
                        run_material_farm(game, "concord", self.path, folder, cv2, log, managed=managed,
                                          prepared=prepared, vision=vision, recover_position=reposition)
                        managed.finish.assert_called_once_with(folder / "round_000001", vision,
                                                               reposition is None, died=False)
                        if reposition is not None:
                            reposition.assert_called_once()
                            self.assertTrue((folder / "round_000001" / "replay.avi").is_file())
                self.assertEqual(game.tap.call_args_list, [call(key) for key in taps])
                notices = [entry.kwargs["notice"] for entry in log.call_args_list if "notice" in entry.kwargs]
                self.assertEqual(notices, ["storage_full"] if opens_warning else [])

    def test_farm_recovers_focus_after_confirming_return_without_replaying_combat(self):
        dialog = self.start.copy()
        vision = Mock()
        vision.bonfire_menu.return_value = False
        vision.sees.side_effect = lambda frame, name: frame is dialog and name == "return_dialog"
        vision.last_bonfire.side_effect = lambda frame: frame is dialog
        for state, restored, taps, error in (
                ("arrived", self.start, ["r", "e"], None),
                ("menu still selected", dialog, ["r", "e", "e"], None),
                ("wrong scene", self.different, ["r", "e"], "未确认回火"),
                ("missed landing", self.different, ["r", "e"], None),
                ("no focus", None, ["r", "e"], "前台超时"),
                ("F10", None, ["r", "e"], "F10")):
            with self.subTest(state=state):
                folder = self.path / state
                folder.mkdir()
                round_dir = folder / "round_000001"
                game = Mock(np=np)
                game.frame.return_value = self.start
                recovery = Mock()
                recovery.dead.return_value = False
                managed = Mock()
                managed.finish.return_value = True
                clock = [0.]
                reposition = Mock(return_value=self.start) if state in ("missed landing", "no focus") else None

                def tap(key):
                    if key == "r":
                        game.frame.return_value = dialog
                    else:
                        self.assertIs(game.frame(), dialog)

                def observe(predicate, _timeout, **_options):
                    frame = game.frame()
                    if state == "missed landing" and _timeout == RETURN_TIMEOUT:
                        for tick in range(30):
                            clock[0] = tick / 4
                            self.assertFalse(predicate(frame))
                        self.fail("continuous wrong landing did not enter recovery")
                    return frame if predicate(frame) else None

                def recover(_log):
                    if state == "no focus":
                        raise GameFocusTimeout("前台超时")
                    if restored is None:
                        raise RouteCancelled("F10")
                    game.frame.return_value = restored

                def play(*_args, **_kwargs):
                    for filename in ("replay.avi", "frames.jsonl", "timing.jsonl"):
                        (round_dir / filename).touch()

                game.tap.side_effect = tap
                game.recover_focus.side_effect = recover
                recovery.observe.side_effect = observe
                prepared = (Mock(), self.start, {}, lambda frame: frame is self.start)
                with patch("material_routes.Recovery", return_value=recovery), \
                     patch("material_routes.restore_material_start"), \
                     patch("material_routes.play_replay", side_effect=play) as replay, \
                     patch("material_routes.time.monotonic", side_effect=lambda: clock[0]), \
                     patch("material_routes.wait_for_material_return",
                           side_effect=(GameFocusLost(), self.start)) as returned:
                    def run():
                        run_material_farm(game, "dregs", self.path, folder, cv2, Mock(), managed=managed,
                                          prepared=prepared, vision=vision, initial_frame=self.start,
                                          recover_position=reposition)

                    if error:
                        with self.assertRaisesRegex(RouteStop, error):
                            run()
                        managed.finish.assert_not_called()
                        self.assertTrue((round_dir / "replay.avi").exists())
                        if reposition is not None:
                            reposition.assert_not_called()
                    elif state == "missed landing":
                        run()
                        self.assertEqual(clock[0], 6.)
                        reposition.assert_called_once_with()
                        managed.finish.assert_called_once_with(round_dir, vision, False, died=False)
                    else:
                        run()
                        managed.finish.assert_called_once_with(round_dir, vision, True, died=False)
                    self.assertEqual(returned.call_count, 2 if restored is dialog else 1)
                    replay.assert_called_once()
                game.recover_focus.assert_called_once()
                self.assertEqual(game.tap.call_args_list, [call(key) for key in taps])

    def test_farm_retries_residue_only_when_return_menu_is_missing_in_the_field(self):
        dialog = self.start.copy()
        pickup = self.different.copy()
        vision = Mock()
        vision.bonfire_menu.return_value = False
        vision.field_hud.return_value = True
        vision.sees.side_effect = lambda frame, name: frame is dialog and name == "return_dialog"
        vision.last_bonfire.side_effect = lambda frame: frame is dialog
        cases = (
            ("retry opens menu", ["r", "r", "e"], None),
            ("late menu", ["r", "e"], None),
            ("pickup appears", ["r"], "当前画面无法确认可以重试"),
            ("stays closed", ["r", "r"], "重试后仍未确认"),
            ("stopped", ["r"], "F10"),
        )
        for index, (outcome, taps, error) in enumerate(cases):
            with self.subTest(outcome=outcome):
                folder = self.path / str(index)
                folder.mkdir()
                round_dir = folder / "round_000001"
                game = Mock(np=np)
                game.frame.return_value = self.start
                recovery = Mock()
                recovery.dead.return_value = False
                managed = Mock()
                managed.finish.return_value = True

                def tap(key):
                    if key == "e":
                        self.assertIs(game.frame(), dialog)
                        game.frame.return_value = self.start
                    elif outcome == "retry opens menu" and game.tap.call_count == 2:
                        game.frame.return_value = dialog
                    elif outcome == "pickup appears":
                        game.frame.return_value = pickup

                def observe(predicate, timeout, **_options):
                    frame = game.frame()
                    if timeout == 1.5:
                        if outcome == "late menu":
                            game.frame.return_value = frame = dialog
                        elif outcome == "stopped":
                            raise RouteCancelled("F10")
                    return frame if predicate(frame) else None

                def play(*_args, **_kwargs):
                    for filename in ("replay.avi", "frames.jsonl", "timing.jsonl"):
                        (round_dir / filename).touch()

                game.tap.side_effect = tap
                recovery.observe.side_effect = observe
                prepared = (Mock(), self.start, {}, lambda _: True)
                with patch("material_routes.Recovery", return_value=recovery), \
                     patch("material_routes.restore_material_start"), \
                     patch("material_routes.play_replay", side_effect=play), \
                     patch("material_routes.pickup_popup", side_effect=lambda image, _: image is pickup), \
                     patch("material_routes.wait_for_material_return", return_value=self.start) as returned:
                    def run():
                        run_material_farm(game, "dregs", self.path, folder, cv2, Mock(), managed=managed,
                                          prepared=prepared, vision=vision, initial_frame=self.start)

                    if error:
                        with self.assertRaisesRegex(RouteStop, error):
                            run()
                        returned.assert_not_called()
                        managed.finish.assert_not_called()
                    else:
                        run()
                        returned.assert_called_once()
                        managed.finish.assert_called_once_with(round_dir, vision, True, died=False)
                self.assertEqual(game.tap.call_args_list, [call(key) for key in taps])

    def test_material_return_ignores_the_relic_flash_before_the_real_load(self):
        blackout, combat, landing, changed_landing = "blackout", "combat", "landing", "changed_landing"
        relic_flash = ((.02, blackout), (.15, blackout), (.35, blackout), (.58, combat),
                       (.70, combat), (.83, combat), (2.17, combat))
        cases = (
            ("shackle", relic_flash + ((2.3, blackout), (2.7, blackout), (3.5, blackout),
             (8.18, blackout), (8.26, changed_landing), (8.38, changed_landing), (8.50, changed_landing)),
             None),
            ("quick_load", relic_flash + ((2.3, blackout), (2.6, blackout),
             (3.10, landing), (3.22, landing), (3.34, landing)), landing),
            ("old_scene", relic_flash + ((3.10, combat), (3.22, combat), (3.34, combat)), None),
            ("long_animation_fade", ((.1, blackout), (1.2, blackout), (2.2, blackout),
             (2.4, combat), (3.1, combat), (3.22, combat), (3.34, combat)), None),
            ("no_loading", ((3.10, landing), (3.22, landing), (3.34, landing)), None),
        )
        for name, samples, expected in cases:
            with self.subTest(name=name):
                recovery = Mock()
                recovery.dead.return_value = False
                recovery.vision.return_loading.side_effect = lambda image: image == blackout
                now = 0.0

                def observe(predicate, timeout, stable=3):
                    nonlocal now
                    self.assertEqual(timeout, RETURN_TIMEOUT)
                    consecutive = 0
                    for now, image in samples:
                        consecutive = consecutive + 1 if predicate(image) else 0
                        if consecutive >= stable:
                            return image
                    return None

                recovery.observe.side_effect = observe
                at_start = Mock(side_effect=lambda image: image == landing)
                result = wait_for_material_return(recovery, lambda image: image != blackout,
                                                  at_start, clock=lambda: now)
                self.assertEqual(result, expected)
                if name == "shackle":
                    at_start.assert_called_with(changed_landing)

    def test_only_continuous_playable_mismatch_shortens_the_return_wait(self):
        black = np.zeros_like(self.start)
        title = self.different.copy()
        title[551:553, 440:1480] = 255
        menu = self.different.copy()
        for reason in ("wrong", "black", "menu", "title", "gap", "no load", "stopped"):
            with self.subTest(reason=reason):
                now = 0.
                recovery = Mock()
                recovery.dead.return_value = False
                recovery.vision.return_loading.side_effect = lambda image: image is black
                recovery.vision.sees.side_effect = lambda image, name: image is menu
                log = Mock()

                def observe(predicate, seconds):
                    nonlocal now
                    self.assertEqual(seconds, RETURN_TIMEOUT)
                    # Even a very slow load cannot consume the mismatch allowance.
                    for n in range(80):
                        now = n / 4
                        self.assertFalse(predicate(self.start if reason == "no load" else black))
                    for n in range(80, 121):
                        now = n / 4
                        if reason == "gap" and 98 <= n <= 102:
                            continue
                        if reason == "stopped" and n == 100:
                            raise RouteCancelled("F10")
                        transient = {"black": black, "title": title, "menu": menu}.get(reason, self.different)
                        self.assertFalse(predicate(transient if n == 100 else self.different))
                    for _ in range(3):
                        now += .25
                        self.assertEqual(predicate(self.start), reason != "no load")
                    return None if reason == "no load" else self.start

                recovery.observe.side_effect = observe
                def run():
                    return wait_for_material_return(
                        recovery, lambda image: image is not black, lambda image: image is self.start,
                        clock=lambda: now, selected=lambda image: False, log=log, watch_landing=True,
                    )

                if reason == "wrong":
                    with self.assertRaisesRegex(RecoverableRouteStop, "原营火"):
                        run()
                    self.assertEqual(now, 26.)
                    self.assertIs(log.call_args.args[1], self.different)
                elif reason == "stopped":
                    with self.assertRaises(RouteCancelled):
                        run()
                else:
                    self.assertIs(run(), None if reason == "no load" else self.start)
                recovery.game.tap.assert_not_called()

    def test_return_confirmation_retries_only_while_the_same_menu_stays_open(self):
        selected, different, blackout, field = "selected", "different", "blackout", "field"
        for change in (None, different, blackout):
            with self.subTest(change=change):
                recovery = Mock()
                recovery.dead.return_value = False
                recovery.vision.sees.side_effect = lambda image, _: image in (selected, different)
                recovery.vision.return_loading.side_effect = lambda image: image in (blackout, selected, different)
                recovery.game.frame.return_value = selected
                now = 0.0

                def observe(predicate, _seconds):
                    nonlocal now
                    for now, image in ((.5, selected), (1.5, change or selected), (2.6, selected), (3.1, selected),
                                       (3.3, blackout), (7, blackout), (7.1, field)):
                        if predicate(image):
                            return image
                    return None

                recovery.observe.side_effect = observe
                result = wait_for_material_return(recovery, lambda image: image == field, lambda image: image == field,
                                                  selected=lambda image: image == selected, log=Mock(), clock=lambda: now)
                self.assertEqual(result, field)
                self.assertEqual(recovery.game.tap.call_args_list, [call("e")] if change is None else [])

    def test_catacombs_landing_uses_the_passage_when_the_right_wall_is_lit(self):
        glow = self.start.copy()
        glow[125:370, 1450:1790] = self.different[125:370, 1450:1790]
        glow[588:716, 1370:1755] = self.different[588:716, 1370:1755]
        glow[125:370, 1450:1790, 1] = 200
        glow[588:716, 1370:1755, 1] = 200
        self.assertFalse(matches_scene(scene(self.start, cv2), scene(glow, cv2), cv2))
        regions = MATERIAL_START_REGIONS["shackle"]
        reference = scene(self.start, cv2, regions)
        self.assertTrue(matches_scene(reference, scene(glow, cv2, regions), cv2))
        self.assertFalse(matches_scene(reference, scene(self.different, cv2, regions), cv2))

    def test_six_starts_ignore_hud_but_require_landmarks_on_both_sides(self):
        from material_routes import MATERIAL_SCENE_REGIONS, material_landing
        # A dark wall makes the small spell and weapon overlays particularly prominent.
        original = self.start // 8
        live = original.copy()
        live[120:170, 115:510] = self.different[120:170, 115:510]
        live[600:718, 350:445] = self.different[600:718, 350:445]
        live[740:820, 412:465] = self.different[740:820, 412:465]
        for key in ROUTE_MATERIALS:
            with self.subTest(material=key):
                regions = MATERIAL_START_REGIONS.get(key, MATERIAL_SCENE_REGIONS)
                expected = scene(original, cv2, regions)
                self.assertTrue(matches_scene(expected, scene(live, cv2, regions), cv2))
                landing = material_landing(key, cv2, original)
                self.assertTrue(landing(live))
                for side in (slice(None, 900), slice(1080, None)):
                    shifted = live.copy()
                    shifted[:, side] = np.roll(shifted[:, side], 95, axis=1)
                    self.assertFalse(landing(shifted))
                self.assertFalse(landing(np.zeros_like(live)))

    def test_left_scenery_excludes_status_and_equipment_icons(self):
        from material_routes import MATERIAL_SCENE_REGIONS
        for key in ROUTE_MATERIALS:
            with self.subTest(material=key):
                regions = MATERIAL_START_REGIONS.get(key, MATERIAL_SCENE_REGIONS)
                for left, top, right, bottom in regions[0]:
                    self.assertGreaterEqual(top, 170)
                    if bottom > 588:
                        self.assertGreaterEqual(left, 480)

    def test_aldrich_reference_ignores_curtains_and_floor_but_checks_stonework(self):
        end = self.start.copy()
        end[125:330, 1290:1790] = self.different[125:330, 1290:1790]
        end[750:820, 1220:1485] = self.different[750:820, 1220:1485]
        end[125:370, 300:610] = self.different[125:370, 300:610]
        end[720:820, 425:692] = self.different[720:820, 425:692]
        folder = self.write_reference(end=end, material_id="dregs")
        hints = []
        prepare_reference(folder, "dregs", cv2, np, hints=hints)
        self.assertEqual(hints, [])
        shifted = np.roll(self.start, 90, axis=1)
        shifted[:110] = self.start[:110]  # The camera moves, the HUD stays fixed.
        wrong = self.write_reference(end=shifted, material_id="dregs")
        prepare_reference(wrong, "dregs", cv2, np, hints=hints)
        self.assertEqual(hints, ["起点和终点画面有差异"])

    def test_recorded_early_input_keeps_the_live_loading_checkpoint(self):
        rows = [{"t_ns": i * 100_000_000, "black_candidate": 1 <= i <= 4, "index": i}
                for i in range(6)]
        first = Report(350_000_000, (), ((("key", 17, False), None, True),))
        resumed = Report(510_000_000, (), ())
        plan = SimpleNamespace(first_ns=0, reports=(first, resumed))
        hints = []
        with patch("material_routes.read_frame", return_value=self.start) as read:
            checks = ReplayChecks(loading_checks(rows, plan, Mock(), cv2, hints=hints))
        self.assertEqual(hints, ["加载时按键偏早"])
        self.assertEqual(read.call_args.args[1], rows[-1])
        with self.assertRaisesRegex(RouteStop, "加载后的画面"):
            checks.require(resumed)
        checks.observe(505_000_000, self.start)
        checks.require(resumed)

    def test_loading_does_not_gate_releases_but_still_checks_mouse_motion(self):
        rows = [{"t_ns": i * 100_000_000, "black_candidate": 1 <= i <= 4, "index": i}
                for i in range(8)]
        up = Report(510_000_000, *decode_report({"kind": "key_up", "scan": 17, "flags": 1}))
        plan = SimpleNamespace(first_ns=0, reports=(up,))
        hints = []
        with patch("material_routes.read_frame", return_value=self.start) as read:
            self.assertEqual(loading_checks(rows, plan, Mock(), cv2, hints=hints), {})
            self.assertEqual(hints, [])
            read.assert_not_called()
            move = Report(750_000_000, *decode_report({
                "kind": "mouse_packet", "relative": True, "button_flags": 2, "button_data": 0, "x": 3, "y": 0,
            }))
            plan.reports = (up, move)
            checks = ReplayChecks(loading_checks(rows, plan, Mock(), cv2))
        checks.require(up)
        with self.assertRaisesRegex(RouteStop, "加载后的画面"):
            checks.require(move)
        checks.observe(690_000_000, self.start)
        checks.require(move)

    def test_loading_checkpoint_blocks_wrong_scene_before_next_input(self):
        frame_rows = [{"t_ns": stamp, "black_candidate": black, "index": index}
                      for index, (stamp, black) in enumerate(((0, False), (NS, True), (2 * NS, False),
                                                            (2_200_000_000, False)))]
        report = Report(2_300_000_000, (), ())
        plan = SimpleNamespace(first_ns=0, reports=(report,))
        with patch("material_routes.read_frame", return_value=self.start):
            checks = ReplayChecks(loading_checks(frame_rows, plan, Mock(), cv2))
        checks.observe(2_200_000_000, self.different)
        with self.assertRaisesRegex(RouteStop, "加载后的画面"):
            checks.require(report)
        checks.observe(2_200_000_000, self.start)
        checks.require(report)

    def test_wait_does_not_sleep_past_deadline_using_time_before_window_guard(self):
        now = 0

        def clock():
            nonlocal now
            now += 10_000
            return now

        def guard():
            nonlocal now
            now += 1_200_000

        def sleep(seconds):
            nonlocal now
            now += round(seconds * NS)

        deadline = 4_000_000
        wait_until(deadline, guard, clock, sleep)
        self.assertGreaterEqual(now, deadline)
        self.assertLess(now - deadline, 20_000)

    def test_precise_wait_keeps_final_millisecond_and_never_dispatches_early(self):
        now = 0
        sleeps = []
        guards = []

        def clock():
            nonlocal now
            now += 1_000
            return now

        def sleep(seconds):
            nonlocal now
            now += round(seconds * NS)
            sleeps.append((seconds, now))

        for deadline in (50_000, 200_000, 900_000, 25_000_000, 125_000_000):
            wait_until(deadline, lambda: guards.append(now), clock, sleep)
            self.assertGreaterEqual(now, deadline)
            self.assertLess(now - deadline, 2_000)
            if deadline < 1_000_000:
                self.assertFalse(sleeps)
            else:
                self.assertEqual(deadline - sleeps[-1][1], 1_000_000)
                self.assertGreaterEqual(guards[-1], sleeps[-1][1])
        self.assertLessEqual(max(interval for interval, _ in sleeps), .004)

    def test_precise_tail_stop_and_focus_loss_never_send(self):
        for error in (RouteCancelled("stop"), GameFocusLost()):
            with self.subTest(reason=type(error).__name__):
                sent = []
                timing = []
                now = 0

                def clock():
                    nonlocal now
                    now += 10_000
                    return now

                def guard():
                    if now >= 800_000:
                        raise error

                with self.assertRaises(type(error)):
                    play_timeline((Report(800_000, (), ()),), 0, guard, sent.append,
                                  timing, clock, lambda _: self.fail("slept in precise tail"))
                self.assertEqual((sent, timing), ([], []))

    def test_short_send_delay_shifts_following_inputs_within_one_frame_budget(self):
        reports = tuple(Report(ns, (), ()) for ns in (0, 1_878_400, 3_506_200, 13_873_400))
        for second_send_delay in (0, 14_130_000):
            with self.subTest(second_send_delay=second_send_delay):
                now = 0
                timing = []
                shift_observer = Mock()

                def clock():
                    nonlocal now
                    now += 10_000
                    return now

                def sleep(seconds):
                    nonlocal now
                    now += round(seconds * NS)

                def send(report):
                    nonlocal now
                    if report is reports[0]:
                        now += 14_130_000
                    elif report is reports[1]:
                        now += second_send_delay

                def play():
                    return play_timeline(reports, 0, Mock(), send, timing, clock, sleep,
                                         shift_budget_ns=MATERIAL_REPLAY_SHIFT_NS, on_shift=shift_observer)

                if second_send_delay:
                    with self.assertRaisesRegex(RoundInterrupted, "第 3 条"):
                        play()
                    self.assertEqual(len(timing), 2)
                else:
                    shift = play()
                    shift_observer.assert_called_once_with(shift)
                    self.assertGreater(shift, 12_000_000)
                    self.assertEqual(len(timing), 4)
                    self.assertAlmostEqual((timing[2][2] - timing[1][2]) / 1e6, 1.6278, delta=.05)

    def test_farm_tolerates_the_shackle_send_delay_but_does_not_send_over_budget_inputs(self):
        reports = tuple(Report(ns, (), ()) for ns in (0, 424_100, 1_878_400))
        for delay in (28_488_700, 50_000_000):
            with self.subTest(delay=delay):
                now = 0
                timing = []
                shift_observer = Mock()

                def clock():
                    nonlocal now
                    now += 10_000
                    return now

                def sleep(seconds):
                    nonlocal now
                    now += round(seconds * NS)

                def send(report):
                    nonlocal now
                    if report is reports[0]:
                        now += delay

                def play():
                    return play_timeline(reports, 0, Mock(), send, timing, clock, sleep,
                                         shift_budget_ns=FARM_REPLAY_SHIFT_NS, on_shift=shift_observer)

                if delay > FARM_REPLAY_SHIFT_NS:
                    with self.assertRaisesRegex(ReplayTimingExceeded, "第 2 条"):
                        play()
                    self.assertEqual(len(timing), 1)
                    shift_observer.assert_not_called()
                else:
                    shift = play()
                    self.assertAlmostEqual(shift / 1e6, 28.1, delta=.05)
                    shift_observer.assert_called_once_with(shift)
                    self.assertEqual(len(timing), 3)
                    self.assertAlmostEqual((timing[2][2] - timing[1][2]) / 1e6, 1.4543, delta=.05)

    def test_demo_trace_deduplicates_cached_frames_and_never_exports_pixels(self):
        import json

        packets, edges = decode_report({"kind": "key_down", "scan": 16, "flags": 0})
        trace = DemoTrace([Report(0, packets, edges), Report(50_000_000, packets, edges)], cv2)
        frame = np.zeros((1080, 1920, 3), np.uint8)
        trace.observe(12_000_000, frame, 1)
        trace.observe(151_000_000, frame, 1)  # same cached WGC frame
        cv2.circle(frame, (963, 321), 10, (255, 205, 182), -1)
        trace.observe(206_000_000, frame, 2)
        frame.fill(0)
        trace.observe(368_000_000, frame, 3)
        trace.observe(NS * 2, frame, 4)  # do not invent coordinates for dropped samples
        result = trace.summary()
        self.assertEqual(result["first_frame_ms"], 12)
        self.assertEqual(len(result["scenes"]), 2)
        self.assertEqual(len(result["q_samples"]), 2)
        self.assertEqual(result["q_samples"][0][:2], (0, 206))
        self.assertIsNotNone(result["q_samples"][0][2])
        self.assertIsNone(result["q_samples"][1][2])
        self.assertLess(len(json.dumps(result)), 300)

    def test_demo_trace_is_bounded_for_held_or_repeated_q(self):
        packets, edges = decode_report({"kind": "key_down", "scan": 16, "flags": 0})
        trace = DemoTrace([Report(i * NS, packets, edges) for i in range(180)], cv2)
        frame = np.zeros((1080, 1920, 3), np.uint8)
        for tick in range(180 * 12):
            trace.observe(tick * NS // 12, frame)
        self.assertEqual(len(trace.views), 30)
        self.assertEqual(len(trace.centers), 16)
        self.assertFalse(trace.windows)

    def test_playback_releases_held_key_on_f10_foreground_loss_and_timing_abort(self):
        packets, edges = decode_report({"kind": "key_down", "scan": 17, "flags": 0})
        report = Report(0, packets, edges)
        plan = SimpleNamespace(folder=self.path, reports=(report,), duration_ns=NS, max_queue_age_ms=0)
        for reason in ("F10", "focus", "focus detected by video", "timing", "timing with no frames"):
            with self.subTest(reason=reason):
                game = Mock(stopped=Event(), info=SimpleNamespace(hwnd=1))
                game.windows.foreground_handle.return_value = 1
                game.send_input.return_value = 1

                def check_stopped():
                    if game.stopped.is_set():
                        raise RouteCancelled("F10")

                def interrupt(reports, origin, guard, send, timing, **_options):
                    guard()
                    send(reports[0])
                    if reason == "F10":
                        game.stopped.set()
                    elif reason == "focus":
                        game.windows.foreground_handle.return_value = 2
                    elif reason == "focus detected by video":
                        evidence.error = GameFocusLost()
                    else:
                        raise ReplayTimingExceeded("输入超时", origin)
                    guard()

                game.guard.side_effect = check_stopped
                evidence = Mock(error=None, died=False, count=int(reason != "timing with no frames"))
                error_type = {"timing": ReplayTimingExceeded, "focus": ReplayFocusLost,
                              "focus detected by video": ReplayFocusLost}.get(reason, RouteStop)
                with patch("replay_route.ReplayVideo", return_value=evidence), \
                     patch("replay_route.play_timeline", side_effect=interrupt), \
                     self.assertRaises(error_type) as failure:
                    play_replay(game, plan, self.path, SimpleNamespace(cv=cv2), {}, Mock(),
                                demo=reason in ("F10", "focus detected by video"))
                if reason == "timing with no frames":
                    self.assertIn("未采集到帧", str(failure.exception))
                game.send.assert_called_once()
                self.assertEqual(game.send.call_args.args[0].data.keyboard.flags, 0x000A)
                evidence.close.assert_called_once()

    def test_focus_recovery_retries_only_while_original_window_is_missing(self):
        info = WindowInfo(1, 2, 0, 0, 1920, 1080, 96)
        moved = WindowInfo(1, 2, 200, 0, 1920, 1080, 96)
        for outcome in ("brief loss", "activated", "retry", "manual", "timeout", "F10", "listener", "moved",
                        "delayed", "accepted without focus"):
            with self.subTest(outcome=outcome):
                now = 0.0
                windows = Mock()
                game = Game(None, windows, info, np, Mock(wraps=Event()), Mock())
                game.listener.is_alive.return_value = True
                windows.current.return_value = None
                windows.foreground_handle.return_value = 2

                def foreground(current):
                    windows.current.return_value = current
                    windows.foreground_handle.return_value = current.hwnd

                def wait(seconds):
                    nonlocal now
                    now += 7.5 if outcome == "delayed" and now == 0. else seconds
                    if outcome == "brief loss" and now >= .1 or outcome == "manual" and now >= 1:
                        foreground(info)
                    if now >= .5:
                        if outcome == "F10":
                            game.stopped.set()
                        elif outcome == "listener":
                            game.listener.is_alive.return_value = False
                        elif outcome == "moved":
                            foreground(moved)

                requests = []

                def activate(*args, **kwargs):
                    requests.append(now)
                    if outcome == "activated" or (outcome == "retry" and len(requests) == 2):
                        foreground(info)
                        return True
                    return outcome == "accepted without focus"

                windows.activate.side_effect = activate
                log = Mock()
                game.stopped.wait.side_effect = wait
                with patch("concord_route.time.monotonic", side_effect=lambda: now):
                    errors = {"timeout": "超时", "F10": "停止", "listener": "监听中断", "moved": "窗口位置",
                              "delayed": "超时", "accepted without focus": "超时"}
                    if outcome in errors:
                        with self.assertRaisesRegex(RouteStop, errors[outcome]):
                            game.recover_focus(log)
                    else:
                        game.recover_focus(log)
                        self.assertIn("回到前台", log.call_args.args[0])
                count = {"brief loss": 0, "retry": 2, "timeout": 3, "accepted without focus": 3}.get(outcome, 1)
                self.assertEqual(windows.activate.call_args_list, [call(1, 2, restore=True)] * count)
                for actual, expected in zip(requests, (7.5,) if outcome == "delayed" else (.4, 2., 5.)):
                    self.assertAlmostEqual(actual, expected, delta=.06)
                if errors.get(outcome) == "超时":
                    self.assertAlmostEqual(now, 8.)
                    self.assertNotIn("已确认魂3回到前台", str(log.call_args_list))
                windows.u.SendInput.assert_not_called()

    def test_activation_result_restore_and_identity_are_independent(self):
        from concord_route import RouteWindows
        for minimized, accepted in ((True, False), (False, True)):
            with self.subTest(minimized=minimized):
                windows = Mock()
                windows.game_pid.return_value = 42
                windows.u.IsIconic.return_value = minimized
                windows.u.SetForegroundWindow.return_value = int(accepted)
                self.assertIs(RouteWindows.activate(windows, 77, 42, restore=True), accepted)
                windows.u.SetForegroundWindow.assert_called_once_with(77)
                if minimized:
                    windows.u.ShowWindowAsync.assert_called_once_with(77, 9)
                else:
                    windows.u.ShowWindowAsync.assert_not_called()
                windows.u.reset_mock()
                windows.game_pid.return_value = 99
                with self.assertRaisesRegex(RouteStop, "已关闭"):
                    RouteWindows.activate(windows, 77, 42, restore=True)
                windows.u.SetForegroundWindow.assert_not_called()
                windows.u.ShowWindowAsync.assert_not_called()
                windows.u.SendInput.assert_not_called()
