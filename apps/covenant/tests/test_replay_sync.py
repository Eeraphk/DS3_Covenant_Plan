"""Only fake clocks, arrays and dispatchers. Never open the game or send real inputs."""

from pathlib import Path
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from concord_route import SCAN_CODES, RouteCancelled
from game_frames import WindowFrameSource
import replay_route as replay
from replay_sync import (
    MS, PER_GAP_NS, PER_ROUND_NS, ReplaySync, RunWindow, effective_timing,
    estimate_pause, straight_intervals,
)


def key(ms, name, up=False):
    row = dict(kind="key_up" if up else "key_down", scan=SCAN_CODES[name], flags=int(up))
    return replay.Report(ms * MS, *replay.decode_report(row))


def mouse(ms, flags=0):
    row = dict(kind="mouse_packet", relative=True, x=3, y=-2, button_flags=flags, button_data=0)
    return replay.Report(ms * MS, *replay.decode_report(row))


def evidence(ms=100):
    return dict(received_ns=100 * MS, shift_ns=ms * MS, gap_ns=180 * MS, progress_ns=16 * MS, features=70)


def stamps(ms, image):
    return ms * MS, 12345678 + ms * 10000, image


class DetectionTests(unittest.TestCase):
    def test_only_uninterrupted_forward_holds(self):
        rows = [key(0, "w"), key(260, "space"), mouse(520), key(530, "a"),
                key(950, "a", True), mouse(1210, 1), mouse(1700, 2), key(1750, "w", True),
                key(2400, "space", True), key(2900, "s"), key(3700, "s", True)]
        self.assertEqual(straight_intervals(rows, SCAN_CODES), {1: 0, 2: 1, 5: 4})
        for action in ("a", "s", "d", "q", "shift", "r"):
            self.assertFalse(straight_intervals([key(0, "w"), key(30, action),
                                                 key(500, action, True)], SCAN_CODES))
        self.assertFalse(straight_intervals([key(0, "w"), mouse(120), mouse(230),
                                             key(330, "w", True)], SCAN_CODES))

    def test_auto_repeat_does_not_cut_a_run_or_bridge_any_real_action(self):
        for hold in ("w", "space"):
            rows = [key(0, "w"), key(45, "space")]
            rows.extend(key(t, hold) for t in range(70, 600, 31))
            rows.extend([mouse(600), key(680, hold), key(790, "space", True), key(850, "w", True)])
            self.assertEqual(straight_intervals(rows, SCAN_CODES), {len(rows) - 4: 1})
        for interrupt in (mouse(190), mouse(190, 1), key(190, "d"), key(190, "w", True),
                          key(190, "space"), key(190, "r")):
            rows = [key(0, "w"), key(100, "w"), interrupt, key(280, "w"), mouse(400)]
            self.assertFalse(straight_intervals(rows, SCAN_CODES))

    def test_gap_must_be_inside_one_run_and_seen_by_both_clocks(self):
        frames = [stamps(t, t) for t in (0, 40, 80, 260, 290, 330)]
        def run(sequence, start=0, end=500):
            window = RunWindow(1, start * MS, end * MS)
            return [found for row in sequence if (found := window.observe(*row))]
        self.assertEqual([f[2] for f in run(frames)[0]], [0, 80, 260, 330])
        self.assertFalse(run(frames, start=60))
        self.assertFalse(run(frames, end=354))
        self.assertFalse(run(frames[:-1]))
        for ticks in (None, 0, -1, frames[2][1], frames[2][1] + 200000):
            invalid = frames[:3] + [(260 * MS, ticks, 260)] + frames[4:]
            self.assertFalse(run(invalid))
        for times in [(0, 40, 80, 99, 160), (0, 40, 80, 390, 451), (0, 40, 80, 260, 360, 450)]:
            self.assertFalse(run([stamps(t, None) for t in times]))

    def test_temporal_motion_rejects_lost_capture_frames_stillness_and_reversal(self):
        source = np.random.default_rng(55).integers(0, 255, (270, 480), dtype=np.uint8)
        def analyze(offsets, scene=source):
            frames = []
            for t, d in zip((0, 80, 260, 340), offsets):
                # Only green pixels on the sampling grid are read.
                image = np.zeros((1080, 1920, 4), dtype=np.uint8)
                image[2::4, 2::4, 1] = np.roll(scene, d, axis=1)
                frames.append(stamps(t, image))
            return estimate_pause(frames)
        result = analyze([0, 4, 5, 9])
        self.assertGreater(result["shift_ns"], 90 * MS)
        self.assertLess(result["shift_ns"], 125 * MS)
        self.assertIsNone(analyze([0, 4, 13, 17]))
        self.assertIsNone(analyze([0, 4, 5, 5]))
        self.assertIsNone(analyze([0, 4, 5, 1]))
        self.assertIsNone(analyze([0, 4, 5, 9], np.zeros_like(source)))

    def test_worker_uses_only_finished_same_window_results_and_detaches(self):
        screen = SimpleNamespace(replay_sync=None)
        sync = ReplaySync({1: 0, 2: 1, 3: 2})
        ready, unblock, measured = Event(), Event(), Event()
        def calculate(frames):
            ready.set()
            unblock.wait(2)
            return evidence()

        def offer(start):
            for t in (0, 40, 80, 260, 290, 330):
                sync.offer(*stamps(start + t, None))

        with patch("replay_sync.time.perf_counter_ns", return_value=0), \
                patch("replay_sync.estimate_pause", side_effect=calculate) as estimator:
            sync.start(screen)
            try:
                sync.arm(1, 0, 500 * MS)
                offer(0)
                self.assertTrue(ready.wait(2))
                self.assertEqual(sync.take(1, 0, 490 * MS), 0)
                sync.arm(2, 500 * MS, 1000 * MS)
                estimator.side_effect = lambda frames: measured.set() or None
                offer(500)
                unblock.set()
                self.assertTrue(measured.wait(2))
                self.assertEqual(sync.take(2, 0, 990 * MS), 0)
            finally:
                unblock.set()
                sync.close(screen)
        self.assertIsNone(screen.replay_sync)
        self.assertFalse(sync.thread.is_alive())

    def test_fault_in_optional_observer_does_not_break_capture(self):
        source = WindowFrameSource.__new__(WindowFrameSource)
        source.ready, source.closed = Event(), Event()
        source.info, source.bounds = SimpleNamespace(width=12, height=8), ()
        sync = ReplaySync({1: 0})
        source.replay_sync = sync
        frame = SimpleNamespace(width=12, height=8, frame_buffer=np.ones((8, 12, 4), dtype=np.uint8))
        with patch.object(sync, "offer", side_effect=RuntimeError):
            source.on_frame_arrived(frame, None)
        self.assertTrue(source.ready.is_set())
        self.assertIsNone(source.replay_sync)
        self.assertTrue(sync.stopped.is_set())
        self.assertTrue(source.grab(None).all())


class TimelineTests(unittest.TestCase):
    def test_gap_across_space_repeats_only_delays_the_turn_and_following_inputs(self):
        # The fifth dregs run stalled around 2 s, during a stream of space repeats.
        rows = [key(0, "w"), key(508, "w"), key(538, "space")]
        rows += [key(t, "space") for t in range(1050, 3183, 31)]
        turn = len(rows)
        rows.extend([mouse(3184), mouse(3193), key(3200, "space", True), key(3210, "w", True)])
        sync = ReplaySync(straight_intervals(rows, SCAN_CODES))
        self.assertEqual(sync.eligible, {2: 0, turn: 2})
        now, sent, timing = 0, [], []
        samples = iter((1925, 1961, 1997, 2215, 2253, 2288))
        sample = next(samples)
        def wait(deadline, *_):
            nonlocal now, sample
            self.assertGreaterEqual(deadline, now)
            while sample is not None and sample * MS <= deadline:
                self.assertEqual(sync.window.index, turn)
                if sync.window.observe(*stamps(sample, sample)):
                    sync.window.result = evidence(141)
                sample = next(samples, None)
            now = deadline
        with patch.object(replay, "wait_until", side_effect=wait):
            delta = replay.play_timeline(rows, 0, Mock(), sent.append, timing, lambda: now, sync=sync)
        self.assertEqual(delta, 141 * MS)
        self.assertEqual(sync.events[0]["report"], turn)
        self.assertEqual([id(r) for r in sent], [id(r) for r in rows])
        for i, due, t, _ in timing:
            self.assertEqual(t - due, delta if i >= turn else 0)
        self.assertTrue(all(t == due for _, due, t, _ in effective_timing(timing, sync.events)))

    def test_preserves_packets_and_relative_schedule_and_limits_total(self):
        reports = [key(0, "w"), key(500, "space"), key(950, "space", True),
                   key(1450, "w", True), mouse(1500), mouse(1510), key(1600, "a"), key(1692, "a", True)]
        sync = ReplaySync(straight_intervals(reports, SCAN_CODES))
        sent, shifts, timing = [], [], []
        now = 0
        def wait(deadline, *args):
            nonlocal now
            now = deadline
            if sync.window:
                sync.window.result = evidence(190)

        with patch.object(replay, "wait_until", side_effect=wait):
            shift = replay.play_timeline(reports, 0, Mock(), sent.append, timing, lambda: now,
                                         sync=sync, on_shift=shifts.append)
        self.assertEqual((shift, shifts), (PER_ROUND_NS, [PER_GAP_NS, PER_ROUND_NS]))
        self.assertEqual(len(sync.events), 2)
        self.assertEqual([id(r) for r in sent], [id(r) for r in reports])
        self.assertEqual([t[2] // MS for t in timing],
                         [0, 650, 1170, 1670, 1720, 1730, 1820, 1912])
        adjusted = effective_timing(timing, sync.events)
        self.assertTrue(all(sent == due == end for _, due, sent, end in adjusted))
        self.assertEqual(timing[-1][2], 1912 * MS)

    def test_no_evidence_and_late_results_never_shift_a_deadline(self):
        sync = ReplaySync({1: 0})
        sync.arm(1, 0, 500 * MS)
        self.assertEqual(sync.take(1, 0, 470 * MS), 0)
        sync.arm(1, 0, 500 * MS)
        sync.window.result = evidence()
        self.assertEqual(sync.take(1, 0, 501 * MS), 0)
        self.assertEqual(sync.total, 0)

    def test_send_lateness_is_still_guarded_by_its_own_budget(self):
        reports = [key(0, "w"), key(500, "w", True), mouse(510)]
        for budget in (0, 16):
            now = 0
            sync, timing = ReplaySync({1: 0}), []
            def wait(deadline, *args):
                nonlocal now
                now = deadline + (12 * MS if deadline == 610 * MS else 0)
                if sync.window:
                    sync.window.result = evidence()

            def play():
                return replay.play_timeline(reports, 0, Mock(), Mock(), timing, lambda: now,
                                            sync=sync, shift_budget_ns=budget * MS)

            with patch.object(replay, "wait_until", side_effect=wait):
                if budget:
                    self.assertEqual(play(), 112 * MS)
                else:
                    with self.assertRaises(replay.ReplayTimingExceeded):
                        play()
            self.assertEqual(sync.total, 100 * MS)

    def test_stop_arriving_during_pre_dispatch_checks_blocks_the_next_packet(self):
        game = Mock(stopped=Event(), info=SimpleNamespace(hwnd=4))
        game.windows.foreground_handle.return_value = 4
        game.send_input.return_value = 1
        video = Mock(error=None, died=False, count=2)
        plan = SimpleNamespace(folder=Path("example"), reports=[key(0, "w"), key(500, "space")],
                               duration_ns=500 * MS, max_queue_age_ms=0)
        def check(report):
            if report is plan.reports[1]:
                game.stopped.set()
        with patch.object(replay, "ReplayVideo", return_value=video), \
             patch.object(replay.ReplayChecks, "require", side_effect=check), \
             patch.object(replay, "wait_until"), self.assertRaises(RouteCancelled):
            replay.play_replay(game, plan, None, SimpleNamespace(cv=None), {}, Mock())
        game.send_input.assert_called_once()
        game.send.assert_called_once()
        video.close.assert_called_once()

    def test_stop_inside_native_call_releases_held_keys_and_sends_no_next_packet(self):
        game = Mock(stopped=Event(), info=SimpleNamespace(hwnd=4))
        game.windows.foreground_handle.return_value = 4
        video = Mock(error=None, died=False, count=2)
        plan = SimpleNamespace(folder=Path("example"), reports=[key(0, "w"), key(30, "space"),
                               key(120, "space"), mouse(580)], duration_ns=580 * MS, max_queue_age_ms=0)
        def stop_during_call(count, *_):
            self.assertFalse(game.stopped.is_set())
            if game.send_input.call_count == 2:
                game.stopped.set()
            return count
        game.send_input.side_effect = stop_during_call
        def guard():
            if game.stopped.is_set():
                raise RouteCancelled("F10")
        game.guard.side_effect = guard
        with patch.object(replay, "ReplayVideo", return_value=video), \
             patch.object(replay, "wait_until"), self.assertRaises(RouteCancelled):
            replay.play_replay(game, plan, None, SimpleNamespace(cv=None), {}, Mock())
        self.assertEqual(game.send_input.call_count, 2)
        self.assertEqual(game.send.call_count, 2)
        video.close.assert_called_once()

    def test_stop_death_or_focus_loss_during_shift_releases_key_and_detaches(self):
        for case, error in (("stop", RouteCancelled), ("focus", replay.ReplayFocusLost),
                            ("died", replay.RoundInterrupted)):
            with self.subTest(case=case):
                screen = WindowFrameSource.__new__(WindowFrameSource)
                game = Mock(stopped=Event(), screen=screen, info=SimpleNamespace(hwnd=4))
                game.windows.foreground_handle.return_value = 4
                game.send_input.return_value = 1
                video = Mock(error=None, died=False, count=2)
                plan = SimpleNamespace(folder=Path("example"), reports=[key(0, "w"), key(500, "w", True)],
                                       duration_ns=500 * MS, max_queue_age_ms=0)
                def wait(deadline, guard, *args):
                    sync = screen.replay_sync
                    if sync.window:
                        sync.window.result = evidence()
                    if sync.total:
                        if case == "stop":
                            game.stopped.set()
                            game.guard.side_effect = RouteCancelled("F10")
                        elif case == "died":
                            video.died = True
                        else:
                            game.windows.foreground_handle.return_value = 8
                        guard()

                with patch.object(replay, "ReplayVideo", return_value=video), \
                        patch.object(replay, "wait_until", side_effect=wait), self.assertRaises(error):
                    replay.play_replay(game, plan, None, SimpleNamespace(cv=None), {}, Mock(), sync_time=True)
                game.send_input.assert_called_once()
                game.send.assert_called_once()
                video.close.assert_called_once()
                self.assertIsNone(screen.replay_sync)
