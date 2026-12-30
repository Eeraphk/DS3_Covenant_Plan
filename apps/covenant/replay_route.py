"""Play one short Raw Input recording and keep timing and gameplay evidence."""

from collections.abc import Callable
import ctypes
import json
from dataclasses import dataclass, field
from pathlib import Path
import threading
import time

try:
    from mss.exception import ScreenShotError
except (ImportError, OSError):
    # Keep the progress UI importable. The device check blocks playback in this case.
    class ScreenShotError(Exception):
        pass

from capture import APP_DIR, DATA, FPS, MATERIAL_CLIP_SECONDS
from game_frames import WindowFrameSource
from replay_sync import ReplaySync, effective_timing, straight_intervals
from concord_route import (
    GEOMETRY, GameFocusLost, InputData, InputPacket, KeyboardInput, MouseInput, Recording,
    RecoverableRouteStop, RouteCancelled, RouteStop, SCAN_CODES, load_calibrated_vision,
)


NS = 1_000_000_000
MAX_CLIP_SECONDS = 90
MAX_LATE_NS = 10_000_000
PRECISE_TAIL_NS = 1_000_000
MOUSE_EDGES = (
    (0x001, 0x002, 0x0002, 0x0004, 0),
    (0x004, 0x008, 0x0008, 0x0010, 0),
    (0x010, 0x020, 0x0020, 0x0040, 0),
    (0x040, 0x080, 0x0080, 0x0100, 1),
    (0x100, 0x200, 0x0080, 0x0100, 2),
)


def keyboard(scan, extended, down):
    flags = 0x0008 | int(extended) | (0 if down else 0x0002)
    return InputPacket(1, InputData(keyboard=KeyboardInput(scan=scan, flags=flags)))


def mouse(flags, data=0, x=0, y=0):
    return InputPacket(0, InputData(mouse=MouseInput(x=x, y=y, flags=flags, data=data)))


@dataclass(frozen=True)
class Report:
    ns: int
    packets: tuple
    edges: tuple
    input_batch: ctypes.Array = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        # Encode once when loading the route, before any playback deadlines.
        object.__setattr__(self, "input_batch", (InputPacket * len(self.packets))(*self.packets))

    @property
    def release_only(self):
        if not self.edges or any(down for _, _, down in self.edges):
            return False
        # A mouse-up can also carry movement or a wheel event.
        return not any(p.kind == 0 and p.data.mouse.flags & (0x0001 | 0x0800 | 0x1000)
                       for p in self.packets)


def decode_report(row):
    """Translate one Raw Input row without merging reports or dropping key repeats."""
    kind = row["kind"]
    if kind in ("key_down", "key_up"):
        scan, flags = row["scan"], row["flags"]
        down = kind == "key_down"
        if not 0 < scan < 0x80 or flags & ~0x03 or down == bool(flags & 1):
            raise ValueError("不支持的键盘扫描码或标志")
        extended = bool(flags & 2)
        packet = keyboard(scan, extended, down)
        edges = ((("key", scan, extended), keyboard(scan, extended, False), down),)
        return (packet,), edges
    if kind != "mouse_packet":
        raise ValueError("缺少原始鼠标报告")
    x, y, flags, data = (row[key] for key in ("x", "y", "button_flags", "button_data"))
    if row["relative"] is not True:
        raise ValueError("发现绝对坐标鼠标报告，请用相对鼠标重新录制")
    if flags & ~0xFFF or flags & 0xC00 == 0xC00:
        raise ValueError("不支持的鼠标按钮组合")
    common = 0x2001 if x or y else 0  # MOVE | MOVE_NOCOALESCE
    packets, edges = [], []
    for raw_down, raw_up, send_down, send_up, button_data in MOUSE_EDGES:
        key = ("mouse", raw_down)
        for raw_flag, send_flag, down in ((raw_down, send_down, True), (raw_up, send_up, False)):
            if flags & raw_flag:
                edges.append((key, mouse(send_up, button_data), down))
                if button_data or flags & raw_down and flags & raw_up:
                    packets.append(mouse(send_flag, button_data))
                else:
                    common |= send_flag
    if flags & 0xC00:
        # X buttons and wheel events each need their own mouseData.
        packets.append(mouse(0x0800 if flags & 0x400 else 0x1000, data))
    if common:
        packets.insert(0, mouse(common, x=x, y=y))
    return tuple(packets), tuple(edges)


def read_jsonl(path):
    with path.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source]


def recording_context(meta):
    context = meta.get("metadata")
    return context if isinstance(context, dict) else {}


def replay_metadata(folder, *, material_trial=False, travel=False):
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    if not isinstance(meta, dict):
        raise ValueError("录像清单格式不正确")
    if meta.get("input_source") != "win32_raw_input":
        raise ValueError("旧录像缺少原始鼠标位移，请录制新的双背刺片段")
    if meta.get("purpose") != "capture" or meta.get("status") != "complete" or not meta.get("video_verified"):
        raise ValueError("请选择已完成的正式录像")
    if recording_context(meta).get("material_route_id") and not material_trial:
        raise ValueError("这段录像用于材料路线单次试跑，请在「材料路线」中打开。")
    if recording_context(meta).get("travel_leg") and not travel:
        raise ValueError("这段录像用于传送，请在相应材料的传送录制入口查看。")
    limit = MATERIAL_CLIP_SECONDS if material_trial else MAX_CLIP_SECONDS
    # The capture gate measures the stop a few milliseconds after the last frame.
    allowance = 1 if material_trial and meta.get("stop_reason") == "duration_limit" else 0
    if not 0 < float(meta["elapsed_s"]) <= limit + allowance:
        raise ValueError(f"请选择 {limit} 秒以内的一轮录像")
    return meta


def latest_replay():
    for folder in sorted(DATA.glob("route_*"), reverse=True):
        try:
            replay_metadata(folder)
        except (OSError, ValueError, TypeError, KeyError):
            continue
        return folder
    return None


@dataclass(frozen=True)
class ReplayPlan:
    folder: Path
    start_frame: int
    first_ns: int
    reports: tuple
    duration_ns: int
    max_queue_age_ms: int

    @classmethod
    def load(cls, folder, *, material_trial=False, hints=None):
        try:
            meta = replay_metadata(folder, material_trial=material_trial)
            rows = read_jsonl(folder / "inputs.jsonl")
            frames = read_jsonl(folder / "frames.jsonl")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise RouteStop(f"不能回放这段录像。{exc}") from exc
        return cls.from_rows(folder, meta, rows, frames, material_trial=material_trial, hints=hints)

    @classmethod
    def from_rows(cls, folder, meta, rows, frames, *, material_trial=False, hints=None):
        """Build from validated metadata and the same rows used to locate the start frame."""
        try:
            geometry = tuple(meta["client_window"][key] for key in ("width", "height", "dpi"))
            if geometry != GEOMETRY:
                raise ValueError("回放需要 1920×1080、DPI 96 的录制画面")
            if len(rows) != sum(meta["counts"].get(key, 0) for key in ("mouse_packet", "key_down", "key_up")):
                raise ValueError("输入日志条数与录制清单不符")
            reports = []
            first = last = -1
            held = {}
            clipped_start = False
            motion = key_down = click = False
            for row in rows:
                stamp = row["t_ns"]
                if type(stamp) is not int or stamp < max(0, last) or stamp > meta["elapsed_s"] * NS:
                    raise ValueError("输入时间戳不完整或顺序错误")
                last = stamp
                packets, edges = decode_report(row)
                if material_trial and edges:
                    # F8 can start in the middle of a press. Never release a key
                    # we did not press, or discard motion bundled with a mouse-up.
                    orphan = {key for key, _, down in edges if not down and key not in held}
                    orphan.difference_update(key for key, _, down in edges if down)
                    if orphan:
                        clipped_start = True
                        if row["kind"] == "key_up":
                            continue
                        flags = row["button_flags"]
                        for raw_down, raw_up, *_ in MOUSE_EDGES:
                            if ("mouse", raw_down) in orphan:
                                flags &= ~raw_up
                        packets, edges = decode_report({**row, "button_flags": flags})
                if not packets:
                    continue
                if first < 0:
                    first = stamp
                for control, release, down in edges:
                    if down:
                        held[control] = release
                        key_down |= control[0] == "key"
                        click |= control[0] == "mouse"
                    elif control in held:
                        del held[control]
                    else:
                        raise ValueError("录制开始时有按键或鼠标按钮未松开，请重新录制")
                motion |= row["kind"] == "mouse_packet" and bool(row["x"] or row["y"])
                reports.append(Report(stamp - first, packets, edges))
            if held and not material_trial:
                raise ValueError("录像结束时仍有键鼠按住，请全部松开再停止录制")
            if clipped_start and hints is not None:
                hints.append("已忽略未录到按下的松键")
            if held:
                # Only balance the in-memory plan. ReplayInput.release still
                # releases all outstanding presses on F10, lost focus or failure.
                end_ns = max(last, int(meta["elapsed_s"] * NS)) - first
                releases = tuple((key, packet, False) for key, packet in held.items())
                reports.append(Report(end_ns, tuple(held.values()), releases))
                if hints is not None:
                    hints.append("结束时按住的键鼠会自动松开")
            if material_trial and not (key_down or click):
                raise ValueError("路线录像中至少需要一次键盘或鼠标按钮操作")
            if not material_trial and not (key_down and click and motion):
                raise ValueError("未录到完整的键盘、点击和相对鼠标移动")
            start = next((f for f in reversed(frames) if 0 <= f["t_ns"] < first), None)
            if material_trial and (start is None or start.get("black_candidate")):
                # F8 may catch a first mouse report before the first screen capture.
                # Use the closest visible start without dropping or shifting any input.
                start = next((f for f in frames if f["t_ns"] >= first and not f.get("black_candidate")), None)
            if start is None or start.get("black_candidate"):
                raise ValueError("没有可用的起点画面，倒计时后先站稳一秒再出发")
            duration = reports[-1].ns + min(2 * NS, int(meta["elapsed_s"] * NS) - first - reports[-1].ns)
            oldest = max((row.get("queue_age_ms", 0) for row in rows), default=0)
            return cls(folder, start["index"], first, tuple(reports), duration, oldest)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise RouteStop(f"不能回放这段录像。{exc}") from exc


class RoundInterrupted(RouteStop):
    def __init__(self, message, *, died=False):
        super().__init__(message)
        self.died = died


class ReplayTimingExceeded(RoundInterrupted):
    def __init__(self, message, origin_ns):
        super().__init__(message)
        self.origin_ns = origin_ns


class ReplayFocusLost(GameFocusLost):
    def __init__(self, origin_ns):
        super().__init__()
        self.origin_ns = origin_ns


class ReturnMenuMissing(RoundInterrupted):
    pass


def wait_until(deadline, guard, clock, sleep):
    """Sleep in guarded slices, then spin for at most the last millisecond."""
    guard_cost = 0
    while True:
        left = deadline - clock()
        if left <= PRECISE_TAIL_NS:
            break
        guard()
        remaining = deadline - clock()
        guard_cost = left - remaining
        if remaining > PRECISE_TAIL_NS:
            sleep(min((remaining - PRECISE_TAIL_NS) / NS, .004))
    # The last in-wait sample is optional if it would overrun the deadline.
    # play_timeline always checks again immediately before sending input.
    if left >= max(250_000, guard_cost):
        guard()
    while clock() < deadline:
        pass


def play_timeline(reports, origin, guard, send, timing, clock=time.perf_counter_ns, sleep=time.sleep,
                  *, shift_budget_ns=0, on_shift=None, sync=None):
    shift = late_shift = 0
    for index, report in enumerate(reports):
        deadline = origin + report.ns + shift
        if sync is not None and index in sync.starts:
            end = sync.starts[index]
            sync.arm(end, origin + timing[-1][3], origin + reports[end].ns + shift)
        if sync is not None and index in sync.eligible:
            # Repeats have already been sent at their original times. Only the
            # real action at this boundary and subsequent reports can shift.
            decide = deadline - 12_000_000
            if decide > origin + timing[-1][3]:
                wait_until(decide, guard, clock, sleep)
            extra = sync.take(index, origin, clock())
            if extra:
                shift += extra
                deadline += extra
                if on_shift is not None:
                    on_shift(shift)
        wait_until(deadline, guard, clock, sleep)
        guard()
        before = clock()
        late = before - deadline
        if late > MAX_LATE_NS:
            if late_shift + late > shift_budget_ns:
                raise ReplayTimingExceeded(f"第 {index + 1} 条输入已晚 {late / 1e6:.2f} ms，"
                                           "已结束本轮回放", origin)
            late_shift += late
            shift += late
            if on_shift is not None:
                on_shift(shift)
        send(report)
        timing.append((index, report.ns, before - origin, clock() - origin))
    return shift


def movement_timing(reports, timing):
    """Summarize dispatched actions after cleanup. No timing here measures game consumption."""
    moves = {SCAN_CODES[k]: k.upper() for k in ("a", "d", "w", "s", "q")}
    held = {}
    samples = []
    max_error = {"move": 0, "turn": 0}
    count = 0

    def measure(kind, first, last, **extra):
        nonlocal count
        duration = last[1] - first[1]
        error = last[2] - first[2] - duration
        category = "turn" if kind == "mouse" else "move"
        max_error[category] = max(max_error[category], abs(error))
        count += 1
        if len(samples) < 40:
            samples.append({
                "action": kind, "at_ms": round(first[1] / 1e6, 3),
                "hold_ms": round(duration / 1e6, 3),
                "start_late_ms": round((first[2] - first[1]) / 1e6, 3),
                "dispatch_delta_ms": round(error / 1e6, 3),
                "return_delta_ms": round((last[3] - first[3] - duration) / 1e6, 3),
                **extra,
            })

    # Group only recorded relative moves. Use the original timeline for the
    # boundaries so a scheduling hiccup cannot split one movement into two.
    first_move = last_move = None
    dx = dy = packets = 0
    for row in timing:
        report = reports[row[0]]
        if last_move is not None and row[1] - last_move[1] > 80_000_000:
            measure("mouse", first_move, last_move, dx=dx, dy=dy, packets=packets)
            first_move = last_move = None
            dx = dy = packets = 0
        for control, _, down in report.edges:
            if control[0] != "key" or control[2] or control[1] not in moves:
                continue
            if down:
                held.setdefault(control, row)
            elif control in held:
                measure(moves[control[1]], held.pop(control), row)
        for packet in report.packets:
            if packet.kind != 0:
                continue
            mouse_input = packet.data.mouse
            if mouse_input.x or mouse_input.y:
                if first_move is None:
                    first_move = row
                last_move = row
                dx += mouse_input.x
                dy += mouse_input.y
                packets += 1
    if last_move is not None:
        measure("mouse", first_move, last_move, dx=dx, dy=dy, packets=packets)
    return {"count": count, "incomplete_keys": len(held),
            "max_move_delta_ms": round(max_error["move"] / 1e6, 3),
            "max_turn_delta_ms": round(max_error["turn"] / 1e6, 3),
            "samples": samples}


class ReplayInput:
    def __init__(self, game):
        self.game = game
        self.held = {}

    def send(self, report):
        # In case SendInput accepts only part of a batch, track every down edge before sending.
        self.held.update((key, release) for key, release, down in report.edges if down)
        count = len(report.input_batch)
        if self.game.send_input(count, report.input_batch, ctypes.sizeof(InputPacket)) != count:
            raise RecoverableRouteStop("Windows 未接收完整的模拟输入")
        for key, release, down in report.edges:
            if down:
                self.held[key] = release
            else:
                self.held.pop(key, None)

    def release(self):
        failed = []
        for key, packet in self.held.items():
            try:
                self.game.send(packet)
            except RouteStop:
                failed.append(key)
        self.held.clear()
        if failed:
            raise RouteStop(f"Windows 未确认释放 {len(failed)} 个键鼠按键")


@dataclass(frozen=True)
class ReplayCheck:
    start_ns: int
    predicate: Callable[..., bool]
    failure: str
    remember: bool = False
    failure_type: type[RoundInterrupted] = RoundInterrupted


class ReplayChecks:
    def __init__(self, checks):
        self.checks = checks
        self.observed = {}
        self.shift_ns = 0

    def observe(self, stamp, frame):
        stamp -= self.shift_ns
        for deadline, check in self.checks.items():
            if check.start_ns <= stamp < deadline:
                matched = check.predicate(frame)
                # Kill evidence can fade. A return menu must still be on screen.
                if matched or not check.remember:
                    self.observed[deadline] = matched

    def require(self, report):
        check = self.checks.get(report.ns)
        if check is not None and not self.observed.get(report.ns):
            raise check.failure_type(check.failure)


def recorded_return_checks(plan, recording, vision, *, material=False):
    pressed = []
    held = set()
    for report in plan.reports:
        for control, _, down in report.edges:
            if down:
                if control not in held:
                    pressed.append((report.ns, control))
                held.add(control)
            else:
                held.discard(control)
    keys = [(ns, kind) for ns, kind in pressed if kind[0] == "key"]
    use_item = ("key", SCAN_CODES["r"], False)
    direction_down = ("key", SCAN_CODES["down"], True)
    interact = ("key", SCAN_CODES["e"], False)
    if [key for _, key in keys[-3:]] != [use_item, direction_down, interact]:
        return ReplayChecks({})

    (use_ns, _), (down_ns, _), (confirm_ns, _) = keys[-3:]
    dialog = lambda frame: vision.sees(frame, "return_dialog")
    award = lambda frame: vision.sees(frame, "souls")

    def reference_matches(deadline, predicate):
        leads = (.04, .08, .12, .24, .36) if material else (.12, .24, .36)
        return any(predicate(recording.frame((plan.first_ns + deadline) / NS - lead))
                   for lead in leads)

    if not (reference_matches(down_ns, dialog) and reference_matches(confirm_ns, vision.last_bonfire)):
        raise RouteStop("参考录像末尾有回火按键，但未确认返程菜单和最后休息的营火")
    checks = {
        down_ns: ReplayCheck(max(use_ns, down_ns - 350_000_000), dialog,
                             "未确认返程菜单，已跳过录制中的方向键下",
                             failure_type=ReturnMenuMissing),
        confirm_ns: ReplayCheck(max(down_ns, confirm_ns - 350_000_000), vision.last_bonfire,
                                "未确认选中最后休息的营火，已停止回火确认"),
    }
    if material:
        can_return = lambda frame: vision.sees(frame, "return_item") and not dialog(frame)
        if not reference_matches(use_ns, can_return):
            raise RouteStop("参考录像未确认使用螺旋剑残骸回火")
        checks[use_ns] = ReplayCheck(max(0, use_ns - 350_000_000), can_return,
                                    "未确认当前选中螺旋剑残骸，已停止回火")
        return ReplayChecks(checks)
    attacks = [ns for ns, control in pressed if ns < use_ns and control == ("mouse", 1)]
    if not attacks:
        return ReplayChecks(checks)
    last_attack = attacks[-1]
    pickup_ns = next((ns for ns, control in keys if last_attack < ns < use_ns and control == interact), use_ns)
    start = (plan.first_ns + last_attack) / NS
    end = (plan.first_ns + pickup_ns) / NS
    if not any(award(frame) for frame in recording.frames_between(start, end)):
        return ReplayChecks(checks)
    checks[pickup_ns] = ReplayCheck(last_attack, award,
                                   "未看到第二名银骑士的击杀入魂，已停止拾取和回火", remember=True)

    first_attack = attacks[0]
    first_pickup_ns = next((ns for ns, control in keys
                            if first_attack < ns < last_attack and control == interact), None)
    if first_pickup_ns is not None:
        # The first award or corpse prompt may appear just after the recorded pickup press.
        deadline = next((report.ns for report in plan.reports
                         if first_pickup_ns + NS <= report.ns < last_attack), None)
        if deadline is not None:
            def first_kill(frame):
                return award(frame) or vision.sees(frame, "corpse")

            start = (plan.first_ns + first_attack) / NS
            end = (plan.first_ns + deadline) / NS
            if any(first_kill(frame) for frame in recording.frames_between(start, end)):
                checks[deadline] = ReplayCheck(first_attack, first_kill,
                                               "未确认第一名银骑士击杀，已结束本轮战斗回放", remember=True)
    return ReplayChecks(checks)


# Equipment slots checked against this player's reference, following MK's fixed HUD regions.
START_REGIONS = {
    # Exclude the shared gold frame and base, which can hide a different weapon.
    "左手装备": (109, 754, 183, 869),
    "右手装备": (357, 767, 441, 893),
    "法术": (236, 669, 321, 794),
    "快捷道具": (237, 844, 321, 976),
}
SCENE_REGIONS = ((380, 128, 900, 515), (1120, 160, 1610, 550), (668, 615, 1170, 955))


def region_image(image, box, size, cv):
    left, top, right, bottom = box
    return cv.resize(cv.cvtColor(image[top:bottom, left:right], cv.COLOR_BGR2GRAY),
                     size, interpolation=cv.INTER_AREA)


def image_score(template, current, cv):
    if template.min() == template.max():
        return 0.0
    return float(cv.matchTemplate(current, template, cv.TM_CCOEFF_NORMED)[0, 0])


def region_score(reference, live, box, size, cv):
    return image_score(region_image(reference, box, size, cv), region_image(live, box, size, cv), cv)


def start_scores(reference, live, cv):
    scene = [region_score(reference, live, box, (128, 96), cv) for box in SCENE_REGIONS]
    items = {name: region_score(reference, live, box, (48, 64), cv) for name, box in START_REGIONS.items()}
    return scene, items


# MK's six relative color points for the Proof of a Concord Kept icon.
CONCORD_COLORS = (
    (0, 0, 0xBFC3BD), (-19, 2, 0xDFDBD6), (-10, 15, 0x585049),
    (-25, 19, 0x93908B), (0, 26, 0xA8A5A1), (-31, 43, 0x5C504C),
)
CONCORD_PICKUP_NAME = APP_DIR / "assets" / "concord-pickup-name.png"
MAX_LOOT_ROWS = 5


def concord_icon_errors(frame, np, rows):
    # A new pickup can be stacked above an earlier one.
    first_y = 745 - (rows - 1) * 120
    area = frame[first_y:950, 610:750].astype(np.int16)
    error = np.zeros((903 - first_y, 734 - 648), dtype=np.int16)
    for dx, dy, rgb in CONCORD_COLORS:
        bgr = np.array([rgb & 255, rgb >> 8 & 255, rgb >> 16], dtype=np.int16)
        x, y = 648 + dx - 610, dy
        pixels = area[y:y + error.shape[0], x:x + error.shape[1]]
        np.maximum(error, np.abs(pixels - bgr).max(axis=2), out=error)
    # Return scores from the bottom row upward, matching the pickup stack.
    scores = [int(error[-158:].min())]
    for row in range(1, rows):
        end = (rows - row) * 120
        scores.append(int(error[end - 120:end].min()))
    return scores


class DemoTrace:
    """Compare demos offline using tiny scene fingerprints and possible Q markers.

    Keep bounded, subsampled regions in RAM until key release. Only numbers
    reach the log. Missing dots never drive input or determine success.
    """
    def __init__(self, reports, cv):
        self.cv = cv
        self.prepare_ms = self.first_frame_ms = None
        self.views, self.centers = [], []
        self.last_capture = None
        self.next_scene = 0
        presses = []
        for report in reports:
            if any(down and key == ("key", SCAN_CODES["q"], False) for key, _, down in report.edges):
                if not presses or report.ns - presses[-1] >= 900_000_000:
                    presses.append(report.ns)
                if len(presses) == 4:
                    break
        self.windows = [(t + offset * 1_000_000, t) for t in presses for offset in (150, 350, 600, 850)]

    def observe(self, stamp, frame, captured=None):
        if captured is not None and self.last_capture is not None and captured <= self.last_capture:
            return
        self.last_capture = captured
        if self.first_frame_ms is None:
            self.first_frame_ms = round(stamp / 1e6, 1)
        if self.next_scene <= stamp < 30 * NS:
            self.next_scene = (stamp // NS + 1) * NS
            self.views.append((round(stamp / 1e6), frame[150:730:5, 320:1600:5, 1].copy()))
        while self.windows and self.windows[0][0] <= stamp:
            due, press = self.windows.pop(0)
            if stamp - due > 150_000_000:
                continue
            # Copy contiguous rows. Defer all OpenCV work until after the timed replay.
            self.centers.append((round(press / 1e6), round(stamp / 1e6), frame[181:671:2, 741:1181].copy()))

    def summary(self):
        cv = self.cv
        scenes, samples = [], []
        for stamp, view in self.views:
            # Compare local brightness, excluding the HUD, rather than absolute HDR exposure.
            grid = cv.resize(view, (9, 8), interpolation=cv.INTER_AREA)
            bits = (grid[:, 1:] > grid[:, :-1]).ravel()
            fingerprint = sum(1 << i for i, bit in enumerate(bits) if bit)
            scenes.append((stamp, f"{fingerprint:016x}"))
        for press, stamp, region in self.centers:
            # A small cluster of blue-white pixels near the middle of the scene.
            center = cv.resize(region, (220, 245), interpolation=cv.INTER_NEAREST)
            bright = cv.inRange(center, (206, 156, 151), (255, 255, 255))
            mask = cv.bitwise_and(bright, cv.compare(cv.blur(bright, (7, 7)), 25, cv.CMP_GE))
            blue, _, red = cv.split(center)
            gap = cv.subtract(cv.blur(blue, (7, 7)), cv.blur(red, (7, 7)))
            _, score, _, (x, y) = cv.minMaxLoc(gap, mask=mask)
            dot = (741 + 2 * x, 181 + 2 * y) if score >= 12 else None
            samples.append((press, stamp, dot))
        return {"prepare_ms": self.prepare_ms, "first_frame_ms": self.first_frame_ms,
                "scenes": scenes, "q_samples": samples}


class ReplayVideo(threading.Thread):
    def __init__(self, game, folder, cv, checks, death_check=None):
        super().__init__(name="replay-video", daemon=True)
        self.game, self.folder, self.cv = game, folder, cv
        self.checks = checks
        self.death_check = death_check
        self.died = False
        self.death_frame = None
        self.ready, self.begin, self.done = threading.Event(), threading.Event(), threading.Event()
        self.error = None
        self.origin = None
        self.count = 0
        self.demo_trace = None

    def run(self):
        info = self.game.info
        writer = None
        death_frames = 0
        try:
            from contextlib import nullcontext
            rows_context = nullcontext()
            if self.folder is not None:
                writer = self.cv.VideoWriter(str(self.folder / "replay.avi"),
                                             self.cv.VideoWriter_fourcc(*"MJPG"), FPS, (info.width, info.height))
                if not writer.isOpened():
                    raise RecoverableRouteStop("无法创建本轮临时回放")
                rows_context = (self.folder / "frames.jsonl").open("w", encoding="utf-8")
            with self.game.replay_screen() as screen, rows_context as rows:
                self.ready.set()
                self.begin.wait()
                next_frame = self.origin
                while not self.done.wait(max(0, next_frame - time.perf_counter_ns()) / NS):
                    image = self.game.frame(screen)
                    stamp = time.perf_counter_ns() - self.origin
                    frame = self.game.np.ascontiguousarray(image)
                    self.checks.observe(stamp, frame)
                    if self.death_check:
                        death_frames = death_frames + 1 if self.death_check(frame) else 0
                        if death_frames == 2:
                            self.death_frame = frame.copy()
                            self.died = True
                    if writer is not None:
                        writer.write(frame)
                        rows.write(json.dumps({"index": self.count, "t_ns": stamp}) + "\n")
                    if self.demo_trace is not None:
                        try:
                            self.demo_trace.observe(stamp - self.checks.shift_ns, frame,
                                                    getattr(screen, "last_grab_ns", None))
                        except (AttributeError, IndexError, MemoryError, TypeError, ValueError):
                            # An optional metric must never interrupt playback or mask a stop.
                            self.demo_trace = None
                    self.count += 1
                    next_frame += NS // FPS
                    if next_frame <= time.perf_counter_ns():
                        next_frame = self.origin + (1 + (time.perf_counter_ns() - self.origin) * FPS // NS) * NS // FPS
        except Exception as exc:
            self.error = exc
        finally:
            self.ready.set()
            if writer is not None:
                writer.release()

    def close(self):
        self.done.set()
        self.begin.set()
        self.join()


def review_loot(folder, vision, log, *, on_proof=None, log_pickups=False, stacked_pickups=False,
                identify_concord=True, guard=None):
    cv = vision.cv
    try:
        template_bytes = CONCORD_PICKUP_NAME.read_bytes() if identify_concord else b""
    except FileNotFoundError:
        template_bytes = b""
    name_template = (cv.imdecode(vision.np.frombuffer(template_bytes, dtype="uint8"), cv.IMREAD_GRAYSCALE)
                     if template_bytes else None)
    video = cv.VideoCapture(str(folder / "replay.avi"))
    previous = count = popup = empty_frames = 0
    name_streaks = [0] * MAX_LOOT_ROWS
    candidate_streaks = [0] * MAX_LOOT_ROWS
    proofs = {}
    log_pickups = log_pickups or on_proof is None
    try:
        for row in read_jsonl(folder / "frames.jsonl"):
            if guard is not None:
                guard()
            ok, frame = video.read()
            if not ok:
                raise RouteStop("本轮临时回放读取不完整")
            visible = pickup_rows(frame, cv)
            if visible and vision.sees(frame, "return_dialog"):
                visible = 0
            stamp = row["t_ns"] / NS
            scores = concord_icon_errors(frame, vision.np, visible) if visible else []
            if visible > previous:
                count += 1
                if log_pickups:
                    log(f"回放 +{stamp:.2f}s · 拾取栏出现 {visible} 行，请用录像核对", frame)
            if not identify_concord:
                previous = visible
                continue
            empty_frames = empty_frames + 1 if not visible else 0
            if empty_frames == 2 and not stacked_pickups:
                popup += 1
            for slot in range(MAX_LOOT_ROWS):
                name_matches = slot < visible and concord_name_matches(frame, cv, name_template, slot)
                candidate = name_matches or (slot < len(scores) and scores[slot] <= 28)
                name_streaks[slot] = name_streaks[slot] + 1 if name_matches else 0
                candidate_streaks[slot] = candidate_streaks[slot] + 1 if candidate else 0
            confirmed = sum(streak >= 2 for streak in name_streaks)
            candidates = sum(streak >= 2 for streak in candidate_streaks)
            # The double-knight route stacks both pickups. The same rows may
            # reappear during the return animation, so use the round-wide peak.
            for index in range(candidates):
                key = (popup, index)
                matched_name = index < confirmed
                if key not in proofs or (matched_name and not proofs[key][2]):
                    proofs[key] = (stamp, frame, matched_name)
            previous = visible
    finally:
        video.release()
        for index, (stamp, frame, confirmed) in enumerate(proofs.values(), start=1):
            if on_proof is None:
                log(f"回放 +{stamp:.2f}s · 疑似约定之证，请核对道具名称", frame)
                break
            on_proof(stamp, index, frame, confirmed)
    if log_pickups:
        log(f"识别到 {count} 处拾取画面变化。请对照回放录像确认两次背刺和实际拾取。")
    return bool(proofs)


def concord_name_matches(frame, cv, template, slot):
    if template is None:
        return False
    offset = slot * 120
    region = cv.cvtColor(frame[816 - offset:873 - offset, 747:890], cv.COLOR_BGR2GRAY)
    scores = cv.matchTemplate(region, template, cv.TM_CCOEFF_NORMED)
    return cv.minMaxLoc(scores)[1] >= .84


def pickup_rows(frame, cv):
    return loot_rows(cv.cvtColor(frame[308:878, 600:1320], cv.COLOR_BGR2GRAY))


def pickup_popup(frame, vision):
    return (vision.sees(frame, "confirm") and not vision.sees(frame, "return_dialog")
            and pickup_rows(frame, vision.cv) > 0)


def loot_rows(gray):
    def row_visible(top, bottom, text_top, text_bottom):
        # Estimate black from the unlabelled middle of this panel. Bound
        # compensation and keep all three panel checks plus the text evidence.
        background = int(gray[top:bottom:4, 390:615:4].mean())
        if background > 52:
            return False
        dark = min(72, 36 + max(0, background - 5))
        for left, right in ((0, 45), (380, 630), (640, 720)):
            if (gray[top:bottom, left:right] < dark).mean() < .86:
                return False
        text = gray[text_top:text_bottom, 150:440]
        return (text > max(110 + background, min(150, int(text.max()) * .59))).sum() >= 40

    if not row_visible(500, 569, 518, 547):
        return 0
    for slot in range(1, MAX_LOOT_ROWS):
        offset = (slot - 1) * 120
        if not row_visible(412 - offset, 457 - offset, 395 - offset, 423 - offset):
            return slot
    return MAX_LOOT_ROWS


def load_replay_reference(game, plan, cv):
    vision = load_calibrated_vision(cv, game.np)
    recording = Recording(plan.folder, cv)
    try:
        recording.video.set(cv.CAP_PROP_POS_FRAMES, plan.start_frame)
        ok, anchor = recording.video.read()
        if not ok or anchor.shape[:2] != (GEOMETRY[1], GEOMETRY[0]):
            raise RouteStop("无法回读参考录像的起点")
        checks = recorded_return_checks(plan, recording, vision)
    finally:
        recording.video.release()
    return anchor, vision, checks.checks


def play_replay(game, plan, folder, vision, checks, log, *, death_check=None, checks_label="拾取与回火",
                shift_budget_ns=0, sync_time=False, demo=False):
    if checks:
        log(f"已启用 {len(checks)} 项{checks_label}画面检查")
    checks = ReplayChecks(checks)
    evidence = ReplayVideo(game, folder, vision.cv, checks, death_check)
    if demo:
        evidence.demo_trace = DemoTrace(plan.reports, vision.cv)
    sender = ReplayInput(game)
    last_check = 0

    def evidence_failure(message):
        if evidence.error is None or isinstance(evidence.error, (RecoverableRouteStop, OSError, ScreenShotError)):
            return RecoverableRouteStop(message)
        return RouteStop(message)

    def guard():
        nonlocal last_check
        if game.stopped.is_set():
            game.guard()
        if isinstance(evidence.error, GameFocusLost):
            raise GameFocusLost() from evidence.error
        if evidence.error:
            raise evidence_failure(f"实时画面采集中断。{evidence.error}")
        if game.windows.foreground_handle() != game.info.hwnd:
            raise GameFocusLost()
        now = time.perf_counter_ns()
        if now - last_check >= 10_000_000:
            game.guard()
            last_check = now
        if evidence.died:
            raise RoundInterrupted("已识别死亡画面，结束本轮回放", died=True)

    def send(report):
        checks.require(report)
        # Foreground/clock checks can yield to the capture or stop thread.
        # Recheck before registering any new held keys for this report.
        if game.stopped.is_set():
            raise RouteCancelled("已请求停止")
        sender.send(report)

    def shift_checks(shift):
        checks.shift_ns = shift

    timing = []
    sync = None
    screen = getattr(game, "screen", None)
    timing_failure = None
    focus_failure = None
    origin = time.perf_counter_ns()
    log(f"开始回放 {len(plan.reports)} 条键鼠报告 · 参考 {plan.folder.name} · "
        f"录制时 Windows 输入排队估计最大 {plan.max_queue_age_ms} ms")
    evidence.start()
    try:
        if not evidence.ready.wait(4):
            raise RecoverableRouteStop("实时画面采集准备超时")
        game.guard()
        if sync_time and isinstance(screen, WindowFrameSource) and screen.replay_sync is None:
            intervals = straight_intervals(plan.reports, SCAN_CODES)
            if intervals:
                try:
                    sync = ReplaySync(intervals)
                    sync.start(screen)
                except (RuntimeError, OSError):
                    sync = None
                    log("时间同步暂不可用，按原时间回放")
        if demo and evidence.demo_trace is not None:
            evidence.demo_trace.prepare_ms = round((time.perf_counter_ns() - origin) / 1e6, 1)
        origin = time.perf_counter_ns() + 60_000_000
        evidence.origin = origin
        evidence.begin.set()
        shift = play_timeline(plan.reports, origin, guard, send, timing,
                              shift_budget_ns=shift_budget_ns, on_shift=shift_checks, sync=sync)
        late_shift = shift - (sync.total if sync else 0)
        if late_shift:
            log(f"本轮输入累计顺延 {late_shift / 1e6:.2f} ms")
        wait_until(origin + shift + max(plan.duration_ns, plan.reports[-1].ns + 300_000_000),
                   guard, time.perf_counter_ns, time.sleep)
        guard()
    except ReplayTimingExceeded as exc:
        timing_failure = exc
    except GameFocusLost as exc:
        focus_failure = exc
    except RoundInterrupted as exc:
        if exc.died:
            exc.death_frame = getattr(evidence, "death_frame", None)
        exc.origin_ns = origin
        raise
    finally:
        try:
            sender.release()
        finally:
            if sync is not None:
                sync.close(screen)
            evidence.close()
            measured = effective_timing(timing, sync.events if sync else ())
            if folder is not None:
                with (folder / "timing.jsonl").open("w", encoding="utf-8") as rows:
                    for index, scheduled, sent, returned in timing:
                        row = {"report": index, "due_ns": scheduled,
                               "sent_ns": sent, "send_return_ns": returned}
                        if sync is not None:
                            row["sync_ns"] = sent - measured[index][2]
                        rows.write(json.dumps(row) + "\n")
            if timing:
                latency = sorted((sent - scheduled) / 1e6 for _, scheduled, sent, _ in measured)
                gap_error = max((abs((sent - due) - (prior_sent - prior_due)) / 1e6
                                 for (_, prior_due, prior_sent, _), (_, due, sent, _) in zip(measured, measured[1:])),
                                default=0.0)
                message = (f"已发送 {len(timing)}/{len(plan.reports)} 条 · "
                           f"P95 延迟 {latency[int((len(latency) - 1) * .95)]:.2f} ms · "
                           f"最大 {latency[-1]:.2f} ms · 最大相邻间隔误差 {gap_error:.2f} ms")
                try:
                    movement = movement_timing(plan.reports, measured)
                    if demo and evidence.demo_trace is not None:
                        try:
                            movement["demo_view"] = evidence.demo_trace.summary()
                        except (vision.cv.error, AttributeError, IndexError, MemoryError, TypeError, ValueError):
                            pass  # Keep the input report even if the optional visual metrics fail.
                    if sync is not None:
                        movement["time_sync"] = sync.summary()
                        if sync.total:
                            message += f" · 时间同步 {len(sync.events)} 次 共顺延 {sync.total / 1e6:.1f} ms"
                except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
                    # Optional diagnostics must not hide an interruption or a stop.
                    log(message)
                else:
                    log(message, movement=movement)
    if focus_failure is not None or isinstance(evidence.error, GameFocusLost):
        raise ReplayFocusLost(origin) from (focus_failure or evidence.error)
    if evidence.error or not evidence.count:
        if game.stopped.is_set():
            game.guard()
        raise evidence_failure(f"未能持续获取游戏画面。{evidence.error or '未采集到帧'}")
    if timing_failure is not None:
        guard()
        raise timing_failure
    return evidence.count
