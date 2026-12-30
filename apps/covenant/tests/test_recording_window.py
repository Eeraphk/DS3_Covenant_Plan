"""Offline recording and playback guards. No desktop capture, hotkeys or real input."""
from contextlib import ExitStack
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2 as cv
import numpy as np

import capture
import farm_campaign as farm
from farm_evidence import EvidenceReader, MissingReferenceKills
import game_frames
import material_routes as routes


class WindowRecordingTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        parent = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(capture, "DATA", parent))
        stack.enter_context(patch.object(capture, "CAPTURE_COUNTDOWN_SECONDS", 0))
        stack.enter_context(patch.object(capture, "WindowsClient"))
        stack.enter_context(patch.object(capture.Recorder, "start_listeners"))
        stack.enter_context(patch.object(game_frames, "window_capture_bounds", return_value=()))
        self.open = stack.enter_context(patch.object(game_frames.WindowFrameSource, "start", autospec=True))
        self.close = stack.enter_context(patch.object(game_frames.WindowFrameSource, "close", autospec=True))
        self.grab = stack.enter_context(patch.object(game_frames.WindowFrameSource, "grab", autospec=True))
        self.desktop = stack.enter_context(patch("mss.mss"))
        self.coverage = stack.enter_context(patch("game_frames.DesktopGuard.visible", return_value=True))
        self.info = capture.WindowInfo(101, 123, -200, 90, 1920, 1080)
        self.frame = np.full((1080, 1920, 4), (26, 98, 168, 255), dtype=np.uint8)
        self.events = []
        self.target = 2
        self.rec = capture.Recorder(self.notify, "test")
        self.rec.input_listener = Mock()
        self.rec.input_listener.tick.return_value = 10
        self.rec.windows.current.return_value = self.info
        self.rec.windows.foreground_handle.return_value = self.info.hwnd

    def notify(self, kind, payload):
        self.events.append((kind, payload))
        if kind == "progress" and payload["frames"] == self.target:
            self.rec.stop()

    def record(self, purpose="capture"):
        self.rec.run(purpose, {"material_route_id": "dregs"})
        kind, result = self.events[-1]
        self.assertEqual(kind, "done")
        self.assertIsNone(self.rec.target)
        self.assertTrue(self.rec.stop_event.is_set())
        self.close.assert_called_once()
        return result

    def test_f8_uses_client_frames_and_keeps_raw_inputs_across_stale_grabs(self):
        def next_frame(screen, area):
            n = self.grab.call_count
            if n == 1:
                screen.last_grab_ns = 1  # Before Raw Input was armed.
            if n == 2:
                screen.last_grab_ns = time.perf_counter_ns()
                self.rec.enqueue("key_down", scan=32, flags=0, vk=68)
            if n == 3:
                self.rec.enqueue("key_up", scan=32, flags=1, vk=68)
                # Same stamp as n=2. This must not become a new frame.
            if n == 4:
                raise game_frames.WindowFrameStale("late")
            if n >= 5:
                screen.last_grab_ns = time.perf_counter_ns()
            return self.frame
        self.grab.side_effect = next_frame
        result = self.record()
        self.assertIsNone(result["error"])
        meta = result["meta"]
        self.assertEqual(meta["status"], "complete")
        self.assertEqual(meta["metadata"]["capture_source"], "wgc")
        self.assertEqual(meta["counts"]["frame"], 2)
        self.assertEqual(self.grab.call_count, 5)
        self.desktop.assert_not_called()
        folder = Path(result["path"])
        def rows(name):
            return [json.loads(line) for line in (folder / name).read_text(encoding="utf-8").splitlines()]
        first, last = rows("frames.jsonl")
        self.assertLess(0, first["t_ns"])
        self.assertLess(first["t_ns"], last["t_ns"])
        self.assertEqual([r["kind"] for r in rows("inputs.jsonl")], ["key_down", "key_up"])
        preview = cv.imdecode(np.fromfile(str(folder / "preview.png"), np.uint8), cv.IMREAD_COLOR)
        np.testing.assert_array_equal(preview, self.frame[:, :, :3])

    def test_desktop_only_on_startup_failure_and_with_warning(self):
        self.open.side_effect = game_frames.WindowFrameError("test error")
        desktop = self.desktop.return_value.__enter__.return_value
        desktop.grab.return_value = self.frame
        self.target = 1
        result = self.record("test")
        self.assertIsNone(result["error"])
        self.assertEqual(result["meta"]["metadata"]["capture_source"], "desktop")
        self.assertTrue(any("无遮挡" in v for k, v in self.events if k == "status"))
        desktop.grab.assert_called_once_with({"left": -200, "top": 90, "width": 1920, "height": 1080})

    def test_short_of_two_gib_does_not_start_a_new_recording(self):
        with patch("capture.shutil.disk_usage", return_value=Mock(free=2*capture.MIN_FREE_BYTES - 1)):
            self.rec.run("capture", {"material_route_id": "dregs"})
        kind, result = self.events[-1]
        self.assertEqual(kind, "done")
        self.assertIsNone(result["path"])
        self.assertIn("2 GiB", result["error"])
        self.open.assert_not_called()
        self.rec.input_listener.tick.assert_not_called()
        self.assertFalse(list(capture.DATA.iterdir()))

    def test_below_one_gib_during_capture_never_publishes_a_complete_route(self):
        free = [Mock(free=3*capture.MIN_FREE_BYTES), Mock(free=capture.MIN_FREE_BYTES - 1)]
        with patch("capture.shutil.disk_usage", side_effect=free):
            result = self.record()
        self.assertNotEqual(result["meta"]["status"], "complete")
        self.assertEqual(result["meta"]["counts"]["frame"], 0)
        self.assertFalse(result["meta"]["video_verified"])
        self.grab.assert_not_called()

    def test_failed_codec_readback_never_arms_a_real_recording(self):
        self.target = 1
        def next_frame(screen, area):
            screen.last_grab_ns = time.perf_counter_ns()
            return self.frame
        self.grab.side_effect = next_frame
        with patch.object(cv, "VideoCapture") as decoder:
            decoder.return_value.isOpened.return_value = False
            result = self.record()
        self.rec.input_listener.tick.assert_not_called()
        self.assertIn("编码", result["error"])
        self.assertIsNone(result["path"])
        self.assertEqual(list(capture.DATA.iterdir()), [])

    def test_manual_stop_during_startup_never_arms(self):
        self.open.side_effect = lambda *_: self.rec.stop()
        self.assertIsNone(self.record()["path"])
        self.rec.input_listener.tick.assert_not_called()
        self.grab.assert_not_called()
        self.desktop.assert_not_called()

    def test_focus_changed_during_startup_never_arms(self):
        self.rec.windows.current.side_effect = [self.info, None]
        result = self.record()
        self.assertIsNone(result["path"])
        self.assertIn("失焦", result["error"])
        self.grab.assert_not_called()
        self.desktop.assert_not_called()

    def test_geometry_change_discards_inflight_frame(self):
        def grab(screen, area):
            screen.last_grab_ns = time.perf_counter_ns()
            self.rec.windows.current.return_value = replace(self.info, x=0)
            return self.frame
        self.grab.side_effect = grab
        result = self.record()
        self.assertEqual(result["meta"]["counts"]["frame"], 0)
        self.assertNotEqual(result["meta"]["status"], "complete")
        self.desktop.assert_not_called()

    def test_lost_window_during_session_never_falls_back(self):
        self.grab.side_effect = game_frames.WindowFrameError("window closed")
        result = self.record()
        self.assertIn("window closed", result["error"])
        self.assertEqual(result["meta"]["counts"]["frame"], 0)
        self.desktop.assert_not_called()


class RecordingReferenceTests(TestCase):
    def test_dregs_corner_overlay_does_not_replace_the_two_sided_scene_check(self):
        live = np.random.default_rng(9).integers(0, 256, (1080, 1920, 3), dtype=np.uint8)
        recorded = live.copy()
        recorded[626:, 1445:] = (10, 15, 35)
        regions = routes.MATERIAL_START_REGIONS["dregs"]
        reference = routes.scene(recorded, cv, regions)
        self.assertTrue(routes.matches_scene(reference, routes.scene(live, cv, regions), cv))
        landing = routes.material_landing("dregs", cv, recorded)
        self.assertTrue(landing(live))
        for side in (slice(None, 900), slice(1080, None)):
            shifted = live.copy()
            shifted[:, side] = np.roll(live[:, side], 90, axis=1)
            self.assertFalse(landing(shifted))
            self.assertFalse(routes.matches_scene(reference, routes.scene(shifted, cv, regions), cv))

    def test_reference_missing_soul_evidence_is_distinct_from_bad_files(self):
        reader = EvidenceReader.__new__(EvidenceReader)
        reader.kill_events = Mock(return_value=[(0, None, False)])
        with self.assertRaises(MissingReferenceKills):
            reader.calibrate_kills([None], Mock())
        self.assertIsNone(reader.expected_kills)

    def test_only_approved_custom_may_use_live_evidence_without_reference_kills(self):
        for custom, failure, allowed in (
                (True, MissingReferenceKills("missing"), True),
                (False, MissingReferenceKills("missing"), False),
                (True, farm.RouteStop("bad file"), False),
                (True, farm.RouteCancelled("F10"), False)):
            with self.subTest(custom=custom, error=failure), ExitStack() as stack:
                route = farm.FarmRoute("dregs", None, {"outbound": 1, "inbound": 2}, None,
                                       approved_custom=custom)
                job = farm.FarmJob((route,), 1, Mock())
                game, log = Mock(), Mock()
                game.stopped.is_set.return_value = False
                for name in ("open_battle_recording", "load_calibrated_vision", "Recovery", "load_leg",
                             "battle_kill_frames", "same_firelink_arrival"):
                    stack.enter_context(patch.object(farm, name))
                stack.enter_context(patch.object(farm, "validate_material_travel",
                                                 return_value={"inbound": Mock(), "outbound": Mock()}))
                stack.enter_context(patch.object(farm, "prepare_material_farm",
                                                 return_value=(Mock(first_ns=0, duration_ns=10), None, {}, None)))
                samples = stack.enter_context(patch.object(farm, "FarmSamples"))
                samples.return_value.load.return_value.calibrate_kills.side_effect = failure
                # Deliberately stop before entering any map.
                reset = stack.enter_context(patch.object(job.watch, "reset", side_effect=farm.RouteCancelled("ready")))
                error = farm.RouteCancelled if allowed or isinstance(failure, farm.RouteCancelled) else farm.RouteRepairError
                with self.assertRaisesRegex(error, "ready" if allowed else str(failure)):
                    farm.run_campaign(game, job, None, cv, log)
                self.assertEqual(reset.called, allowed)
                self.assertEqual(any("按本轮实际画面" in call.args[0] for call in log.call_args_list), allowed)
                job.progress.commit.assert_not_called()
                game.tap.assert_not_called()
