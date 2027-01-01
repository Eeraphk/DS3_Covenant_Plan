"""DS3 route evidence recorder. No game input injection; no process memory/save access.

The --self-test path imports only the standard library and never opens a display,
installs hooks, captures a frame, or monitors physical input.
"""
from __future__ import annotations

import argparse
from contextlib import suppress
import ctypes
import dataclasses
import datetime as dt
import importlib.metadata
import json
from math import isfinite
import os
from pathlib import Path
import queue
import shutil
import sys
import threading
import time
import unittest
import tempfile

from hotkeys import RecordingFilter, ShortcutState
from game_frames import WindowFrameSource, WindowFrameStale, open_game_screen

APP_DIR = Path(__file__).resolve().parent


def route_home(value):
    """Resolve the selected installation's writable state, never its program files."""
    if value is None:
        return APP_DIR
    root = Path(value)
    if not root.is_absolute() or not (root / "data").is_dir():
        raise ValueError("路线资料目录无效，请检查 DS3_ROUTE_HOME 和其中的 data 目录。")
    return root.resolve()


BASE = route_home(os.environ.get("DS3_ROUTE_HOME"))
DATA = BASE / "data"
APP_TITLE = "誓约胜利之剑"
TARGET_EXE = "darksoulsiii.exe"
MAX_MINUTES = 30
MAX_SECONDS = MAX_MINUTES * 60
MATERIAL_CLIP_SECONDS = 180
TRAVEL_CLIP_SECONDS = 90
FPS = 12
GEOMETRY = (1920, 1080, 96)
CAPTURE_COUNTDOWN_SECONDS = 3
MIN_FREE_BYTES = 1024 ** 3
MATERIALS = {
    "约定之证（耳朵）": 30,
    "太阳徽章": 30,
    "枷锁脊椎骨": 30,
    "狼血剑草": 30,
    "发青舌头": 10,
    "人心沉淀物": 10,
}


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def read_user_json(path):
    def number(text):
        value = float(text)
        if not isfinite(value):
            raise ValueError("记录中的数字超出范围")
        return value

    return json.loads(path.read_text(encoding="utf-8-sig"), parse_float=number, parse_constant=number)


def atomic_json(path, value):
    # A fixed .tmp may be a recovery copy from an interrupted earlier save.
    tmp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                      dir=path.parent, prefix=".ds3-", suffix=".tmp", delete=False)
    try:
        with tmp as f:
            json.dump(value, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp.name, path)
    except BaseException:
        with suppress(OSError):
            Path(tmp.name).unlink()
        raise


@dataclasses.dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    pid: int
    x: int
    y: int
    width: int
    height: int
    dpi: int = 96

    @property
    def rect(self):
        return (self.x, self.y, self.width, self.height)


class CaptureGate:
    """Sticky stop gate: losing focus once requires an explicit new session."""
    def __init__(self, expected, started_ns, seconds=MAX_SECONDS):
        self.expected = expected
        self.started_ns = started_ns
        self.limit_ns = min(max(float(seconds), 0), MAX_SECONDS) * 1e9
        self.reason = None

    def allow(self, now_ns, observed, free_bytes):
        if self.reason:
            return False
        if now_ns < self.started_ns:
            self.reason = "clock_error"
        elif now_ns - self.started_ns >= self.limit_ns:
            self.reason = "duration_limit"
        elif observed is None or (observed.hwnd, observed.pid) != (self.expected.hwnd, self.expected.pid):
            self.reason = "focus_lost"
        elif observed.rect != self.expected.rect or observed.dpi != self.expected.dpi:
            self.reason = "window_changed"
        elif free_bytes < MIN_FREE_BYTES:
            self.reason = "low_disk"
        return self.reason is None


def acquire_guarded(gate, observe, free_bytes, capture, clock=time.perf_counter_ns, stopped=lambda: False):
    """The real capture path and tests share this pre/post observation barrier."""
    begin = clock()
    if stopped() or not gate.allow(begin, observe(), free_bytes):
        return None
    frame = capture()
    end = clock()
    if stopped() or not gate.allow(end, observe(), free_bytes):
        return None
    return frame, begin, end


class BlackFrameWatch:
    """Short preflight screen check; long capture timeout preserves loading/recovery."""
    def __init__(self, purpose):
        self.purpose = purpose
        self.limit_ns = (2 if purpose == "test" else 60) * 1_000_000_000
        self.since_ns = None

    def observe(self, black, now_ns):
        if not black:
            self.since_ns = None
            return None
        if self.since_ns is None:
            self.since_ns = now_ns
        if now_ns - self.since_ns >= self.limit_ns:
            return "black_screen" if self.purpose == "test" else "black_screen_timeout"
        return None


class SessionFiles:
    """Append-only, timestamped evidence and an atomic final manifest."""
    def __init__(self, root, purpose, info, metadata, started_ns):
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        self.path = root / ("route_" + stamp)
        self.path.mkdir(parents=True, exist_ok=False)
        self.started_ns = started_ns
        self.frames = (self.path / "frames.jsonl").open("w", encoding="utf-8", buffering=1)
        self.inputs = (self.path / "inputs.jsonl").open("w", encoding="utf-8", buffering=65536)
        self.counts = {"frame": 0, "key_down": 0, "key_up": 0, "mouse_down": 0,
                       "mouse_up": 0, "mouse_move": 0, "mouse_scroll": 0,
                       "mouse_packet": 0, "mouse_absolute": 0}
        self.last = {"frame": -1, "input": -1}
        self.key_filter = RecordingFilter()
        self.closed = False
        self.meta = {
            "schema": 2, "purpose": purpose, "status": "recording",
            "started_utc": utc_now(), "clock": "time.perf_counter_ns; relative to session start",
            "client_window": dataclasses.asdict(info), "requested_fps": FPS,
            "maximum_seconds": (TRAVEL_CLIP_SECONDS if metadata.get("travel_leg") else
                                MATERIAL_CLIP_SECONDS if metadata.get("material_route_id") else MAX_SECONDS),
            "video": "route.avi", "codec": "MJPG",
            "coordinates": "physical pixels; image origin is game CLIENT top-left; screen coordinates may be negative",
            "input_source": "win32_raw_input",
            "input_clock": "t_ns is measured when WM_INPUT is dequeued; message_time_ms is the Windows message timestamp",
            "mouse_motion": "raw mouse reports; x/y are deltas if relative is true",
            "inputs": "raw keyboard and mouse; route and recorder controls are excluded",
            "target_executable": "DarkSoulsIII.exe", "metadata": metadata,
        }
        atomic_json(self.path / "meta.json", self.meta)

    def append(self, kind, timestamp_ns, **payload):
        if self.closed:
            raise RuntimeError("session already closed")
        stream = "frame" if kind == "frame" else "input"
        relative = timestamp_ns - self.started_ns
        if relative < 0 or relative < self.last[stream]:
            raise ValueError("non-monotonic timestamp")
        self.last[stream] = relative
        row = {"t_ns": relative, "t_s": relative / 1e9, "kind": kind, **payload}
        handle = self.frames if stream == "frame" else self.inputs
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.counts[kind] = self.counts.get(kind, 0) + 1
        if kind == "mouse_packet":
            buttons = payload["button_flags"]
            self.counts["mouse_down"] += (buttons & 0x155).bit_count()
            self.counts["mouse_up"] += (buttons & 0x2AA).bit_count()
            self.counts["mouse_scroll"] += int(bool(buttons & 0xC00))
            if payload["x"] or payload["y"]:
                self.counts["mouse_move" if payload["relative"] else "mouse_absolute"] += 1

    def finish(self, reason, elapsed_s, video_ok, details=None):
        if self.closed:
            return
        self.closed = True
        flush_errors = []
        for handle in (self.frames, self.inputs):
            try:
                handle.flush()
                os.fsync(handle.fileno())
            except OSError as exc:
                flush_errors.append(str(exc))
            finally:
                handle.close()
        normal = reason in ("user_stop", "duration_limit")
        status = "complete" if normal and video_ok and self.counts["frame"] > 0 and not flush_errors else "interrupted"
        if reason in ("capture_error", "encoding_error", "input_error", "clock_error") or not video_ok or flush_errors:
            status = "failed"
        self.meta.update({"status": status, "stop_reason": reason, "finished_utc": utc_now(),
                          "elapsed_s": elapsed_s, "counts": self.counts,
                          "video_verified": bool(video_ok), "details": details or {},
                          "log_flush_errors": flush_errors,
                          "nominal_video_duration_s": self.counts["frame"] / FPS,
                          "actual_saved_fps": self.counts["frame"] / elapsed_s if elapsed_s > 0 else 0,
                          "timing_warning": "AVI uses constant FPS; use frames.jsonl and inputs.jsonl for real timing, especially if capture was slow"})
        atomic_json(self.path / "meta.json", self.meta)


def enable_dpi():
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return "Per-monitor DPI aware v2"
    except (AttributeError, OSError):
        pass
    try:
        result = ctypes.windll.shcore.SetProcessDpiAwareness(2)
        if result == 0:
            return "Per-monitor DPI aware"
    except (AttributeError, OSError):
        pass
    # A manifest or an earlier API call may already have set awareness. Do not guess.
    raise RuntimeError("无法启用每显示器 DPI 感知。请直接用 start.bat 启动，勿从已加载截图库的交互环境运行。")


class WindowFitError(RuntimeError):
    pass


def fit_candidate(info):
    # Only a full-width window missing up to one caption/taskbar.
    return info.dpi == 96 and info.width == 1920 and 984 <= info.height <= 1080


def fit_game_window(windows, info, stopped):
    """Once per task, before any capture or input. Never resize mid-replay."""
    if not fit_candidate(info) or not hasattr(type(windows), "monitor_display"):
        return info
    screen = windows.monitor_display(info.hwnd)
    if screen is None or (screen.right - screen.left, screen.bottom - screen.top) != (1920, 1080):
        return info
    target = dataclasses.replace(info, x=screen.left, y=screen.top, height=1080)
    if info == target:
        return info
    rect = windows.captioned_rect(info.hwnd)
    if rect is None:
        return info
    # GetWindowRect includes invisible resize borders. Use measured offsets.
    bounds = (rect.left + target.x - info.x, rect.top + target.y - info.y,
              rect.right - rect.left, rect.bottom - rect.top + target.height - info.height)
    if stopped.is_set() or windows.current() != info:
        raise WindowFitError("窗口已变化或操作已取消，请切回魂3后重试。")
    if not windows.move_client(info.hwnd, bounds):
        raise WindowFitError("调整窗口失败，请确保游戏和工具权限一致，再用窗口化 1920×1080 重试。")
    stable = 0
    for _ in range(20):
        if stopped.wait(.05):
            raise WindowFitError("已取消窗口调整。")
        current = windows.current()
        if not current or (current.hwnd, current.pid, current.dpi) != (info.hwnd, info.pid, info.dpi):
            raise WindowFitError("调整期间游戏失焦或窗口变化，请切回魂3后重试。")
        stable = stable + 1 if current == target else 0
        if stable >= 5:
            return current
    raise WindowFitError(f"窗口调整后未稳定在屏幕内，当前 {current.width}×{current.height}。"
                         "请退出窗口吸附或布局工具，重新应用窗口化 1920×1080 后重试。")


class WindowsClient:
    def __init__(self):
        from ctypes import wintypes as w
        self.w = w
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.u.GetForegroundWindow.restype = w.HWND
        self.u.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self.u.GetAsyncKeyState.restype = w.SHORT
        self.u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        self.u.GetClientRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
        self.u.ClientToScreen.argtypes = [w.HWND, ctypes.POINTER(w.POINT)]
        self.u.IsIconic.argtypes = [w.HWND]
        self.u.GetDpiForWindow.argtypes = [w.HWND]
        self.u.GetDpiForWindow.restype = w.UINT
        self.k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        self.k.OpenProcess.restype = w.HANDLE
        self.k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
        self.k.CloseHandle.argtypes = [w.HANDLE]
        self.cache = {}

    def monitor_display(self, hwnd):
        from display_mode import game_monitor
        monitor = game_monitor(hwnd)
        return monitor.display if monitor else None

    def captioned_rect(self, hwnd):
        w, u = self.w, self.u
        u.GetWindowLongW.argtypes = (w.HWND, ctypes.c_int)
        u.GetWindowRect.argtypes = (w.HWND, ctypes.POINTER(w.RECT))
        style = u.GetWindowLongW(hwnd, -16)  # GWL_STYLE
        # WS_CAPTION required, reject child, minimized and maximized windows.
        if style & 0x00C00000 != 0x00C00000 or style & 0x61000000:
            return None
        rect = w.RECT()
        return rect if u.GetWindowRect(hwnd, ctypes.byref(rect)) else None

    def move_client(self, hwnd, bounds):
        w = self.w
        move = self.u.SetWindowPos
        move.argtypes = (w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT)
        # NOZORDER | NOACTIVATE | NOSENDCHANGING | ASYNCWINDOWPOS.
        # Avoid the default max tracking height cap on a captioned 1080p window.
        return bool(move(hwnd, None, *bounds, 0x0004 | 0x0010 | 0x0400 | 0x4000))

    def foreground_handle(self):
        return int(self.u.GetForegroundWindow() or 0)

    def shortcut_modifiers(self, vk):
        """Require a physical trigger to distinguish released keys from an inaccessible desktop."""
        down = self.u.GetAsyncKeyState
        if not isinstance(vk, int) or not 0 < vk < 255 or down(vk) >= 0:
            return None
        keys = ((16, "Shift"), (17, "Ctrl"), (18, "Alt"), (91, "Win"), (92, "Win"))
        active = {name for code, name in keys if down(code) < 0}
        return active if down(vk) < 0 else None

    def current(self):
        hwnd = self.foreground_handle()
        if not hwnd or self.u.IsIconic(hwnd):
            return None
        pid = self.game_pid(hwnd)
        return self.window_info(hwnd, pid) if pid else None

    def game_pid(self, hwnd):
        """Return the PID only when the window belongs to DarkSoulsIII.exe."""
        pid = self.w.DWORD()
        self.u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return None
        identity = (hwnd, pid.value)
        if identity not in self.cache:
            handle = self.k.OpenProcess(0x1000, False, pid.value)  # Query identity only; no VM_READ / VM_WRITE.
            if not handle:
                return None
            try:
                size = self.w.DWORD(32768)
                buf = ctypes.create_unicode_buffer(size.value)
                if not self.k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    return None
                self.cache[identity] = Path(buf.value).name.casefold() == TARGET_EXE
            finally:
                self.k.CloseHandle(handle)
        return pid.value if self.cache[identity] else None

    def window_info(self, hwnd, pid):
        rect = self.w.RECT()
        pt = self.w.POINT(0, 0)
        if not self.u.GetClientRect(hwnd, ctypes.byref(rect)) or not self.u.ClientToScreen(hwnd, ctypes.byref(pt)):
            return None
        width, height = rect.right - rect.left, rect.bottom - rect.top
        if width < 320 or height < 200:
            return None
        return WindowInfo(hwnd, pid, pt.x, pt.y, width, height, int(self.u.GetDpiForWindow(hwnd) or 96))


class Recorder:
    def __init__(self, notify, dpi_mode, *, defer_devices=False):
        self.cv = self.np = self.windows = self.input_listener = None
        self.notify = notify
        self.dpi_mode = dpi_mode
        self.thread = None
        self.stop_event = threading.Event()
        self.input_queue = queue.Queue(maxsize=20000)
        self.control_queue = queue.Queue()
        self.route_stop = None
        self.producer_lock = threading.Lock()
        self.target = None
        self.reason = None
        self.snapshot_requested = threading.Event()
        self.hotkeys_down = set()
        self.shortcuts = ShortcutState()
        self.shortcut_page = ""  # Arm starts only after the controller loads saved keys.
        self.input_start_tick = None
        self.input_error = None
        if not defer_devices:
            self.activate()

    def activate(self):
        if self.input_listener is not None:
            return
        import cv2
        import numpy as np
        self.cv, self.np = cv2, np
        self.windows = WindowsClient()
        self.start_listeners()

    @property
    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    def start_listeners(self):
        from raw_input import RawInput

        self.input_listener = RawInput(self.raw_event, self.raw_error)
        self.input_listener.start()
        if not self.input_listener.ready.wait(3) or self.input_listener.error:
            self.input_listener.close()
            raise RuntimeError(self.input_listener.error or "Windows 原始输入监听启动超时")

    def raw_error(self, message):
        self.input_error = message
        self.stop("input_error")
        route_stop = self.route_stop
        if route_stop is not None:
            route_stop.set()

    def raw_event(self, kind, payload):
        if kind in ("key_down", "key_up"):
            route_stop = self.route_stop
            mode = "route" if route_stop is not None else "capture" if self.busy else "idle"
            stroke = self.shortcuts.feed(kind, payload, self.hotkeys_down, self.shortcut_page, mode,
                                         lambda: self.windows.current() is not None,
                                         read_modifiers=getattr(self.windows, "shortcut_modifiers", None))
            if stroke.notice:
                self.notify("shortcut_notice", stroke.notice)
            if stroke.action:
                if mode == "capture" and stroke.modifiers:
                    self.enqueue("shortcut", modifiers=stroke.modifiers,
                                 observed_ns=payload.get("observed_ns"))
                if route_stop is not None and stroke.action == "stop":
                    route_stop.set()
                elif mode == "capture" and stroke.action in ("stop", "record"):
                    self.stop("user_stop")
                else:
                    self.control_queue.put(stroke.action)
            if stroke.consumed:
                return
        self.enqueue(kind, **payload)

    def enqueue(self, kind, observed_ns=None, **payload):
        # Hook callbacks do no file I/O or image work. Non-game input is discarded here.
        with self.producer_lock:
            target = self.target
            if target is None or self.stop_event.is_set():
                return
            if self.windows.foreground_handle() != target.hwnd:
                self.stop("focus_lost")
                return
            tick = payload.get("message_time_ms")
            if tick is not None and ((tick - self.input_start_tick) & 0xffffffff) >= 0x80000000:
                return  # The message was queued before this recording started.
            stamp = time.perf_counter_ns() if observed_ns is None else observed_ns
            try:
                self.input_queue.put_nowait((stamp, kind, payload))
            except queue.Full:
                self.stop("input_error")

    def stop(self, reason="user_stop"):
        if not self.stop_event.is_set():
            self.reason = reason
            self.stop_event.set()

    def launch(self, purpose, metadata):
        if self.busy:
            return
        self.stop_event.clear()
        self.reason = None
        self.snapshot_requested.clear()
        self.thread = threading.Thread(target=self.run, args=(purpose, metadata), daemon=True)
        self.thread.start()

    def save_png(self, path, frame):
        ok, data = self.cv.imencode(".png", frame)
        if not ok:
            raise RuntimeError("PNG 编码失败")
        data.tofile(str(path))  # Handles Chinese Windows paths.

    @staticmethod
    def verify_video(cv, path, expected_frames, expected_shape):
        cap = cv.VideoCapture(str(path))
        try:
            if not cap.isOpened() or expected_frames <= 0:
                return False, {"error": "cannot open encoded video"}
            reported = int(cap.get(cv.CAP_PROP_FRAME_COUNT))
            first_ok, first = cap.read()
            cap.set(cv.CAP_PROP_POS_FRAMES, max(0, expected_frames - 1))
            last_ok, last = cap.read()
            dimensions_ok = bool(first is not None and last is not None and first.shape[:2] == expected_shape and last.shape[:2] == expected_shape)
            verified = bool(first_ok and last_ok and dimensions_ok and reported == expected_frames)
            return verified, {"reported_frames": reported, "expected_frames": expected_frames,
                              "first_decodes": bool(first_ok), "last_decodes": bool(last_ok), "dimensions_match": dimensions_ok}
        finally:
            cap.release()

    def _check_encoder(self, info):
        # Test the actual resolution and drive using synthetic pixels, before arming input.
        cv = self.cv
        with tempfile.TemporaryDirectory(prefix=".ds3-codec-", dir=DATA) as folder:
            path = Path(folder) / "test.avi"
            size = info.width, info.height
            writer = cv.VideoWriter(str(path), cv.VideoWriter_fourcc(*"MJPG"), FPS, size)
            try:
                if not writer.isOpened():
                    raise RuntimeError("MJPG 编码器无法打开，请检查可用空间、目录权限和视频组件。")
                frame = self.np.zeros((info.height, info.width, 3), dtype=self.np.uint8)
                writer.write(frame)
                frame.fill(100)
                writer.write(frame)
            finally:
                writer.release()
            if not self.verify_video(cv, path, 2, (info.height, info.width))[0]:
                raise RuntimeError("MJPG 编码或回读检查失败，未开始录像。请检查视频组件和目录权限。")

    def run(self, purpose, metadata):
        session = writer = None
        start_ns = end_ns = time.perf_counter_ns()
        dropped_slots = 0
        preview_saved = False
        video_ok = False
        verification = {}
        error = None
        try:
            for seconds in range(CAPTURE_COUNTDOWN_SECONDS, 0, -1):
                self.notify("status", f"{seconds} 秒后开始{'测试' if purpose == 'test' else '录像'}，"
                                      f"请切回魂3。{self.shortcuts.labels['stop']} 可取消。")
                if self.stop_event.wait(1):
                    return
            info = self.windows.current()
            if info is None:
                raise RuntimeError("前台不是 DarkSoulsIII.exe，未捕获任何画面。请切回游戏后重新开始。")
            if purpose == "capture":
                info = fit_game_window(self.windows, info, self.stop_event)
            if info.width % 2 or info.height % 2:
                raise RuntimeError("游戏客户区宽高需要为偶数，以避免录像编码器裁掉像素。请选用如1920×1080的固定分辨率。")
            if purpose == "capture" and (info.width, info.height, info.dpi) != GEOMETRY:
                raise RuntimeError("录制需要 1920×1080、DPI 96 的游戏客户区。")
            DATA.mkdir(exist_ok=True)
            if shutil.disk_usage(DATA).free < 2 * MIN_FREE_BYTES:
                raise RuntimeError("可用磁盘不足 2 GiB，未开始录像。")
            # Open client capture before arming Raw Input to preserve the initial pose.
            with open_game_screen(info, self.stop_event) as (screen, source):
                if self.stop_event.is_set():
                    return
                self._check_encoder(info)
                if self.stop_event.is_set():
                    return
                if self.windows.current() != info:
                    raise RuntimeError("窗口采集启动时游戏失焦或位置变化，请切回游戏后重试。")
                start_ns = time.perf_counter_ns()
                window_only = isinstance(screen, WindowFrameSource)
                meta = dict(metadata, capture_source="wgc" if window_only else "desktop")
                meta.update({"dpi_awareness": self.dpi_mode, "python": sys.version,
                             "packages": {p: importlib.metadata.version(p) for p in ("mss", "numpy", "opencv-python")}})
                session = SessionFiles(DATA, purpose, info, meta, start_ns)
                # MJPG avoids relying on a separately installed H.264 encoder.
                writer = self.cv.VideoWriter(str(session.path / "route.avi"), self.cv.VideoWriter_fourcc(*"MJPG"), FPS, (info.width, info.height))
                if not writer.isOpened():
                    self.reason = "encoding_error"
                    raise RuntimeError("MJPG/AVI 编码器无法打开，请检查视频组件、目录权限和磁盘空间。")
                while not self.input_queue.empty():
                    self.input_queue.get_nowait()
                with self.producer_lock:
                    self.input_start_tick = self.input_listener.tick()
                    start_ns = session.started_ns = time.perf_counter_ns()
                    self.target = info
                limit = session.meta["maximum_seconds"]
                gate = CaptureGate(info, start_ns, 12 if purpose == "test" else limit)
                activity = ("测试中，请按键、点击鼠标并转动镜头，共 12 秒" if purpose == "test"
                            else f"正在录制画面和原始键鼠输入 · 最长 {limit} 秒")
                self.notify("status", f"{activity} · {source}")
                interval = 1_000_000_000 // FPS
                next_ns = start_ns
                black_watch = BlackFrameWatch(purpose)
                free = shutil.disk_usage(DATA).free
                disk_checked = start_ns
                previous_frame_ns = start_ns
                area = {"left": info.x, "top": info.y, "width": info.width, "height": info.height}

                def capture_client():
                    try:
                        raw = screen.grab(area)
                    except WindowFrameStale:
                        return None
                    return self.np.asarray(raw, dtype=self.np.uint8)[:, :, :3].copy()

                while not self.stop_event.is_set():
                    now = time.perf_counter_ns()
                    observed = self.windows.current()
                    if now - disk_checked > 1_000_000_000:
                        free = shutil.disk_usage(DATA).free
                        disk_checked = now
                    if not gate.allow(now, observed, free):
                        self.stop(gate.reason)
                        break
                    if not self.input_listener.is_alive():
                        self.stop("input_error")
                        break
                    self.drain_inputs(session)
                    if now < next_ns:
                        self.stop_event.wait(min((next_ns - now) / 1e9, .02))
                        continue
                    acquired = acquire_guarded(gate, self.windows.current, free, capture_client, stopped=self.stop_event.is_set)
                    if acquired is None:
                        self.stop(gate.reason or self.reason or "focus_lost")
                        break
                    frame, capture_start, captured_ns = acquired
                    if window_only:
                        received = screen.last_grab_ns
                        if frame is None or received is None or received <= previous_frame_ns:
                            # Never turn a cached frame into fresh evidence or fall
                            # back to the desktop halfway through a recording.
                            if captured_ns - previous_frame_ns >= black_watch.limit_ns:
                                raise RuntimeError("游戏窗口画面长时间未更新，请检查游戏窗口。")
                            next_ns += interval
                            dropped_slots += 1
                            continue
                        previous_frame_ns = captured_ns = received
                        capture_start = min(capture_start, received)
                    if frame.shape[:2] != (info.height, info.width):
                        self.stop("window_changed")
                        break
                    sample = frame[::12, ::12]
                    black = float(sample.mean()) < 3.0 and float(sample.std()) < 3.0
                    black_reason = black_watch.observe(black, captured_ns)
                    if black_reason:
                        self.stop(black_reason)
                        break
                    writer.write(frame)
                    index = session.counts["frame"]
                    session.append("frame", captured_ns, index=index, capture_start_ns=capture_start - start_ns,
                                   black_candidate=black)
                    if not preview_saved and not black:
                        self.save_png(session.path / "preview.png", frame)
                        preview_saved = True
                    if self.snapshot_requested.is_set():
                        self.save_png(session.path / f"snapshot_{index:06d}.png", frame)
                        self.snapshot_requested.clear()
                    next_ns += interval
                    after_write = time.perf_counter_ns()
                    if after_write >= next_ns + interval:
                        missed = (after_write - next_ns) // interval
                        dropped_slots += int(missed)
                        next_ns += missed * interval
                    self.notify("progress", {"seconds": (captured_ns - start_ns) / 1e9, "frames": session.counts["frame"], "dropped": dropped_slots})
            self.reason = self.reason or gate.reason or "user_stop"
        except Exception as exc:
            error = str(exc)
            self.reason = self.reason or "capture_error"
        finally:
            if self.reason == "input_error" and not error:
                error = self.input_error or "原始输入监听中断或输入队列已满"
            end_ns = time.perf_counter_ns()
            with self.producer_lock:
                self.target = None
            self.stop_event.set()
            if session is not None:
                try:
                    self.drain_inputs(session, end_ns)
                    session.key_filter.flush(session.append)
                    if writer is not None:
                        writer.release()
                        writer = None
                    video_ok, verification = self.verify_video(
                        self.cv, session.path / "route.avi", session.counts["frame"], (info.height, info.width))
                    if not video_ok:
                        self.reason = "encoding_error"
                    session.finish(self.reason, (end_ns - start_ns) / 1e9, video_ok,
                                   {"error": error, "verification": verification, "missed_capture_slots": dropped_slots,
                                    "preview_saved": preview_saved,
                                    "black_detector": "mean<3 and std<3; heuristic only, not death recognition",
                                    "continuous_black_timeout_s": 2 if purpose == "test" else 60})
                except Exception as exc:
                    error = (error + "; " if error else "") + "结束/文件校验失败：" + str(exc)
                    if not session.closed:
                        try:
                            session.finish("encoding_error", (end_ns - start_ns) / 1e9, False, {"error": error})
                        except Exception:
                            pass  # Initial meta stays recording; never falsely label complete.
            if writer is not None:
                writer.release()
            self.notify("done", {"path": str(session.path) if session else None, "meta": session.meta if session else None,
                                 "error": error, "purpose": purpose})

    def drain_inputs(self, session, upper_ns=None):
        for _ in range(20000):
            try:
                stamp, kind, payload = self.input_queue.get_nowait()
            except queue.Empty:
                break
            if stamp >= session.started_ns and (upper_ns is None or stamp <= upper_ns):
                session.key_filter.feed(kind, stamp, payload, session.append)

    def shutdown(self):
        self.stop("user_stop")
        if self.input_listener is not None:
            self.input_listener.close()


class LogicTests(unittest.TestCase):
    def setUp(self):
        self.info = WindowInfo(100, 200, 20, 30, 1280, 720, 144)

    def test_focus_loss_is_sticky_and_discards_post_capture_frame(self):
        gate = CaptureGate(self.info, 0)
        states = iter((self.info, None))
        clock = iter((1, 2))
        captured = []
        def screenshot():
            captured.append("could contain another window")
            return captured[-1]
        # Exercise the production pre/post barrier, not a copy of the loop.
        result = acquire_guarded(gate, lambda: next(states), 3 * MIN_FREE_BYTES, screenshot, lambda: next(clock))
        self.assertEqual(len(captured), 1)
        self.assertIsNone(result)  # Caller cannot obtain a frame to write.
        self.assertFalse(gate.allow(3, self.info, 3 * MIN_FREE_BYTES))
        self.assertEqual(gate.reason, "focus_lost")

    def test_non_game_window_never_calls_capture_backend(self):
        calls = []
        result = acquire_guarded(CaptureGate(self.info, 0), lambda: None, 3 * MIN_FREE_BYTES,
                                 lambda: calls.append(True), lambda: 1)
        self.assertIsNone(result)
        self.assertEqual(calls, [])

    def test_real_input_queue_discards_other_process_and_stays_stopped(self):
        recorder = Recorder.__new__(Recorder)  # Inject identity provider; no Windows hooks or desktop access.
        recorder.producer_lock = threading.Lock()
        recorder.target = self.info
        recorder.stop_event = threading.Event()
        recorder.reason = None
        recorder.input_queue = queue.Queue()
        recorder.input_start_tick = 0
        class FakeWindow:
            active = 100
            def foreground_handle(self):
                return self.active
        recorder.windows = FakeWindow()
        recorder.enqueue("key_down", key="game_action")
        recorder.windows.active = 999
        recorder.enqueue("key_down", key="private_text_must_not_be_saved")
        recorder.windows.active = 100
        recorder.enqueue("key_up", key="game_action")
        self.assertEqual(recorder.input_queue.qsize(), 1)
        self.assertEqual(recorder.input_queue.get()[2]["key"], "game_action")
        self.assertEqual(recorder.reason, "focus_lost")

    def test_raw_input_keeps_submillisecond_reports_and_rejects_older_messages(self):
        recorder = Recorder.__new__(Recorder)
        recorder.producer_lock = threading.Lock()
        recorder.target = self.info
        recorder.stop_event = threading.Event()
        recorder.reason = None
        recorder.input_queue = queue.Queue(maxsize=20000)
        recorder.input_start_tick = 0xffffffff
        recorder.windows = type("Window", (), {"foreground_handle": lambda _: self.info.hwnd})()
        packet = {"relative": True, "x": 1, "y": -2, "button_flags": 0x403, "button_data": -120}
        recorder.enqueue("mouse_packet", message_time_ms=0xfffffffe, **packet)
        with tempfile.TemporaryDirectory() as folder:
            started_ns = time.perf_counter_ns()
            session = SessionFiles(Path(folder), "test", self.info, {}, started_ns)
            for index in range(8000):
                tick = (recorder.input_start_tick + index // 8) & 0xffffffff
                recorder.enqueue("mouse_packet", message_time_ms=tick, **packet)
            recorder.drain_inputs(session)
            session.finish("user_stop", 1, False)
            with (session.path / "inputs.jsonl").open(encoding="utf-8") as inputs:
                first = json.loads(next(inputs))
            self.assertEqual(first["message_time_ms"], 0xffffffff)
            self.assertEqual(first["button_data"], -120)
            for kind in ("mouse_packet", "mouse_move", "mouse_down", "mouse_up", "mouse_scroll"):
                self.assertEqual(session.counts[kind], 8000)
            self.assertIsNone(recorder.reason)

    def test_window_change_checks_position_size_and_dpi(self):
        for field, value in (("width", 1281), ("x", 40), ("dpi", 96), ("pid", 201)):
            gate = CaptureGate(self.info, 0)
            self.assertFalse(gate.allow(1, dataclasses.replace(self.info, **{field: value}), 3 * MIN_FREE_BYTES))

    def test_duration_cap_and_low_disk(self):
        gate = CaptureGate(self.info, 10, 99999)
        self.assertTrue(gate.allow(1_200_000_000_010, self.info, 2 * MIN_FREE_BYTES))
        self.assertTrue(gate.allow(1_800_000_000_009, self.info, 2 * MIN_FREE_BYTES))
        self.assertFalse(gate.allow(1_800_000_000_010, self.info, 2 * MIN_FREE_BYTES))
        self.assertEqual(gate.reason, "duration_limit")
        gate = CaptureGate(self.info, 0)
        self.assertFalse(gate.allow(1, self.info, MIN_FREE_BYTES - 1))
        self.assertEqual(gate.reason, "low_disk")

    def test_black_loading_frames_preserved_during_real_capture(self):
        preflight = BlackFrameWatch("test")
        capture = BlackFrameWatch("capture")
        self.assertIsNone(preflight.observe(True, 0))
        self.assertIsNone(capture.observe(True, 0))
        self.assertEqual(preflight.observe(True, 2_000_000_000), "black_screen")
        # Ordinary loading/death blackouts must remain part of the route evidence.
        for seconds in (2, 5, 15, 59):
            self.assertIsNone(capture.observe(True, seconds * 1_000_000_000))
        self.assertIsNone(capture.observe(False, 59_500_000_000))
        self.assertIsNone(capture.observe(True, 60_000_000_000))
        self.assertIsNone(capture.observe(True, 119_000_000_000))
        self.assertEqual(capture.observe(True, 120_000_000_000), "black_screen_timeout")

    def test_timestamp_alignment_and_reject_out_of_order(self):
        with tempfile.TemporaryDirectory() as d:
            files = SessionFiles(Path(d), "test", self.info, {}, 1000)
            files.append("key_down", 2000, key="a")
            files.append("frame", 2500, index=0)
            files.append("key_up", 3000, key="a")
            with self.assertRaises(ValueError):
                files.append("key_down", 1500, key="b")
            files.finish("user_stop", 1, True)
            inputs = [json.loads(x) for x in (files.path / "inputs.jsonl").read_text().splitlines()]
            frame = json.loads((files.path / "frames.jsonl").read_text())
            self.assertEqual([x["t_ns"] for x in inputs], [1000, 2000])
            self.assertEqual(frame["t_ns"], 1500)
            self.assertTrue(files.inputs.closed and files.frames.closed)

    def test_final_status_cannot_claim_success_on_partial_or_bad_video(self):
        with tempfile.TemporaryDirectory() as d:
            for reason, ok, expected in (("focus_lost", True, "interrupted"), ("duration_limit", True, "complete"), ("user_stop", False, "failed"), ("input_error", True, "failed")):
                f = SessionFiles(Path(d), "capture", self.info, {}, 0)
                initial = json.loads((f.path / "meta.json").read_text())
                self.assertEqual(initial["status"], "recording")
                f.append("frame", 1, index=0)
                f.finish(reason, 1, ok)
                final = json.loads((f.path / "meta.json").read_text())
                self.assertEqual(final["status"], expected)
                self.assertEqual(final["counts"]["frame"], 1)
                with self.assertRaises(RuntimeError):
                    f.append("key_down", 2, key="a")

    def test_empty_session_is_never_complete(self):
        with tempfile.TemporaryDirectory() as d:
            f = SessionFiles(Path(d), "capture", self.info, {}, 0)
            f.finish("user_stop", .01, True)
            self.assertNotEqual(f.meta["status"], "complete")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", help="standard-library-only logic tests; no capture/input/display")
    args = parser.parse_args()
    if args.self_test:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(LogicTests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1
    from launcher import main as launch

    return launch(recording_tab=True)


if __name__ == "__main__":
    raise SystemExit(main())
