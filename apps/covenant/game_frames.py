"""Read the game client area from Windows Graphics Capture."""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import threading
import time


FIRST_FRAME_SECONDS = 2
MAX_FRAME_AGE_NS = 500_000_000


class WindowFrameError(RuntimeError):
    pass


class WindowFrameStale(WindowFrameError):
    """An open capture with no recent sample; geometry errors are never stale."""


def window_capture_bounds(hwnd):
    """WGC usually starts at the visible DWM frame rather than the Win32 resize border."""
    rect = wintypes.RECT()
    get_attribute = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute
    get_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    get_attribute.restype = ctypes.c_long
    bounds = []
    if get_attribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) == 0:
        bounds.append((rect.left, rect.top, rect.right, rect.bottom))
    get_rect = ctypes.WinDLL("user32").GetWindowRect
    get_rect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    get_rect.restype = wintypes.BOOL
    if get_rect(hwnd, ctypes.byref(rect)):
        bounds.append((rect.left, rect.top, rect.right, rect.bottom))
    return tuple(bounds)


def client_crop(info, width, height, bounds):
    if (width, height) == (info.width, info.height):
        return slice(0, height), slice(0, width)
    for left, top, right, bottom in bounds:
        x, y = info.x - left, info.y - top
        if (right - left, bottom - top) == (width, height) and (
                0 <= x <= width - info.width and 0 <= y <= height - info.height):
            return slice(y, y + info.height), slice(x, x + info.width)
    raise WindowFrameError("窗口帧与游戏客户区尺寸不匹配。")


class WindowFrameSource:
    # Only set during material replays. Desktop captures have no native presentation clock.
    replay_sync = None

    def __init__(self, info):
        self.info = info
        self.bounds = window_capture_bounds(info.hwnd)
        self.control = None
        self.ready = threading.Event()
        self.closed = threading.Event()
        self.latest = None
        # Timestamp of the exact frame handed to the synchronous reader.
        self.last_grab_ns = None
        self.last_error = None

    def on_frame_arrived(self, frame, _control):
        received_ns = time.perf_counter_ns()
        try:
            vertical, horizontal = client_crop(self.info, frame.width, frame.height, self.bounds)
            # The native texture is unmapped after the callback. Readers share this owned copy.
            pixels = frame.frame_buffer[vertical, horizontal].copy()
        except WindowFrameError as exc:
            self.latest = None
            self.last_error = str(exc)
        else:
            self.latest = received_ns, pixels
            self.last_error = None
            sync = self.replay_sync
            if sync is not None:
                try:
                    sync.offer(received_ns, getattr(frame, "timespan", None), pixels)
                except Exception:
                    # An optional observer must never break the window capture stream.
                    sync.errors += 1
                    sync.stopped.set()
                    self.replay_sync = None
        self.ready.set()

    def on_closed(self):
        self.closed.set()
        self.ready.set()

    def start(self, stopped):
        from windows_capture import WindowsCapture

        capture = WindowsCapture(window_hwnd=self.info.hwnd, cursor_capture=False)
        capture.event(self.on_frame_arrived)
        capture.event(self.on_closed)
        self.control = capture.start_free_threaded()
        deadline = time.monotonic() + FIRST_FRAME_SECONDS
        while not self.ready.wait(.025):
            if stopped.is_set():
                raise WindowFrameError("已取消窗口采集。")
            if time.monotonic() >= deadline or self.control.is_finished():
                raise WindowFrameError("未收到魂3窗口的第一帧。")
        self.grab(None)

    def current_frame(self):
        latest = self.latest
        if self.closed.is_set():
            raise WindowFrameError("游戏窗口采集已关闭。")
        if latest is None:
            raise WindowFrameError(self.last_error or "还未收到游戏窗口画面。")
        received_ns, pixels = latest
        if time.perf_counter_ns() - received_ns > MAX_FRAME_AGE_NS:
            raise WindowFrameStale("游戏窗口画面暂未更新。")
        return received_ns, pixels

    def grab(self, _region):
        self.last_grab_ns, pixels = self.current_frame()
        return pixels

    def close(self):
        if self.control is not None and not self.control.is_finished():
            self.control.stop()


def observe_frames(game, predicate, seconds, stable, interval=.11):
    """Do not let a cached WGC frame advance (or reset) a stateful predicate."""
    deadline = time.monotonic() + seconds
    screen = getattr(game, "screen", None)
    wgc = isinstance(screen, WindowFrameSource)
    last = time.perf_counter_ns() if wgc else None
    count = 0
    while time.monotonic() < deadline:
        frame = game.frame()
        stamp = screen.last_grab_ns if wgc else None
        fresh = not wgc or (stamp is not None and stamp > last)
        if fresh:
            last = stamp
            count = count + 1 if predicate(frame) else 0
            if count >= stable:
                return frame
        # In particular, never sleep a full sampling interval past key-up.
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        game.wait(min(interval if fresh else .02, remaining))
    return None


class DesktopGuard:
    """Only desktop fallback needs to inspect which windows cover the game."""
    def __init__(self, info):
        self.info = info
        user = self.user = ctypes.WinDLL("user32", use_last_error=True)
        user.GetForegroundWindow.restype = wintypes.HWND
        user.WindowFromPoint.argtypes = (wintypes.POINT,)
        user.WindowFromPoint.restype = wintypes.HWND
        user.GetAncestor.argtypes = user.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
        user.GetAncestor.restype = user.GetWindow.restype = wintypes.HWND
        user.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        user.IsWindowVisible.argtypes = user.IsIconic.argtypes = (wintypes.HWND,)

    def visible(self):
        user, area = self.user, self.info
        if user.GetForegroundWindow() != area.hwnd or user.IsIconic(area.hwnd):
            return False
        for x in (area.x, area.x + area.width - 1, area.x + area.width // 2):
            for y in (area.y, area.y + area.height - 1, area.y + area.height // 2):
                at = user.WindowFromPoint(wintypes.POINT(x, y))
                if at != area.hwnd and (not at or user.GetAncestor(at, 2) != area.hwnd):
                    return False
        # Small topmost overlays can fall between all sample points.
        hwnd = area.hwnd
        rect = wintypes.RECT()
        for _ in range(256):
            hwnd = user.GetWindow(hwnd, 3)  # GW_HWNDPREV
            if not hwnd:
                return True
            if not user.IsWindowVisible(hwnd) or user.IsIconic(hwnd):
                continue
            if not user.GetWindowRect(hwnd, ctypes.byref(rect)):
                return False
            if (rect.left < area.x + area.width and rect.right > area.x
                    and rect.top < area.y + area.height and rect.bottom > area.y):
                return False
        return False


class DesktopFrames:
    def __init__(self, guard, desktop, stopped, monitor=None):
        self.guard = guard
        self.desktop = desktop
        self.stopped = stopped
        self.monitor = monitor or self
        self.latest = None

    def check(self):
        if not self.guard.visible():
            self.stopped.set()
            raise WindowFrameError("游戏画面有遮挡或已失去前台，已停止桌面采集。")

    def grab(self, region):
        self.check()
        started = time.perf_counter_ns()
        frame = self.desktop.grab(region)
        self.check()
        self.monitor.latest = (started, frame)
        return frame

    def current_frame(self):
        self.check()
        sample = self.monitor.latest
        if sample is None or time.perf_counter_ns() - sample[0] > MAX_FRAME_AGE_NS:
            info = self.guard.info
            self.grab({"left": info.x, "top": info.y, "width": info.width, "height": info.height})
            sample = self.monitor.latest
        if time.perf_counter_ns() - sample[0] > MAX_FRAME_AGE_NS:
            raise WindowFrameStale("桌面画面获取超时。")
        return sample


@contextmanager
def open_desktop(info, stopped, monitor=None):
    import mss

    guard = DesktopGuard(info)
    if stopped.is_set() or not guard.visible():
        raise WindowFrameError("游戏窗口未在前台、超出屏幕或有遮挡，无法使用桌面截图。")
    with mss.mss() as desktop:
        yield DesktopFrames(guard, desktop, stopped, monitor)


@contextmanager
def open_game_screen(info, stopped):
    source = None
    try:
        try:
            source = WindowFrameSource(info)
            source.start(stopped)
        except (ImportError, OSError, RuntimeError, TypeError) as exc:
            if source is not None:
                source.close()
                source = None
            if stopped.is_set():
                raise WindowFrameError("已取消窗口采集。") from exc
            with open_desktop(info, stopped) as desktop:
                yield desktop, f"窗口采集不可用，已用桌面截图。请保持游戏画面无遮挡。{exc}"
        else:
            yield source, "Windows 游戏窗口采集"
    finally:
        if source is not None:
            source.close()
