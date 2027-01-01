"""Single-cast Anor Londo route calibrated from the local route capture."""
import argparse
import bisect
from contextlib import nullcontext
import ctypes
from ctypes import wintypes
import datetime as dt
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time

from capture import BASE, DATA, GEOMETRY, WindowsClient, WindowFitError, enable_dpi, fit_game_window
from game_frames import (DesktopFrames, WindowFrameError, WindowFrameSource, WindowFrameStale,
                         observe_frames, open_desktop, open_game_screen)


REFERENCE = DATA / "route_画面识别基准"
CALIBRATION_FOLDER = "vision_calibration_v1"
ROUTE_MODES = {"return": "仅回火", "single": "单骑士", "double": "双骑士"}
RECOVERY_ROUNDS = {"loop": 3, "loop10": 10, "farm": None}
QUICK_ITEM_SWITCH_LIMIT = 10
START_SETTLE_SECONDS = 6.0
FOCUS_REQUEST_TIMES = (.4, 2., 5.)
FOCUS_RECOVERY_TIMEOUT = 8.0
MOTION = {"w", "a", "s", "d", "space", "shift", "q"}
# Times in the capture's monotonic clock, in seconds.
START, CAST = 1716.73, 1722.48
ATTACK_FIRST, ATTACK_SECOND = 1729.10, 1737.93


class RouteStop(RuntimeError):
    pass


class RouteRepairError(RouteStop):
    def __init__(self, message, area, material=None):
        super().__init__(message)
        self.area = area
        self.material = material


class RouteCancelled(RouteStop):
    pass


class RecoverableRouteStop(RouteStop):
    """A gameplay state that can be checked again from a known position."""


class GameWindowUnavailable(RecoverableRouteStop):
    pass


class GameFocusTimeout(GameWindowUnavailable):
    """The active window recovery budget is exhausted. Only wait passively now."""


class GameFocusLost(RouteStop):
    def __init__(self):
        super().__init__("魂3失去焦点")


class RouteWindows(WindowsClient):
    def __init__(self):
        super().__init__()
        self.enum_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        self.u.EnumWindows.argtypes = (self.enum_callback, wintypes.LPARAM)
        self.u.IsWindowVisible.argtypes = (wintypes.HWND,)
        self.u.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
        self.u.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
        self.u.GetWindow.restype = wintypes.HWND
        self.u.ShowWindowAsync.argtypes = (wintypes.HWND, ctypes.c_int)
        self.u.SetForegroundWindow.argtypes = (wintypes.HWND,)

    def _integrity(self, pid):
        """Read only the process token's mandatory integrity label, never game memory."""
        security = ctypes.WinDLL("advapi32", use_last_error=True)
        security.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
        security.GetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                  ctypes.POINTER(wintypes.DWORD))
        security.GetSidSubAuthorityCount.argtypes = (ctypes.c_void_p,)
        security.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        security.GetSidSubAuthority.argtypes = (ctypes.c_void_p, wintypes.DWORD)
        security.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
        process = self.k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not process:
            return None
        token = wintypes.HANDLE()
        try:
            if not security.OpenProcessToken(process, 8, ctypes.byref(token)):  # TOKEN_QUERY
                return None
            label = ctypes.create_string_buffer(256)
            written = wintypes.DWORD()
            if not security.GetTokenInformation(token, 25, label, len(label), ctypes.byref(written)):
                return None
            sid = ctypes.c_void_p.from_buffer(label)  # TOKEN_MANDATORY_LABEL.Label.Sid
            count = security.GetSidSubAuthorityCount(sid)[0]
            return security.GetSidSubAuthority(sid, count - 1)[0] if count else None
        finally:
            if token.value:
                self.k.CloseHandle(token)
            self.k.CloseHandle(process)

    def can_send_to(self, pid):
        own, target = self._integrity(os.getpid()), self._integrity(pid)
        return own is not None and target is not None and target <= own

    def find_game(self):
        candidates = []

        @self.enum_callback
        def collect(hwnd, _):
            if not self.u.IsWindowVisible(hwnd) or self.u.GetWindow(hwnd, 4):  # GW_OWNER
                return True
            pid = self.game_pid(hwnd)
            if not pid:
                return True
            info = self.window_info(hwnd, pid)
            minimized = bool(self.u.IsIconic(hwnd))
            titled = self.u.GetWindowTextLengthW(hwnd) > 0
            if info or (minimized and titled):
                exact = bool(info and (info.width, info.height, info.dpi) == GEOMETRY)
                area = info.width * info.height if info else 0
                candidates.append(((exact, titled, area), int(hwnd), pid, minimized))
            return True

        if not self.u.EnumWindows(collect, 0):
            raise OSError("无法枚举 Windows 桌面窗口")
        if not candidates:
            return None
        _, hwnd, pid, minimized = max(candidates, key=lambda item: item[0])
        return hwnd, pid, minimized

    def activate(self, hwnd, pid, restore):
        if self.game_pid(hwnd) != pid:
            raise RouteStop("魂3窗口已关闭")
        if restore and self.u.IsIconic(hwnd):
            self.u.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
        return bool(self.u.SetForegroundWindow(hwnd))

    def owns_foreground(self):
        foreground = self.foreground_handle()
        pid = wintypes.DWORD()
        if foreground:
            self.u.GetWindowThreadProcessId(foreground, ctypes.byref(pid))
        return pid.value == os.getpid()


def wait_for_focus(windows, hwnd, pid, wait):
    """Hand off focus from a window owned by this Python process."""
    import tkinter as tk
    from tkinter import ttk

    print("正在通过启动窗口切换前台。如窗口停留，请点「切换到魂3」。", flush=True)
    try:
        prompt = tk.Tk()
    except tk.TclError as exc:
        raise RouteStop("无法打开切换窗口，请把魂3切到前台后再启动") from exc

    clicked = threading.Event()
    closed = threading.Event()
    auto_attempted = False
    next_request = 0.0
    try:
        prompt.title("魂3试跑")
        prompt.resizable(False, False)
        prompt.attributes("-topmost", True)
        prompt.protocol("WM_DELETE_WINDOW", closed.set)
        panel = ttk.Frame(prompt, padding=18)
        panel.pack()
        ttk.Label(panel, text="已找到魂3。点击下方可切到游戏并开始试跑。").pack(pady=(0, 12))
        button = ttk.Button(panel, text="切换到魂3", command=clicked.set)
        button.pack()
        prompt.update_idletasks()
        prompt.lift()
        button.focus_force()

        while not closed.is_set():
            wait(.05)
            info = windows.current()
            if info and (info.hwnd, info.pid) == (hwnd, pid):
                return
            prompt.update()
            if closed.is_set():
                break
            if windows.game_pid(hwnd) != pid:
                raise RouteStop("魂3窗口已关闭")
            # Request the handoff as the foreground application. If Windows
            # doesn't activate this window on launch, a click gives it focus.
            now = time.monotonic()
            wants_focus = clicked.is_set() or not auto_attempted
            if wants_focus and now >= next_request and windows.owns_foreground():
                clicked.clear()
                auto_attempted = True
                next_request = now + .40
                windows.activate(hwnd, pid, restore=True)
        raise RouteStop("已取消窗口切换")
    finally:
        prompt.destroy()


def acquire_game(windows, stopped, listener):
    def wait(seconds):
        if stopped.wait(seconds):
            raise RouteStop("已请求停止")
        if not listener.is_alive():
            raise RouteStop("停止热键监听中断")

    wait(0)
    info = windows.current()
    if info is None:
        candidate = windows.find_game()
        if candidate is None:
            raise RouteStop("未找到已打开的魂3窗口，请先进入游戏")
        hwnd, pid, minimized = candidate
        print("已找到魂3，正在切换到游戏窗口。", flush=True)
        for attempt in range(5):
            windows.activate(hwnd, pid, restore=minimized and attempt == 0)
            wait(.25)
            info = windows.current()
            if info and (info.hwnd, info.pid) == (hwnd, pid):
                break
        else:
            wait_for_focus(windows, hwnd, pid, wait)
            wait(.15)
            info = windows.current()
            if not info or (info.hwnd, info.pid) != (hwnd, pid):
                raise RouteStop("切换后魂3失去前台")

    info = prepare_geometry(windows, info, stopped)
    print("魂3已在前台，正在检查起点。", flush=True)
    return info


def prepare_geometry(windows, info, stopped):
    try:
        info = fit_game_window(windows, info, stopped)
    except WindowFitError as exc:
        if stopped.is_set():
            raise RouteCancelled("已请求停止") from exc
        raise RouteRepairError(str(exc), "game") from exc
    require_geometry(info)
    return info


def require_geometry(info):
    geometry = (info.width, info.height, info.dpi)
    if geometry != GEOMETRY:
        raise RouteRepairError(f"已找到魂3前台窗口，客户区为 {info.width}×{info.height}、DPI {info.dpi}。"
                               f"本路线需要 {GEOMETRY[0]}×{GEOMETRY[1]}、DPI {GEOMETRY[2]}", "game")


class RecordingTimeline:
    def __init__(self, folder, cv):
        self.folder = folder
        self.cv = cv
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        if meta.get("status") != "complete" or not meta.get("video_verified"):
            raise RouteStop("参考录制不完整")
        self.frame_rows = frames = self.read_rows("frames.jsonl")
        self.times = [row["t_s"] for row in frames]
        self.indexes = [row["index"] for row in frames]
        self.events = self.read_rows("inputs.jsonl")

    def read_rows(self, name):
        with (self.folder / name).open(encoding="utf-8") as rows:
            return [json.loads(row) for row in rows]

    def frame(self, seconds):
        pos = min(bisect.bisect_left(self.times, seconds), len(self.times) - 1)
        return self.frame_at(self.indexes[pos], seconds)


class Recording(RecordingTimeline):
    def __init__(self, folder, cv):
        super().__init__(folder, cv)
        self.video = cv.VideoCapture(str(folder / "route.avi"))
        if not self.video.isOpened():
            self.close()
            raise RouteStop("参考视频无法打开")

    def close(self):
        self.video.release()

    def frame_count(self):
        return int(self.video.get(self.cv.CAP_PROP_FRAME_COUNT))

    def frame_at(self, index, seconds):
        self.video.set(self.cv.CAP_PROP_POS_FRAMES, index)
        return self.read_frame(seconds)

    def frames_between(self, start, end):
        first = bisect.bisect_left(self.times, start)
        last = bisect.bisect_left(self.times, end)
        next_index = None
        for pos in range(first, last):
            index = self.indexes[pos]
            if index != next_index:
                self.video.set(self.cv.CAP_PROP_POS_FRAMES, index)
            yield self.read_frame(self.times[pos])
            next_index = index + 1

    def read_frame(self, seconds):
        ok, frame = self.video.read()
        if not ok or frame.shape[:2] != (GEOMETRY[1], GEOMETRY[0]):
            raise RouteStop(f"参考帧无法读取 {seconds:.2f} s")
        return frame

    def motion(self, first, last):
        """Yield the held movement keys whenever they change, collapsing key repeat."""
        held = set()
        started = False
        for row in self.events:
            stamp = row["t_s"]
            if stamp >= last:
                break
            if stamp >= first and not started:
                yield 0, frozenset(held)
                started = True
            key = row.get("key", "").lower().removeprefix("key.").strip("'")
            if key not in MOTION:
                continue
            down = row["kind"] == "key_down"
            if down == (key in held):
                continue
            if down:
                held.add(key)
            else:
                held.remove(key)
            if started:
                yield stamp - first, frozenset(held)
        if not started:
            yield 0, frozenset(held)


# Template boxes are in recorded 1920x1080 client coordinates. The search margin
# tolerates small shifts from camera alignment and UI fading.
TEMPLATES = {
    "spawn": (1716.67, (1180, 210, 1475, 435), (28, 24), .76),
    "spawn_stairs": (1716.67, (515, 145, 745, 405), (28, 25), .73),
    "return_item": (1743.30, (230, 995, 418, 1018), (6, 5), .78),
    "field_hud": (1716.67, (358, 754, 448, 891), (4, 4), .65),
    "bonfire_prompt": (17.0, (875, 922, 1055, 950), (22, 17), .63),
    "bonfire_title": (.10, (176, 128, 401, 183), (8, 7), .80),
    "bonfire_close": (.10, (345, 574, 432, 607), (8, 7), .72),
    "spell": (1722.40, (232, 664, 335, 801), (4, 4), .75),
    "reveal": (1722.48, (934, 319, 957, 350), (90, 79), .64),
    "reveal_shield": (1723.50, (990, 313, 1003, 348), (108, 84), .73),
    "arch": (1722.40, (804, 161, 885, 284), (100, 90), .61),
    "first_back": (1729.06, (874, 396, 985, 464), (65, 55), .54),
    "second_back": (1737.91, (916, 312, 1030, 395), (65, 58), .54),
    "souls": (1741.80, (1731, 940, 1809, 960), (13, 9), .58),
    "corpse": (1742.20, (892, 908, 1032, 943), (20, 30), .73),
    "confirm": (1743.30, (913, 916, 1006, 946), (22, 50), .73),
    "turn_stairs": (1734.53, (986, 64, 1196, 295), (220, 125), .66),
    "first_landing": (1733.15, (1060, 382, 1390, 625), (65, 68), .66),
    "second_landing": (1742.20, (1100, 405, 1465, 628), (65, 68), .66),
    "return_dialog": (1743.92, (854, 764, 1066, 792), (10, 12), .77),
    "return_firelink": (1743.92, (886, 823, 1035, 850), (11, 16), .78),
    "return_last": (1744.18, (865, 873, 1059, 902), (11, 16), .78),
}


BONFIRE_REFERENCE_TIME = 1716.67


class Vision:
    def __init__(self, recording, cv, np):
        self.cv, self.np = cv, np
        self.landmark_detector = cv.SIFT_create(nfeatures=1000)
        self.landmark_matcher = cv.BFMatcher()
        self.bonfire_points, self.bonfire_descriptors = self.bonfire_features(recording.frame(BONFIRE_REFERENCE_TIME))
        self.templates = {}
        for name, (stamp, box, _, _) in TEMPLATES.items():
            self.templates[name] = self.template_pixels(name, self.crop(recording.frame(stamp), box))

    @staticmethod
    def crop(frame, box):
        left, top, right, bottom = box
        return frame[top:bottom, left:right]

    def gray(self, image):
        return self.cv.cvtColor(image, self.cv.COLOR_BGR2GRAY)

    def template_pixels(self, name, image):
        gray = self.gray(image)
        # Text edges remain visible when scenery beneath the HUD changes.
        if name in ("bonfire_prompt", "return_item"):
            return self.cv.Sobel(gray, self.cv.CV_32F, 1, 0)
        return gray

    def locate(self, frame, name):
        _, (left, top, right, bottom), (dx, dy), _ = TEMPLATES[name]
        search_left, search_top = max(0, left - dx), max(0, top - dy)
        area = self.crop(frame, (search_left, search_top,
                                 min(frame.shape[1], right + dx), min(frame.shape[0], bottom + dy)))
        scores = self.cv.matchTemplate(self.template_pixels(name, area), self.templates[name],
                                       self.cv.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = self.cv.minMaxLoc(scores)
        return score, x + search_left - left, y + search_top - top

    def sees(self, frame, name):
        return self.locate(frame, name)[0] >= TEMPLATES[name][3]

    def spawn(self, frame):
        return self.sees(frame, "spawn") and self.sees(frame, "spawn_stairs")

    def field_hud(self, frame):
        return self.sees(frame, "field_hud") and not self.sees(frame, "return_dialog")

    def bonfire_menu(self, frame):
        return self.sees(frame, "bonfire_title") and self.sees(frame, "bonfire_close")

    def quick_item_icon(self, frame):
        return self.gray(frame[857:958, 245:328])

    def bonfire_features(self, frame):
        # Use architecture above the character and beside the stairs, away from
        # the lower HUD, messages, and the flame.
        view = self.cv.resize(self.gray(frame), (960, 540))
        mask = self.np.zeros_like(view)
        mask[:315, 235:940] = 255
        mask[130:340, 565:920] = 255
        return self.landmark_detector.detectAndCompute(view, mask)

    def near_bonfire(self, frame):
        if not self.field_hud(frame) or not self.sees(frame, "bonfire_prompt"):
            return False
        points, descriptors = self.bonfire_features(frame)
        if descriptors is None or len(descriptors) < 2:
            return False
        matches = [first for first, second in self.landmark_matcher.knnMatch(self.bonfire_descriptors, descriptors, k=2)
                   if first.distance < .72 * second.distance]
        if len(matches) < 19:
            return False
        reference = self.np.float32([self.bonfire_points[match.queryIdx].pt for match in matches])
        observed = self.np.float32([points[match.trainIdx].pt for match in matches])
        _, inliers = self.cv.findHomography(reference, observed, self.cv.RANSAC, 3.5)
        if inliers is None:
            return False
        matched = reference[inliers.ravel().astype(bool)]
        return (len(matched) >= 19 and len(matched) >= .50 * len(matches)
                and self.np.ptp(matched[:, 0]) >= 90 and self.np.ptp(matched[:, 1]) >= 55)

    def revealed(self, frame):
        return self.sees(frame, "arch") and (
            self.sees(frame, "reveal") or self.sees(frame, "reveal_shield"))

    def fp(self, frame):
        # Count blue pixels in the player's FP bar, excluding nearby green/red bars.
        blue, green, red = self.np.moveaxis(frame[95:108, 192:440], 2, 0).astype(self.np.int16)
        return int(self.np.count_nonzero((blue > red + 28) & (blue > green + 15)))

    def last_bonfire(self, frame):
        return self.return_choice(frame, "return_last", 869)

    def firelink_bonfire(self, frame):
        return self.return_choice(frame, "return_firelink", 819)

    def return_choice(self, frame, name, top):
        if not self.sees(frame, "return_dialog") or not self.sees(frame, name):
            return False
        blue, green, red = self.np.moveaxis(frame[top:top + 39, 850:1070], 2, 0).astype(self.np.int16)
        return int(self.np.count_nonzero((red > 100) & (red > green + 32) & (red > blue + 58))) > 100

    def return_loading(self, frame):
        sample = frame[::8, ::8]
        return sample.mean() < 12 and sample.std() < 24 and not self.field_hud(frame)

    def lock(self, frame, close=False):
        # The white/blue lock dot sits just below the knight's long red HP bar.
        area = frame[210:600, 580:1340].astype(self.np.int16)
        blue, green, red = self.np.moveaxis(area, 2, 0)
        bright = ((blue > 202) & (green > 168) & (red > 172) & (blue >= red)).astype("uint8")
        _, _, components, centers = self.cv.connectedComponentsWithStats(bright)
        bars = (red > 46) & (red > green * 1.6) & (red > blue * 1.55)
        for (_, _, width, height, count), (cx, cy) in zip(components[1:], centers[1:]):
            if not (4 <= width <= 21 and 3 <= height <= 20 and 9 <= count <= 245):
                continue
            x, y = int(cx), int(cy)
            if close and not (260 <= x <= 480 and 80 <= y <= 315):
                continue
            above = bars[max(0, y - 40):max(0, y - 8), max(0, x - 74):x + 74]
            if above.size and int(above.sum(axis=1).max()) >= (90 if close else 55):
                return True
        return False


def calibration_frame_name(seconds):
    return f"frame_{round(seconds * 100):06d}.png"


class CalibrationFrames:
    def __init__(self, folder, cv, np):
        self.folder, self.cv, self.np = folder, cv, np

    def frame(self, seconds):
        path = self.folder / calibration_frame_name(seconds)
        encoded = self.np.frombuffer(path.read_bytes(), dtype=self.np.uint8)
        frame = self.cv.imdecode(encoded, self.cv.IMREAD_COLOR) if encoded.size else None
        if frame is None or frame.shape[:2] != (GEOMETRY[1], GEOMETRY[0]):
            raise RouteStop(f"校准帧格式或尺寸不正确 · {path.name}")
        return frame


def load_calibrated_vision(cv, np, vision_type=Vision):
    frames = REFERENCE.with_name(CALIBRATION_FOLDER)
    original = (REFERENCE / "route.avi").is_file()
    if frames.is_dir():
        try:
            return vision_type(CalibrationFrames(frames, cv, np), cv, np)
        except (OSError, RouteStop, cv.error) as exc:
            if not original:
                raise RouteStop(f"精简画面校准不可用，请重新解压完整的校准目录 · {exc}") from exc
    if not original:
        raise RouteStop(f"缺少画面识别基准。请恢复 data/{CALIBRATION_FOLDER} 或本机原始校准录像。")
    recording = Recording(REFERENCE, cv)
    try:
        return vision_type(recording, cv, np)
    finally:
        recording.video.release()


def export_calibration_frames(recording, destination):
    if destination.exists():
        raise RouteStop("校准帧导出目录已存在，请选新目录。")
    destination.parent.mkdir(parents=True, exist_ok=True)
    times = {BONFIRE_REFERENCE_TIME, *(entry[0] for entry in TEMPLATES.values())}
    with TemporaryDirectory(dir=destination.parent) as temporary:
        staging = Path(temporary) / "frames"
        staging.mkdir()
        for seconds in sorted(times):
            ok, png = recording.cv.imencode(".png", recording.frame(seconds),
                                           [recording.cv.IMWRITE_PNG_COMPRESSION, 6])
            if not ok:
                raise RouteStop(f"无法无损导出校准帧 · {seconds:.2f} 秒")
            png.tofile(str(staging / calibration_frame_name(seconds)))
        staging.rename(destination)
    return len(times)


class KeyboardInput(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                ("timestamp", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class MouseInput(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG), ("data", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("timestamp", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class InputData(ctypes.Union):
    _fields_ = [("keyboard", KeyboardInput), ("mouse", MouseInput)]


class InputPacket(ctypes.Structure):
    _fields_ = [("kind", wintypes.DWORD), ("data", InputData)]


SCAN_CODES = {"w": 0x11, "a": 0x1E, "s": 0x1F, "d": 0x20, "shift": 0x2A, "space": 0x39,
              "q": 0x10, "e": 0x12, "r": 0x13, "f": 0x21,
              "arrow_left": 0x4B, "arrow_right": 0x4D, "up": 0x48, "down": 0x50}
EXTENDED_KEYS = {"arrow_left", "arrow_right", "up", "down"}
MOUSE_BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010)}


class Game:
    def __init__(self, screen, windows, info, np, stopped, listener):
        self.screen, self.windows, self.info = screen, windows, info
        self.np, self.stopped = np, stopped
        self.listener = listener
        self.held = set()
        self.access_verified = False
        self.checked_frame = None
        self._send_input = windows.u.SendInput
        self._send_input.argtypes = (wintypes.UINT, ctypes.POINTER(InputPacket), ctypes.c_int)
        self._send_input.restype = wintypes.UINT

    def check_stop(self):
        if self.stopped.is_set():
            raise RouteCancelled("已请求停止")
        if not self.listener.is_alive():
            raise RouteStop("停止热键监听中断")

    def guard(self):
        self.check_stop()
        if not self.access_verified:
            if not self.windows.can_send_to(self.info.pid):
                raise RouteStop("游戏权限高于工具或无法确认权限。请让游戏和工具都以普通用户身份运行。")
            self.access_verified = True
            self.check_stop()
        if self.windows.current() != self.info:
            foreground = self.windows.foreground_handle()
            if foreground and foreground == getattr(self.windows, "tool_hwnd", None):
                self.stopped.set()
                raise RouteCancelled("已切回工具，停止当前任务")
            if foreground != self.info.hwnd:
                raise GameFocusLost()
            raise GameWindowUnavailable("魂3窗口位置、尺寸或 DPI 发生变化，或无法确认窗口")

    def recover_focus(self, log):
        started = time.monotonic()
        requests = 0
        next_request = FOCUS_REQUEST_TIMES[0]
        while True:
            try:
                self.guard()
            except GameFocusLost:
                pass
            else:
                log("已确认魂3回到前台，正在核对游戏画面")
                return
            elapsed = time.monotonic() - started
            if elapsed >= FOCUS_RECOVERY_TIMEOUT:
                raise GameFocusTimeout("等待魂3回到前台超时")
            if requests < len(FOCUS_REQUEST_TIMES) and elapsed >= next_request:
                self.check_stop()
                accepted = self.windows.activate(self.info.hwnd, self.info.pid, restore=True)
                requests += 1
                if requests < len(FOCUS_REQUEST_TIMES):
                    # Never fire missed requests back-to-back after a stalled Windows call.
                    next_request = max(FOCUS_REQUEST_TIMES[requests], time.monotonic() - started + 1.)
                result = "请求成功，正在核对前台" if accepted else "暂未切回，可手动切回游戏"
                log(f"切回魂3 {requests}/{len(FOCUS_REQUEST_TIMES)} · {result}")
                # Windows may accept a request before activation finishes. Only guard()
                # can verify the original HWND, PID, client bounds and DPI.
                continue
            self.stopped.wait(min(.05, FOCUS_RECOVERY_TIMEOUT - elapsed))

    def replay_screen(self):
        if isinstance(self.screen, WindowFrameSource):
            return nullcontext(self.screen)
        return open_desktop(self.info, self.stopped, self.screen)

    def frame(self, screen=None):
        self.guard()
        info = self.info
        # The timed battle recorder supplies its own screen. Never delay it,
        # or key release, to wait for a new frame. Only idle reads may retry.
        passive = screen is None and not self.held
        screen = self.screen if screen is None else screen
        region = {"left": info.x, "top": info.y, "width": info.width, "height": info.height}
        for attempt in range(6):
            try:
                raw = screen.grab(region)
                break
            except WindowFrameError as exc:
                self.guard()
                if not passive or not isinstance(exc, WindowFrameStale) or attempt == 5:
                    raise GameWindowUnavailable(str(exc)) from exc
                self.wait(.08)
        self.guard()
        return self.np.asarray(raw)[:, :, :3]

    def _check_action_frame(self):
        try:
            if isinstance(self.screen, (WindowFrameSource, DesktopFrames)):
                stamp, pixels = self.screen.current_frame()
                if stamp != self.checked_frame:
                    # Loading screens may be observed. No new input until the scene is visible.
                    sample = self.np.asarray(pixels)[::16, ::16, :3]
                    if not sample.size or sample.max() < 3:
                        raise WindowFrameError("游戏画面为黑屏。")
                    self.checked_frame = stamp
        except WindowFrameError as exc:
            self.stopped.set()
            raise RouteStop("画面无法确认，已停止输入。" + str(exc)) from exc
        self.check_stop()

    def send_input(self, count, batch, size):
        # Replay batches are guarded just before dispatch. Key-up cleanup below
        # must still work after the stop signal or the last valid game frame.
        self._check_action_frame()
        return self._send_input(count, batch, size)

    def send(self, packet):
        if self._send_input(1, ctypes.byref(packet), ctypes.sizeof(packet)) != 1:
            raise RouteStop("Windows 未接收模拟输入")

    def key(self, name, pressed):
        if pressed:
            self.guard()
            self._check_action_frame()
        if name in MOUSE_BUTTONS:
            packet = InputPacket(0, InputData(mouse=MouseInput(flags=MOUSE_BUTTONS[name][not pressed])))
        else:
            flags = 0x0008 | int(name in EXTENDED_KEYS) | (0 if pressed else 0x0002)
            packet = InputPacket(1, InputData(keyboard=KeyboardInput(scan=SCAN_CODES[name], flags=flags)))
        self.send(packet)
        if pressed:
            self.held.add(name)
        else:
            self.held.discard(name)

    def move_camera(self, x, y=0):
        self.guard()
        self._check_action_frame()
        self.send(InputPacket(0, InputData(mouse=MouseInput(x=x, y=y, flags=0x2001))))

    def keys(self, names):
        for key in sorted(self.held - names):
            self.key(key, False)
        for key in sorted(names - self.held, key=lambda name: (name == "space", name)):
            self.key(key, True)

    def release(self):
        for key in tuple(self.held):
            try:
                self.key(key, False)
            except RouteStop:
                print(f"Windows 未确认释放 {key}", flush=True)

    def wait(self, seconds):
        end = time.monotonic() + seconds
        while (remaining := end - time.monotonic()) > 0:
            self.guard()
            time.sleep(min(remaining, .02))

    def tap(self, name):
        self.key(name, True)
        try:
            self.wait(.10)
        finally:
            self.key(name, False)


class ConcordRoute:
    def __init__(self, game, recording, vision, log, mouse_step):
        self.game, self.recording, self.vision = game, recording, vision
        self.log, self.mouse_step = log, mouse_step

    def observe(self, predicate, seconds, stable=2):
        return observe_frames(self.game, predicate, seconds, stable, interval=.045)

    def required(self, predicate, seconds, message, stable=2):
        frame = self.observe(predicate, seconds, stable)
        if frame is None:
            raise RouteStop(message)
        return frame

    def match(self, name):
        return lambda frame: self.vision.sees(frame, name)

    def motion(self, first, last, stop_on=None, inspect=None, check_after=0):
        changes = list(self.recording.motion(first, last))
        end = last - first
        index = 0
        start = time.monotonic()
        consecutive = 0
        try:
            while (elapsed := time.monotonic() - start) < end:
                if inspect is not None:
                    inspect()
                if stop_on is not None and elapsed >= check_after:
                    consecutive = consecutive + 1 if stop_on(self.game.frame()) else 0
                    if consecutive >= 2:
                        return True
                while index < len(changes) and changes[index][0] <= elapsed:
                    self.game.keys(changes[index][1])
                    index += 1
                next_change = changes[index][0] if index < len(changes) else end
                self.game.wait(min(.045, max(0, next_change - (time.monotonic() - start))))
        finally:
            self.game.release()
        return False

    def hide(self):
        self.log("上坡，等第一名银骑士露头")
        if not self.motion(START, CAST + .12, self.vision.revealed, check_after=CAST - START - .55):
            self.required(self.vision.revealed, 1.6, "未确认门洞里的第一名银骑士")
        frame = self.required(self.match("spell"), .45, "快捷栏未确认隐身法术", stable=1)
        before = self.vision.fp(frame)
        self.log("施放一次隐身")
        self.game.tap("right")
        self.required(lambda image: before - self.vision.fp(image) >= 28, 2.35,
                      "未确认隐身施法消耗 FP")
        self.game.wait(.30)

    def backstab(self, number, before, attack_time, back):
        self.log(f"接近并绕背第 {number} 名银骑士")
        self.motion(before, attack_time)
        self.required(lambda frame: self.vision.lock(frame, close=True) and self.vision.sees(frame, back),
                      .24, f"未确认第 {number} 名骑士的近身绕背位置", stable=1)
        # W was still held for the attack in the recording. Do not convert it
        # into a standing attack or continue swinging after an uncertain hit.
        try:
            self.game.key("w", True)
            self.game.tap("left")
            self.game.wait(.10)
        finally:
            self.game.release()

    def pickup(self, number, attack_time, first, last, landing):
        self.log(f"检查第 {number} 名骑士的落点")
        prompt = self.match("corpse")
        kill_observed = False

        def inspect():
            nonlocal kill_observed
            if not kill_observed:
                kill_observed = self.vision.sees(self.game.frame(), "souls")

        # Keep the recording's post-backstab pause and observe the soul award
        # while approaching the corpse. Never attempt a pickup before the award.
        self.game.wait(first - attack_time - .20)
        found = self.motion(first, last, prompt, inspect)
        if not found:
            found = prompt(self.game.frame())
        if not kill_observed:
            self.required(self.match("souls"), .65, f"未确认第 {number} 名骑士击杀", stable=1)
        self.log(f"确认击杀第 {number} 名银骑士")
        if found:
            self.game.tap("e")
            frame = self.required(self.match("confirm"), 1.20, f"第 {number} 次拾取结果不明确", stable=1)
            self.log(f"已拾取第 {number} 名骑士的掉落", frame)
            self.game.tap("e")
        else:
            frame = self.required(self.match(landing), .45, "无法确认已到尸体落点", stable=2)
            # Without a prompt, the candidate only proceeds from the recorded
            # loot position. A bright loot glow there makes it stop for review.
            region = frame[500:810, 810:1110].astype(self.vision.np.int16)
            blue, green, red = self.vision.np.moveaxis(region, 2, 0)
            if self.vision.np.count_nonzero((red > 220) & (green > 191) & (blue < green - 18)) > 15:
                raise RouteStop("尸体附近仍有疑似掉落光点")
            self.log(f"第 {number} 个落点未出现可拾取提示", frame)

    def turn_upstairs(self):
        self.log("转镜头找回上楼方向")
        stable = 0
        for _ in range(30):
            score, x, y = self.vision.locate(self.game.frame(), "turn_stairs")
            if score >= TEMPLATES["turn_stairs"][3]:
                if abs(x) <= 45 and abs(y) <= 50:
                    stable += 1
                    if stable == 2:
                        return
                    self.game.wait(.055)
                    continue
                stable = 0
                dx = max(-self.mouse_step, min(self.mouse_step, round(x * .16)))
                dy = max(-18, min(18, round(y * .16)))
                self.game.move_camera(dx, dy)
            else:
                stable = 0
                self.game.move_camera(self.mouse_step)
            self.game.wait(.075)
        raise RouteStop("镜头未能转回录制中的上楼方向")

    def select_return_item(self, frame):
        limit = TEMPLATES["return_item"][3]
        for switches in range(QUICK_ITEM_SWITCH_LIMIT + 1):
            if not self.vision.field_hud(frame):
                raise RouteStop("切换道具前未确认游戏操作画面")
            score = self.vision.locate(frame, "return_item")[0]
            self.log(f"快捷栏检查 · 已切换 {switches} 次 · 残骸名称匹配 {score:.3f} / {limit:.2f}")
            if score >= limit:
                confirmed = self.required(
                    lambda image: self.vision.field_hud(image) and self.vision.sees(image, "return_item"),
                    .55, "快捷栏道具名称识别不稳定，请检查 HUD 和画面")
                self.log("确认选中螺旋剑残骸", confirmed)
                return
            if switches >= QUICK_ITEM_SWITCH_LIMIT:
                raise RouteStop("快捷栏一轮内未找到螺旋剑残骸，请确认已装备并保留方向键下切换道具")
            previous = self.vision.quick_item_icon(frame)

            def switched(image):
                if not self.vision.field_hud(image):
                    return False
                icon = self.vision.quick_item_icon(image)
                return (self.vision.sees(image, "return_item")
                        or self.vision.cv.absdiff(previous, icon).mean() >= 9)

            self.log("按方向键 ↓ 切换快捷道具")
            self.game.tap("down")
            self.game.wait(.12)
            frame = self.required(switched, .65, "方向键下未切换快捷道具，请检查快捷栏和键位")

    def prepare(self, return_only=False):
        frame = self.required(lambda image: self.vision.field_hud(image) or self.vision.bonfire_menu(image),
                              2.0, "未识别当前画面，请回到亚诺尔隆德篝火")
        if self.vision.bonfire_menu(frame):
            self.log("已识别亚诺尔隆德篝火菜单，正在退出")
            self.game.tap("q")
            # The field HUD reappears before the stand-up animation finishes.
            # The rest prompt confirms the character can interact again.
            self.required(lambda image: self.vision.field_hud(image)
                          and self.vision.sees(image, "bonfire_prompt"), START_SETTLE_SECONDS,
                          "退出篝火菜单后未看到休息提示，请等角色站稳并确认在篝火旁")
            self.log("角色已站稳，正在回火复位站位和镜头")
            self.reset()
            return
        if not self.vision.spawn(frame):
            self.log("等待角色站稳并识别篝火起点")
            frame = self.required(
                lambda image: self.vision.field_hud(image)
                and (self.vision.spawn(image) or self.vision.near_bonfire(image)),
                START_SETTLE_SECONDS,
                "等待后仍未识别篝火起点，请站到出现「在营火处休息」提示的位置",
            )
        at_start = self.vision.spawn(frame)
        if not at_start:
            self.log("已确认在亚诺尔隆德篝火旁，正在回火复位站位和镜头")
        if return_only or not at_start:
            self.reset()
        else:
            self.select_return_item(frame)

    def reset(self):
        self.log("回亚诺尔隆德篝火")
        frame = self.required(self.vision.field_hud, .80, "返程前未确认游戏操作画面")
        self.select_return_item(frame)
        self.log("按 R 使用残骸，等待返程菜单")
        self.game.tap("r")
        dialog = self.required(self.match("return_dialog"), 2.0, "未确认返程目的地菜单")
        if not self.vision.last_bonfire(dialog):
            self.log("已识别返程菜单，按方向键 ↓ 选择最后休息的篝火", dialog)
            self.game.tap("down")
        choice = self.required(self.vision.last_bonfire, 1.0, "未确认选中最后休息的篝火")
        self.log("确认高亮的是最后休息的篝火，按 E 返程", choice)
        deadline = time.monotonic() + 36.0
        self.game.tap("e")
        self.required(self.vision.return_loading, 12.0, "按 E 后未确认出现返程加载画面")
        self.log("已看到返程加载，等待亚诺尔隆德篝火")
        frame = self.required(lambda image: self.vision.field_hud(image) and self.vision.spawn(image),
                              deadline - time.monotonic(), "加载后未确认回到亚诺尔隆德的起点")
        self.log("确认回到亚诺尔隆德篝火", frame)

    def run(self, mode="double"):
        self.prepare(return_only=mode == "return")
        if mode == "return":
            return
        self.hide()
        self.backstab(1, 1724.47, ATTACK_FIRST, "first_back")
        self.pickup(1, ATTACK_FIRST, 1731.51, 1733.41, "first_landing")
        if mode == "double":
            self.turn_upstairs()
            self.backstab(2, 1734.45, ATTACK_SECOND, "second_back")
            self.pickup(2, ATTACK_SECOND, 1740.70, 1742.42, "second_landing")
        self.reset()


def audit(recording, vision):
    checks = [
        ("起点", vision.spawn, 1716.67, 1720),
        ("回火后起点", vision.spawn, 1757.9, 1756),
        ("可操作的游戏画面", vision.field_hud, 1716.67, 1743.92),
        ("休息提示", lambda frame: vision.sees(frame, "bonfire_prompt"), 17.0, 1742.2),
        ("亚诺尔隆德篝火菜单", vision.bonfire_menu, 2.0, 1743.92),
        ("使用栏的螺旋剑残骸", lambda frame: vision.sees(frame, "return_item"), 1743.3, 17.0),
        ("第一骑士露头", vision.revealed, 1722.48, 1721.8),
        ("隐身法术", lambda frame: vision.sees(frame, "spell"), 1722.4, 1716.67),
        ("第一骑士绕背", lambda frame: vision.lock(frame, close=True)
         and vision.sees(frame, "first_back"), 1729.06, 1726.97),
        ("第二骑士绕背", lambda frame: vision.lock(frame, close=True)
         and vision.sees(frame, "second_back"), 1737.91, 1735.8),
        ("第一骑士击杀魂数", lambda frame: vision.sees(frame, "souls"), 1733.15, 1732.75),
        ("第二骑士击杀魂数", lambda frame: vision.sees(frame, "souls"), 1741.8, 1739),
        ("第一骑士拾取提示", lambda frame: vision.sees(frame, "corpse"), 1733.3, 1733.45),
        ("第二骑士拾取提示", lambda frame: vision.sees(frame, "corpse"), 1742.2, 1742.5),
        ("拾取弹窗", lambda frame: vision.sees(frame, "confirm"), 1733.95, 1742.2),
        ("转回楼梯", lambda frame: vision.sees(frame, "turn_stairs"), 1734.53, 1733.15),
        ("最后休息的篝火高亮", vision.last_bonfire, 1744.18, 1743.92),
        ("返程进入加载", vision.return_loading, 1748, 1746),
    ]
    for label, predicate, positive, negative in checks:
        if not predicate(recording.frame(positive)) or predicate(recording.frame(negative)):
            raise RouteStop(f"离线画面检查失败：{label}")
        print(f"通过 {label}")
    fp_before = vision.fp(recording.frame(1722.4))
    fp_after = vision.fp(recording.frame(1724.4))
    if fp_before - fp_after < 28:
        raise RouteStop(f"录像中的施法 FP 变化未通过：{fp_before} → {fp_after}")
    for first, last in ((1724.47, ATTACK_FIRST), (1734.45, ATTACK_SECOND)):
        if not any("q" in keys for _, keys in recording.motion(first, last)):
            raise RouteStop("绕背片段没有锁定按键")
    print("参考录像检查通过")


def run_journaled(windows, info, stopped, listener, mode, rounds, mouse_step, notify, replay=None, *,
                  reference_name=None, travel_folders=(), coin_reference=None, material_trial=None, campaign=None,
                  started_at=None, auto_loadout=True):
    import cv2
    import mss
    import numpy as np

    prefix = (f"{mode}_" if campaign else f"{mode}_{material_trial[0]}_" if material_trial else
              {"farm": "concord_farm_", "travel": "concord_travel_"}.get(mode, "concord_run_"))
    folder = DATA / (prefix + dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    folder.mkdir(parents=True)
    notify("path", folder)
    with (folder / "run.jsonl").open("w", encoding="utf-8", buffering=1) as journal:
        record_started = time.monotonic() if started_at is None else started_at

        from recording_storage import trim
        next_check = 0

        def log(message, frame=None, *, proof=None, proof_confirmed=False, notice=None, movement=None, demo_result=None):
            nonlocal next_check
            if frame is not None and (material_trial or mode in ("campaign", "campaign_demo")) and not (
                    notice or proof or (material_trial and "未看清" in message) or any(
                        word in message for word in ("未确认", "停止", "失败", "异常", "死亡", "中断", "未识别", "保留", "偏离"))):
                frame = None
            seconds = time.monotonic() - record_started
            filename = None
            if frame is not None:
                try:
                    ok, png = cv2.imencode(".png", frame)
                    if ok:
                        filename = proof or f"{seconds:.3f}.png"
                        png.tofile(str(folder / filename))
                except (OSError, cv2.error):
                    if not material_trial or proof:
                        raise
                    # A diagnostic image is optional. Keep the actual failure in the journal.
                    filename = None
            if proof and not filename:
                raise RouteStop("无法保存约定之证拾取截图")
            entry = {"elapsed_s": seconds, "step": message, "frame": filename}
            if proof:
                entry["proof_confirmed"] = proof_confirmed
            if notice is not None:
                entry["notice"] = notice
            if demo_result is not None and mode == "campaign_demo":
                entry["demo_result"] = demo_result
            if movement is not None:
                # Retain individual examples in trials and demos only. Long-running
                # farming keeps just the small per-round totals in the normal log.
                entry["movement"] = (movement if material_trial or mode == "campaign_demo" else
                                     {k: v for k, v in movement.items() if k != "samples"})
            journal.write(json.dumps(entry, ensure_ascii=False) + "\n")
            if campaign or material_trial or mode == "farm":
                try:
                    if filename or seconds >= next_check:
                        next_check = seconds + 30
                        if journal.tell() > 8_000_000:
                            # Only the active journal is writable. Keep the latest elapsed timestamp.
                            journal.seek(0)
                            journal.truncate()
                            journal.write(json.dumps(entry, ensure_ascii=False) + "\n")
                        trim(DATA, active=folder)
                except OSError:
                    pass
            if proof:
                notify("proof", (folder / filename, proof_confirmed))
            notify("step", entry)

        evidence = None
        try:
            info = prepare_geometry(windows, info, stopped)
            if campaign:
                if campaign.demo:
                    label, count = "路线演示", f"{len(campaign.routes)} 项，未完成时各重试一次"
                else:
                    label, count = ("传送验证", "一次往返") if campaign.verify_only else ("誓约刷取", "按目标刷取")
            elif material_trial:
                from material_routes import ROUTE_MATERIALS, run_material_trial

                material_id, reference = material_trial
                label, count = f"{ROUTE_MATERIALS[material_id][0]} · 单次试跑", "1 轮"
            elif mode == "farm":
                label, count = "长期刷取", "持续运行"
            elif mode == "travel":
                label, count = "传送验证", "一次往返"
            elif mode in RECOVERY_ROUNDS:
                label = "10 轮连续试跑" if mode == "loop10" else "恢复循环"
                count = f"{rounds} 轮"
            else:
                label = "双背刺回放" if mode == "replay" else ROUTE_MODES[mode]
                count = f"{rounds} 轮"
            with open_game_screen(info, stopped) as (screen, source):
                log(f"{label} · {count} · 已确认魂3前台 · "
                    f"{info.width}×{info.height} / DPI {info.dpi} · {source}")
                game = Game(screen, windows, info, np, stopped, listener)
                try:
                    if campaign:
                        from farm_campaign import run_campaign

                        return run_campaign(game, campaign, folder, cv2, log)
                    game.guard()
                    if material_trial:
                        log(f"参考录像：{reference.name}")
                        run_material_trial(game, material_id, reference, folder, cv2, log, auto_loadout=auto_loadout)
                        return
                    if mode == "travel":
                        from recovery_loop import run_travel_check

                        run_travel_check(game, replay, travel_folders, cv2, log)
                        return
                    if mode in RECOVERY_ROUNDS:
                        from recovery_loop import run_recovery_loop

                        run_recovery_loop(game, replay, folder, cv2, log, rounds=rounds,
                                          reference_name=reference_name, travel_folders=travel_folders,
                                          coin_reference=coin_reference)
                        return
                    if replay is not None:
                        from recovery_loop import run_replay

                        run_replay(game, replay, folder, cv2, log)
                        return
                    log("正在加载参考录像")
                    recording = Recording(REFERENCE, cv2)
                    try:
                        vision = Vision(recording, cv2, np)
                        route = ConcordRoute(game, recording, vision, log, mouse_step)
                        for number in range(1, rounds + 1):
                            game.guard()
                            log(f"开始第 {number}/{rounds} 轮 · 检查篝火起点")
                            route.run(mode)
                            log(f"第 {number}/{rounds} 轮完成")
                    finally:
                        recording.video.release()
                except RouteCancelled:
                    raise
                except Exception:
                    game.release()
                    try:
                        evidence = game.frame()
                    except (RouteStop, OSError, mss.exception.ScreenShotError):
                        pass
                    raise
                finally:
                    game.release()
        except RouteCancelled:
            log("已按要求停止")
            raise
        except Exception as exc:
            log(f"停止：{exc}", evidence)
            if isinstance(exc, (cv2.error, mss.exception.ScreenShotError, ValueError)):
                raise RouteStop(str(exc)) from exc
            raise
        finally:
            if started_at is not None:
                duration = time.monotonic() - record_started
                journal.write(json.dumps({"elapsed_s": duration, "step": "任务运行结束", "frame": None,
                                          "task_finished": True}, ensure_ascii=False) + "\n")
                notify("duration", duration)


def live(mode, rounds, mouse_step):
    from raw_input import RawInput
    from hotkeys import ShortcutState

    windows = RouteWindows()
    stopped = threading.Event()
    try:
        settings = json.loads((BASE / "settings.json").read_text(encoding="utf-8-sig"))
        shortcuts = ShortcutState(settings.get("hotkeys"))
    except (OSError, ValueError, AttributeError):
        shortcuts = ShortcutState()
    held = set()
    print(f"停止快捷键 {shortcuts.labels['stop']}", flush=True)

    def on_input(kind, fields):
        if (kind in ("key_down", "key_up") and
                shortcuts.feed(kind, fields, held, "", "route", lambda: False).action == "stop"):
            stopped.set()

    listener = RawInput(on_input, lambda _: stopped.set())
    listener.start()
    try:
        if not listener.ready.wait(3) or listener.error:
            raise RouteStop(listener.error or "停止热键监听启动超时")
        info = acquire_game(windows, stopped, listener)

        def notify(kind, value):
            print(f"记录：{value}" if kind == "path" else value["step"], flush=True)

        run_journaled(windows, info, stopped, listener, mode, rounds, mouse_step, notify)
    finally:
        listener.close()


def main():
    parser = argparse.ArgumentParser(description="亚诺尔隆德双银骑士单次隐身路线")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--audit", action="store_true", help="只核对参考录像")
    mode.add_argument("--live", action="store_true", help="实际运行候选路线")
    mode.add_argument("--export-calibration", type=Path, metavar="目录", help="从原片提取运行所需的无损校准帧")
    parser.add_argument("--mode", choices=ROUTE_MODES, default="double")
    parser.add_argument("--rounds", type=int, default=1, choices=range(1, 11), metavar="1..10")
    parser.add_argument("--mouse-step", type=int, default=70, choices=range(10, 121), metavar="10..120")
    args = parser.parse_args()
    try:
        if args.live:
            enable_dpi()
            live(args.mode, args.rounds, args.mouse_step)
        else:
            import cv2
            import numpy as np

            recording = Recording(REFERENCE, cv2)
            try:
                if args.export_calibration is not None:
                    exported = export_calibration_frames(recording, args.export_calibration)
                    print(f"已导出 {exported} 张无损校准帧 · {args.export_calibration}")
                else:
                    audit(recording, Vision(recording, cv2, np))
            finally:
                recording.video.release()
    except (OSError, RouteStop) as exc:
        print(f"结束：{exc}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
