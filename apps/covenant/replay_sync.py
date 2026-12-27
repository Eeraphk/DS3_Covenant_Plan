"""Bounded playback-clock adjustment during uninterrupted straight runs only."""

from collections import deque
from dataclasses import dataclass, field
from queue import Full, Queue
import threading
import time


MS = 1_000_000
MIN_RUN_NS = 240 * MS
MIN_GAP_NS = 90 * MS
MAX_GAP_NS = 300 * MS
LEAD_NS = 30 * MS
PER_GAP_NS = 150 * MS
PER_ROUND_NS = 220 * MS
MAX_CHANGES = 2


def straight_intervals(reports, scan_codes):
    """Map each straight run's ending report to the report that started it.

    Ignore keyboard auto-repeat only when measuring a hold. All reports still
    reach the dispatcher. Even a small camera move starts a different window.
    """
    forward = ("key", scan_codes["w"], False)
    sprint = ("key", scan_codes["space"], False)
    allowed = {forward, sprint}
    held = set()
    eligible = {}
    start = None
    for index, report in enumerate(reports):
        if start is not None:
            if len(report.edges) == 1 and len(report.packets) == 1:
                key, _, down = report.edges[0]
                if down and key in held and report.packets[0].kind == 1:
                    continue
            if report.ns - reports[start].ns >= MIN_RUN_NS:
                eligible[index] = start
        for key, _, down in report.edges:
            if down:
                held.add(key)
            else:
                held.discard(key)
        start = index if forward in held and held <= allowed else None
    return eligible


def frame_step(first, second):
    """WGC timestamps use 100 ns ticks. Never compare their epoch with Python's."""
    elapsed = second[0] - first[0]
    native = (second[1] - first[1]) * 100
    if min(elapsed, native) <= 0 or abs(elapsed - native) > 45 * MS:
        return 0
    return min(elapsed, native)


@dataclass
class RunWindow:
    index: int
    start: int
    end: int
    history: deque = field(default_factory=lambda: deque(maxlen=3))
    last: tuple | None = None
    pending: tuple | None = None
    result: dict | None = None

    def observe(self, now, ticks, pixels):
        """On the capture thread only retain a few references to owned WGC frames."""
        if not self.start <= now < self.end - LEAD_NS:
            return None
        if not isinstance(ticks, int) or ticks <= 0:
            self.history.clear()
            self.last = self.pending = None
            return None
        frame = (now, ticks, pixels)
        prev, self.last = self.last, frame
        if prev is None:
            return None
        step = frame_step(prev, frame)
        if not step or max(now - prev[0], (ticks - prev[1]) * 100) > MAX_GAP_NS:
            self.history.clear()
            self.pending = None
            return None
        if step >= MIN_GAP_NS:
            self.pending = None
            if self.history:
                pre = min(self.history, key=lambda f: abs(prev[0] - f[0] - 85 * MS))
                if 40 * MS <= frame_step(pre, prev) and prev[0] - pre[0] <= 140 * MS:
                    self.pending = (pre, prev, frame)
            self.history.clear()
            return None
        if not self.history or prev[0] - self.history[-1][0] >= 32 * MS:
            self.history.append(prev)
        if self.pending and now - self.pending[2][0] >= 60 * MS:
            candidate, self.pending = self.pending, None
            if now - candidate[2][0] <= 140 * MS and frame_step(candidate[2], frame) >= 40 * MS:
                return (*candidate, frame)
        return None


def estimate_pause(frames):
    """Estimate *time* lost. A capture gap with normal scene progress contributes zero."""
    import cv2 as cv
    import numpy as np

    # Keep only scenery. Ignore the avatar, HUD, item bar and soul balance.
    lut = np.rint(255 * (np.arange(256) / 255) ** .52).astype(np.uint8)

    def thumbnail(frame):
        green = frame[2::4, 2::4, 1].copy()
        return cv.LUT(cv.GaussianBlur(green, (3, 3), .65), lut)

    pre, start, end, post = (thumbnail(f[2]) for f in frames)
    if start.shape != (270, 480):
        return None
    mask = np.zeros_like(start)
    mask[40:243, 17:465] = 255
    mask[135:, :130] = mask[58:, 168:311] = mask[221:, 357:] = 0
    points = cv.goodFeaturesToTrack(start, 96, .006, 10, mask=mask, blockSize=7)
    if points is None or len(points) < 30:
        return None

    def track(a, b, src):
        dst, found, err = cv.calcOpticalFlowPyrLK(a, b, src, None, winSize=(17, 17), maxLevel=2)
        back, valid, _ = cv.calcOpticalFlowPyrLK(b, a, dst, None, winSize=(17, 17), maxLevel=2)
        consistent = np.linalg.norm((back - src).reshape(-1, 2), axis=1) < 1.25
        return dst, consistent & ((found & valid).ravel() != 0) & (err.ravel() < 15)

    earlier, a = track(start, pre, points)
    across, b = track(start, end, points)
    later, c = track(end, post, across)
    before = (points - earlier).reshape(-1, 2) * (1e9 / (frames[1][0] - frames[0][0]))
    after = (later - across).reshape(-1, 2) * (1e9 / (frames[3][0] - frames[2][0]))
    speed = np.linalg.norm((before + after) * .5, axis=1)
    # Movement often resumes slowly. Require real movement in the same direction on
    # both sides, not the same speed. Stationary images cannot qualify as recovery.
    v1 = np.linalg.norm(before, axis=1)
    v2 = np.linalg.norm(after, axis=1)
    same = (before * after).sum(axis=1) > .85 * v1 * v2
    good = a & b & c & same & (np.minimum(v1, v2) > 18)
    if good.sum() < 30:
        return None
    # Only a scalar leaves the estimator. Never compare with a route position or steer.
    gap = frame_step(frames[1], frames[2])
    travel = np.linalg.norm((across - points).reshape(-1, 2), axis=1)
    median, upper = np.percentile(travel[good] / speed[good] * 1e9, [50, 75])
    if not MIN_GAP_NS <= gap <= MAX_GAP_NS or not 0 <= median <= upper < gap * .20:
        return None
    # Reserve at least one normal 60 Hz frame and leave margin for delayed delivery.
    amount = min(PER_GAP_NS, int(.70 * (gap - max(median, 1e9 / 60))))
    return dict(gap_ns=gap, progress_ns=int(median), shift_ns=amount,
                received_ns=frames[1][0], features=int(good.sum()))


class ReplaySync:
    """One battle. Only the input thread can spend the independent time budget."""

    def __init__(self, eligible):
        self.eligible = eligible
        # Open immediately after the starting report, before the first repeat.
        self.starts = {start + 1: end for end, start in eligible.items()}
        self.window = None
        self.jobs = Queue(maxsize=1)
        self.thread = threading.Thread(target=self._measure, name="replay-clock", daemon=True)
        self.stopped = threading.Event()
        self.events = []
        self.total = 0
        self.candidates = self.errors = 0

    def start(self, screen):
        self.thread.start()
        screen.replay_sync = self

    def close(self, screen):
        if screen.replay_sync is self:
            screen.replay_sync = None
        self.window = None
        self.stopped.set()
        try:
            self.jobs.put_nowait(None)
        except Full:
            pass
        self.thread.join(timeout=.2)

    def arm(self, index, start, end):
        if (len(self.events) < MAX_CHANGES and self.total < PER_ROUND_NS
                and end - start >= MIN_RUN_NS and not self.stopped.is_set()):
            self.window = RunWindow(index, start, end)

    def offer(self, received, ticks, pixels):
        window = self.window
        if window is None or window.result is not None:
            return
        frames = window.observe(received, ticks, pixels)
        if frames:
            self.candidates += 1
            try:
                self.jobs.put_nowait((window, frames))
            except Full:
                pass  # Never block the capture callback on optional measurements.

    def _measure(self):
        while not self.stopped.is_set():
            job = self.jobs.get()
            if job is None:
                return
            window, frames = job
            try:
                if self.window is window and time.perf_counter_ns() < window.end - LEAD_NS:
                    result = estimate_pause(frames)
                    if result and self.window is window and time.perf_counter_ns() < window.end - LEAD_NS:
                        window.result = result
            except Exception:
                # Bad or missing visual evidence cannot interrupt a normal replay.
                self.errors += 1
            finally:
                del job, window, frames

    def take(self, index, origin, now):
        window, self.window = self.window, None
        if (window is None or window.index != index or now >= window.end
                or not window.result or self.stopped.is_set()):
            return 0
        amount = min(window.result["shift_ns"], PER_GAP_NS, PER_ROUND_NS - self.total)
        if amount <= 0 or len(self.events) >= MAX_CHANGES:
            return 0
        event = dict(window.result, report=index, shift_ns=amount)
        event["at_ns"] = event.pop("received_ns") - origin
        self.events.append(event)
        self.total += amount
        return amount

    def summary(self):
        return dict(intervals=len(self.eligible), candidates=self.candidates, errors=self.errors,
                    total_ns=self.total, events=self.events)


def effective_timing(timing, events):
    """Keep original report times for comparisons and remove intentional waits from latency."""
    if not events:
        return timing
    increments = {e["report"]: e["shift_ns"] for e in events}
    adjusted = []
    offset = 0
    for index, due, sent, returned in timing:
        offset += increments.get(index, 0)
        adjusted.append((index, due, sent - offset, returned - offset))
    return adjusted
