"""Navigate by live menu identity and fixed bonfire calibration."""

from dataclasses import dataclass
from bisect import bisect_left
import time

from concord_route import EXTENDED_KEYS, GEOMETRY, Recording, RecoverableRouteStop, RouteStop, SCAN_CODES
from replay_route import NS, SCENE_REGIONS, decode_report, region_score, replay_metadata
from game_frames import WindowFrameSource


FARM_ROUNDS_PER_VISIT = 6
# Allow one extra second for a late menu animation. Use a single observation
# window so two fresh frames can straddle the old 2.5 s deadline.
MENU_TRANSITION_TIMEOUT = 3.5
TRAVEL_LEGS = {
    "to_firelink": "亚诺尔隆德 → 传火祭祀场",
    "to_anor_londo": "传火祭祀场 → 亚诺尔隆德",
}
MOVEMENT_KEYS = {"w", "a", "s", "d"}
MENU_KEYS = {"e", "up", "down", "arrow_left", "arrow_right"}
KEY_NAMES = {("key", SCAN_CODES[name], name in EXTENDED_KEYS): name for name in MOVEMENT_KEYS | MENU_KEYS}
BONFIRE_HIGHLIGHTS = ((205, 252, 650, 301), (116, 218, 500, 260))
# The current bonfire can be highlighted on the first row, above the second row.
DESTINATION_HIGHLIGHT = (460, 352, 810, 943)
DESTINATION_PREVIEW = (947, 426, 1430, 644)
TRAVEL_TITLE = (360, 50, 485, 120)
TRAVEL_REGION = (428, 145, 730, 187)
# Use the walls on both sides of the spawn. The Mimic head, shoulder weapons,
# location title and interaction prompt can all cover the center.
FIRELINK_ARRIVAL_REGIONS = ((380, 128, 770, 430), (1120, 160, 1610, 430))


@dataclass(frozen=True)
class MenuCue:
    highlight: tuple
    position: int
    box: tuple
    frame: object


@dataclass(frozen=True)
class TravelStep:
    key: str
    hold: float
    scene: object
    menu: object = None
    approach: bool = False
    movement: tuple = ()


@dataclass(frozen=True)
class TravelLeg:
    name: str
    start: object
    finish: object
    steps: tuple
    menu_references: tuple = ()


def travel_actions(events):
    actions = []
    pressed = {}
    menu = False
    for row in events:
        packets, edges = decode_report(row)
        if not packets:
            continue
        if len(edges) != 1 or edges[0][0] not in KEY_NAMES:
            raise ValueError("传送录像只接受 WASD、E 和方向键，请勿移动鼠标")
        control, _, down = edges[0]
        key, stamp = KEY_NAMES[control], row["t_ns"] / NS
        if down:
            if key in pressed:
                raise ValueError("请先松开当前按键再按一次，避免长按触发重复输入")
            if menu and pressed:
                raise ValueError("篝火菜单内的按键需要依次松开后再按下一键")
            if actions and stamp <= actions[-1][1]:
                raise ValueError("录像按键时间顺序异常")
            if key in MOVEMENT_KEYS and menu:
                raise ValueError("打开篝火菜单后只用 E 和方向键")
            if key in EXTENDED_KEYS and not menu:
                raise ValueError("请先按 E 打开篝火菜单")
            pressed[key] = len(actions)
            actions.append((key, stamp, menu, None))
            menu |= key == "e"
        else:
            if key not in pressed:
                raise ValueError("录制开始和结束时请松开所有按键")
            index = pressed.pop(key)
            _, started, in_menu, _ = actions[index]
            duration = stamp - started
            if not .025 <= duration <= (2.5 if key in MOVEMENT_KEYS else .45):
                raise ValueError("菜单键请短按，走到篝火的单次按键不得超过 2.5 秒")
            actions[index] = key, started, in_menu, duration
    if (pressed or len(actions) < 3 or actions[0][1] < .60
            or actions[-1][0] != "e" or sum(key == "e" for key, *_ in actions) < 3):
        raise ValueError("请从站稳后录起，完整录下打开篝火、选择传送与确认目的地")
    return actions


def travel_segments(actions):
    """Group overlapping approach keys; release them before opening the menu."""
    index = 0
    while index < len(actions):
        key, stamp, in_menu, hold = actions[index]
        index += 1
        end = stamp + hold
        movement = [(key, stamp, end)]
        if key in MOVEMENT_KEYS:
            while actions[index][0] in MOVEMENT_KEYS and actions[index][1] < end:
                other, started, _, duration = actions[index]
                movement.append((other, started, started + duration))
                end = max(end, started + duration)
                index += 1
        edges = ()
        if len(movement) > 1:
            stop = actions[index][1]
            edges = tuple(sorted(
                edge for other, started, released in movement
                for edge in ((started - stamp, True, other), (min(released, stop) - stamp, False, other))
            ))
        approach = key in MOVEMENT_KEYS and not edges and actions[index][0] == "e"
        yield key, stamp, in_menu, hold, approach, edges


def highlight_y(frame, box, np):
    left, top, right, bottom = box
    blue, green, red = np.moveaxis(frame[top:bottom, left:right], 2, 0).astype(np.int16)
    counts = ((red > 95) & (red - green > 48) & (green - blue > 13) & (red - blue > 85)).sum(axis=1)
    peak = counts.max()
    if peak < 36:
        # Dim highlights retain the same hue. Require a long orange band
        # rather than accepting arbitrary warm pixels below the normal cutoff.
        orange = ((red >= 68) & (red - blue > 60) & (red - green > 34)
                  & (green - blue > 9) & ((red - blue) * 2 > red))
        counts = orange.sum(axis=1)
        peak = counts.max()
        if peak < 60 or (counts >= 36).sum() < 2:
            return None
    return top + int(np.median(np.flatnonzero(counts >= peak * .8)))


def menu_reference(scene, *, bonfire, vision):
    if not bonfire:
        position = highlight_y(scene, DESTINATION_HIGHLIGHT, vision.np)
        if position is not None:
            return MenuCue(DESTINATION_HIGHLIGHT, position, DESTINATION_PREVIEW, scene)
    else:
        for box in BONFIRE_HIGHLIGHTS:
            position = highlight_y(scene, box, vision.np)
            if position is not None:
                left, _, right, _ = box
                return MenuCue(box, position, (left, position - 12, right, position + 14), scene)
    raise ValueError("按键前未识别到传送选项高亮")


def destination_name(frame, position, vision, margin=0):
    # The selected text is above the orange line. Remove the low-frequency
    # background glow, preserving the character strokes rather than row number.
    area = frame[position - 27 - margin:position + 2 + margin, 465:740]
    gray = vision.cv.cvtColor(area, vision.cv.COLOR_BGR2GRAY).astype(vision.np.float32)
    if gray.shape[0] != 29 + 2 * margin:
        return None
    strokes = vision.np.maximum(gray - vision.cv.GaussianBlur(gray, (0, 0), 2), 0)
    # The orange highlight itself is not text (even when its edges are sharp).
    # Compare saturation, so an exposure change does not turn an orange
    # edge into a white character stroke or vice versa.
    high = area.max(axis=2).astype(vision.np.int16)
    strokes *= (high - area.min(axis=2)) * 10 <= high * 4
    return strokes if strokes.std() >= 6 and (strokes > 15).sum() >= 100 else None


def destination_name_score(reference, position, frame, live_position, vision):
    name = destination_name(reference, position, vision)
    live = destination_name(frame, live_position, vision, margin=3)
    if name is None or live is None:
        return None
    return float(vision.cv.matchTemplate(live, name, vision.cv.TM_CCOEFF_NORMED).max())


def menu_matches(reference, frame, vision):
    position = highlight_y(frame, reference.highlight, vision.np)
    if position is None or region_score(reference.frame, frame, reference.box, (140, 64), vision.cv) < .88:
        return False
    if reference.highlight == DESTINATION_HIGHLIGHT:
        # Do not trade a positional false negative for a wrong destination.
        # Require the selected name and preview; unreadable legacy cues retain
        # their old fixed-row constraint, never gain positional tolerance.
        name = destination_name(reference.frame, reference.position, vision)
        if name is not None:
            score = destination_name_score(reference.frame, reference.position, frame, position, vision)
            return score is not None and score >= .90
    return abs(position - reference.position) <= 7


def destination_row_changed(before, after, vision):
    first = highlight_y(before, DESTINATION_HIGHLIGHT, vision.np)
    second = highlight_y(after, DESTINATION_HIGHLIGHT, vision.np)
    if first is None or second is None:
        return False
    if abs(first - second) > 7:
        return True
    score = destination_name_score(before, first, after, second, vision)
    # A list can scroll with the highlight pinned at the same y coordinate.
    return ((score is not None and score < .90)
            or region_score(before, after, DESTINATION_PREVIEW, (140, 64), vision.cv) < .88)


def bonfire_option_matches(reference, frame, vision):
    # The generic calibrated bonfire title is recorded at one specific
    # location. Firelink and other bonfires have different titles/layouts.
    # Verify the matching recorded icon and the selected Travel option instead.
    icon = {
        BONFIRE_HIGHLIGHTS[0]: (173, 126, 233, 187),
        BONFIRE_HIGHLIGHTS[1]: (72, 58, 133, 119),
    }.get(reference.highlight)
    return (icon is not None and menu_matches(reference, frame, vision)
            and region_score(reference.frame, frame, icon, (48, 48), vision.cv) >= .88)


def destination_menu_open(target, frame, vision):
    return (region_score(target.frame, frame, TRAVEL_TITLE, (96, 48), vision.cv) >= .88
            and highlight_y(frame, target.highlight, vision.np) is not None)


def select_destination(target, recovery, log):
    game, vision = recovery.game, recovery.vision

    def menu_open(frame):
        return destination_menu_open(target, frame, vision)

    def same_region(first, second):
        return region_score(first, second, TRAVEL_REGION, (144, 32), vision.cv) >= .88

    def seek(frame, keys, matches, changed, *, switch_tab=False):
        for key in keys:
            unchanged = 0
            for _ in range(16):
                if matches(frame):
                    return frame
                live = game.frame()
                if not menu_open(live) or changed(frame, live):
                    log("传送菜单在导航前发生变化，已保留画面", live)
                    raise RecoverableRouteStop("传送菜单在导航前发生变化。")
                if switch_tab:
                    game.key("shift", True)
                    try:
                        game.tap(key)
                    finally:
                        game.key("shift", False)
                else:
                    game.tap(key)
                previous = frame
                frame = recovery.observe(lambda image: menu_open(image) and changed(previous, image), 1.3, stable=2)
                if frame is None:
                    frame = recovery.observe(menu_open, 1, stable=2)
                    if frame is None:
                        raise RecoverableRouteStop("传送菜单已消失。")
                    if not changed(previous, frame):
                        unchanged += 1
                        if unchanged >= 2:
                            break
                        log("传送菜单选项未变化，确认原选项后重试一次方向键", frame)
                        continue
                unchanged = 0
            if matches(frame):
                return frame
        log("传送菜单导航达到安全搜索范围，已保留最后画面", frame)
        return None

    frame = recovery.observe(menu_open, 8)
    if frame is None:
        log("未识别到篝火传送菜单，已保留最后画面", game.frame())
        raise RecoverableRouteStop("未识别到篝火传送菜单，未确认传送。")
    in_region = lambda image: same_region(target.frame, image)
    matches = lambda image: in_region(image) and menu_matches(target, image, vision)
    if not in_region(frame):
        log("正在定位目标传送区域")
        frame = seek(frame, ("arrow_right", "arrow_left"), in_region,
                     lambda before, after: not same_region(before, after), switch_tab=True)
    if frame is None:
        raise RecoverableRouteStop("未找到目标传送区域，未确认传送。")
    if not matches(frame):
        log("正在定位目标篝火")
        def different_row(before, after):
            if not in_region(after):
                log("传送区域意外改变，已保留画面", after)
                raise RecoverableRouteStop("传送区域意外改变，未确认传送。")
            return destination_row_changed(before, after, vision)

        frame = seek(frame, ("up", "down"), matches, different_row)
    if frame is None:
        raise RecoverableRouteStop("未找到目标篝火，未确认传送。")
    live = game.frame()
    if not menu_open(live) or not matches(live):
        log("传送确认前目标不一致，已保存画面", live)
        raise RecoverableRouteStop("未确认选中目标篝火，未确认传送。")
    return menu_open, matches


def confirm_destination(label, target, recovery, log):
    game = recovery.game
    menu_open, matches = select_destination(target, recovery, log)
    game.wait(.25)
    loading_seen = False
    for attempt in range(2):
        live = game.frame()
        if isinstance(getattr(game, "screen", None), WindowFrameSource):
            fresh = recovery.observe(lambda frame: menu_open(frame) and matches(frame), .8, stable=2)
            if fresh is None:
                log(f"{label} · 未收到连续新画面的目标确认，已保留画面", live)
                raise RecoverableRouteStop(f"{label} · 未确认最新传送选项，停止确认。")
            live = game.frame()
        if not menu_open(live) or not matches(live):
            log(f"{label} · 传送选项已变化，已保留画面", live)
            raise RecoverableRouteStop(f"{label} · 传送选项已变化，停止确认。")
        changed = False

        def left_menu(frame):
            nonlocal changed, loading_seen
            opened = menu_open(frame)
            if not opened:
                loading_seen = loading_seen or recovery.vision.return_loading(frame)
            changed = changed or not opened or not matches(frame)
            return not opened

        action = "发送传送确认" if attempt == 0 else "目标仍高亮，重发一次传送确认"
        log(f"{label} · {action}")
        game.tap("e")
        if recovery.observe(left_menu, MENU_TRANSITION_TIMEOUT, stable=2) is not None:
            log(f"{label} · 传送菜单已退出，等待落点")
            return loading_seen
        if changed:
            log(f"{label} · 确认后菜单发生变化，已保留画面", game.frame())
            raise RecoverableRouteStop(f"{label} · 确认后菜单发生变化，未确认传送已开始。")
    log(f"{label} · 两次确认均未开始传送，已保留画面", game.frame())
    raise RecoverableRouteStop(f"{label} · 确认后仍停留在原传送菜单。")


def wait_for_travel_load(recovery, ready, *, loading_seen=False):
    def arrived(frame):
        nonlocal loading_seen
        if recovery.vision.return_loading(frame):
            loading_seen = True
            return False
        return loading_seen and ready(frame)

    return recovery.observe(arrived, 45.0)


def same_scene(anchor, frame, vision, *, arrival=False):
    boxes = SCENE_REGIONS[:2] if arrival else SCENE_REGIONS
    return matches_scene_regions(anchor, frame, vision, boxes)


def same_firelink_arrival(anchor, frame, vision):
    return matches_scene_regions(anchor, frame, vision, FIRELINK_ARRIVAL_REGIONS)


def matches_scene_regions(anchor, frame, vision, boxes):
    return (vision.field_hud(frame) and not vision.bonfire_menu(frame)
            and all(region_score(anchor, frame, box, (128, 96), vision.cv) >= .85 for box in boxes))


@dataclass(frozen=True)
class FixedLeg:
    material: str
    direction: str


def fixed_routes(material):
    return {side: FixedLeg(material, side) for side in ("inbound", "outbound")}


def load_fixed_leg(name, ref, cv):
    import hashlib
    import io
    import json
    from pathlib import Path
    from zipfile import BadZipFile, ZipFile
    import numpy as np

    root = Path(__file__).resolve().parent / "navigation"
    try:
        key, side = ref.material, ref.direction
        index = json.loads((root / "index.json").read_text("utf8"))
        digest = index[key][side + "_sha256"]
        blob = (root / f"{key}-{side}.zip").read_bytes()
        if hashlib.sha256(blob).hexdigest() != digest:
            raise ValueError("校验失败")
        with ZipFile(io.BytesIO(blob)) as package:
            def image(label):
                frame = cv.imdecode(np.frombuffer(package.read(label + ".png"), np.uint8), 1)
                if frame is None or frame.shape != (1080, 1920, 3):
                    raise ValueError(label)
                return frame

            data = json.loads(package.read("reference.json"))
            if (key, side) != (data["key"], data["direction"]):
                raise ValueError("目标不一致")
            start, finish = image("start"), image("finish")
            # The former return direction is a location reference only.
            h, pos, box = data["rest"]
            rest = MenuCue(tuple(h), pos, tuple(box), image("rest"))
            target = MenuCue(DESTINATION_HIGHLIGHT, data["destination"], DESTINATION_PREVIEW, image("target"))
            if side == "outbound":
                return TravelLeg(name, start, finish, (), (rest, target))
            walk, interact = data["move"]
            if walk[0] != "w" or interact[0] != "e" or not 0 < walk[1] <= .65 or not 0 < interact[1] < .3:
                raise ValueError("起步参数异常")
            return TravelLeg(name, start, finish, (
                TravelStep("w", walk[1], None, approach=True), TravelStep("e", interact[1], None),
                TravelStep("e", 0, None, rest), TravelStep("e", 0, None, target)))
    except (OSError, BadZipFile, KeyError, ValueError, TypeError, IndexError, cv.error) as exc:
        raise RouteStop(f"{name} · 内置营火参考缺失或损坏，请恢复 navigation 目录。") from exc


def load_leg(name, folder, vision, *, finish_matches=None):
    if isinstance(folder, FixedLeg):
        return load_fixed_leg(name, folder, vision.cv)
    try:
        meta = replay_metadata(folder, travel=True)
        if tuple(meta["client_window"][key] for key in ("width", "height", "dpi")) != GEOMETRY:
            raise ValueError("传送录像需要 1920×1080、DPI 96")
        recording = Recording(folder, vision.cv)
        try:
            actions = travel_actions(recording.events)
            first, last = actions[0][1], actions[-1][1]
            if recording.times[-1] - last < 2.5:
                raise ValueError("请在传送落地且画面稳定后再等 3 秒结束录像")
            start = recording.frame(first - .18)
            finish = recording.frame(recording.times[-1] - .18)
            for lead in (.70, .45, .20):
                frame = recording.frame(recording.times[-1] - lead)
                if finish_matches is None:
                    stable = same_scene(finish, frame, vision, arrival=True)
                else:
                    stable = (vision.field_hud(frame) and not vision.bonfire_menu(frame)
                              and finish_matches(finish, frame))
                if not stable:
                    raise ValueError("末尾没有稳定的落地画面")
            if not any(vision.return_loading(frame) for frame in recording.frames_between(
                    last, min(last + 10, recording.times[-1]))):
                raise ValueError("未在最后一次确认后识别到传送加载")
            steps = []
            prior = None
            for index, (key, stamp, in_menu, hold, approach, movement) in enumerate(travel_segments(actions)):
                last_frame = bisect_left(recording.times, stamp) - 1
                if last_frame < 0:
                    raise ValueError("按键前缺少参考画面")
                scene = recording.frame(recording.times[last_frame])
                if in_menu:
                    try:
                        cue = menu_reference(scene, bonfire=prior is None, vision=vision)
                    except ValueError as exc:
                        raise ValueError(f"第 {index + 1} 步（{stamp:.2f} 秒，{key.upper()}）：{exc}") from exc
                    if prior is not None and prior.highlight == cue.highlight:
                        same = menu_matches(prior, scene, vision)
                        if prior.highlight == DESTINATION_HIGHLIGHT:
                            same = same and region_score(prior.frame, scene, TRAVEL_REGION, (144, 32), vision.cv) >= .88
                        if same:
                            raise ValueError("相邻按键间未观察到目的地选项变化")
                    prior = cue
                elif key == "e" and not vision.sees(scene, "bonfire_prompt"):
                    raise ValueError("打开菜单前未识别到在营火处休息的提示")
                steps.append(TravelStep(key, hold, scene, prior if in_menu else None, approach, movement))
            return TravelLeg(name, start, finish, tuple(steps))
        finally:
            recording.video.release()
    except (OSError, TypeError, ValueError, KeyError, IndexError, RouteStop) as exc:
        raise RouteStop(f"传送录像「{name}」不可用。{exc}") from exc


def load_roundtrip(folders, recovery):
    vision = recovery.vision
    outbound, inbound = (load_leg(name, folder, vision) for name, folder in zip(TRAVEL_LEGS.values(), folders))
    if not (recovery.start_screen(outbound.start) and recovery.start_screen(inbound.finish)):
        raise RouteStop("传送录像的出发和返回画面需与双背刺录像的亚诺尔隆德起点一致")
    if recovery.start_screen(outbound.finish) or not same_firelink_arrival(outbound.finish, inbound.start, vision):
        raise RouteStop("往返录像的传火祭祀场落点不一致，请从传送落地位置开始录返程")
    return outbound, inbound


def follow_leg(leg, arrival, recovery, log, *, departure_confirmed=False, require_loading=False,
               departure=None):
    game, vision = recovery.game, recovery.vision

    def field_ready(frame):
        return vision.field_hud(frame) and not vision.bonfire_menu(frame)

    def bonfire_ready(frame):
        return field_ready(frame) and vision.sees(frame, "bonfire_prompt")

    if not leg.steps:
        raise RouteStop("返程只支持螺旋剑残骸。")
    log(f"传送 · {leg.name}")
    loading_seen = False
    for index, step in enumerate(leg.steps, 1):
        if step.menu is not None and step.menu.highlight == DESTINATION_HIGHLIGHT:
            loading_seen = confirm_destination(leg.name, leg.steps[-1].menu, recovery, log)
            break
        approached_bonfire = index > 1 and leg.steps[index - 2].approach

        def step_scene_matches(frame):
            # A focus wait or review may outlive a previous confirmation.
            # Once the recorded walk starts the initial pose no longer applies.
            if index == 1 and departure is not None:
                return field_ready(frame) and departure(frame)
            if departure_confirmed:
                return field_ready(frame)
            return same_scene(step.scene, frame, vision)

        def matches(frame):
            if step.menu is not None:
                return bonfire_option_matches(step.menu, frame, vision)
            if step.key == "e":
                # Releasing movement on the first prompt changes where we stand before E.
                return bonfire_ready(frame) and (approached_bonfire or step_scene_matches(frame))
            return step_scene_matches(frame)

        observed = recovery.observe(matches, 8.0)
        if observed is None:
            if step.key == "e" and step.menu is None:
                raise RecoverableRouteStop(f"{leg.name}第 {index} 步未确认可以在篝火处休息，未按 E")
            raise RecoverableRouteStop(f"{leg.name}第 {index} 步画面与录像不符，已在输入前停止")
        keys = "+".join(dict.fromkeys(key.upper() for _, down, key in step.movement if down))
        log(f"{leg.name} · 第 {index}/{len(leg.steps)} 步 · {keys or step.key.upper()}")
        if step.movement:
            play_movement(game, step.movement)
        elif step.key in MOVEMENT_KEYS:
            if step.approach:
                if not bonfire_ready(observed):
                    approach_bonfire(leg, step, recovery, field_ready, bonfire_ready, log)
            else:
                game.key(step.key, True)
                try:
                    game.wait(step.hold)
                finally:
                    game.key(step.key, False)
        elif step.key == "e" and index < len(leg.steps) and leg.steps[index].menu is not None:
            next_cue = leg.steps[index].menu

            def next_menu(frame):
                if next_cue.highlight == DESTINATION_HIGHLIGHT:
                    return destination_menu_open(next_cue, frame, vision)
                return bonfire_option_matches(next_cue, frame, vision)

            advance_bonfire_menu(leg.name, matches, next_menu, recovery, log)
        else:
            game.tap(step.key)
    if require_loading:
        frame = wait_for_travel_load(recovery, arrival, loading_seen=loading_seen)
        if frame is None:
            raise RecoverableRouteStop(f"{leg.name}后未确认加载结束并恢复操作")
        log(f"传送加载结束 · {leg.name}")
    else:
        frame = recovery.observe(arrival, 45.0)
        if frame is None:
            raise RouteStop(f"{leg.name}后未确认目标落点")
        log(f"已确认落点 · {leg.name}")
    return frame


def advance_bonfire_menu(label, previous, ready, recovery, log):
    """Retry an E transition only while the verified old state persists."""
    game = recovery.game
    for attempt in range(2):
        live = game.frame()
        if ready(live):
            return
        if not previous(live):
            log(f"{label} · 营火菜单切换前画面变化，已保留画面", live)
            raise RecoverableRouteStop(f"{label} · 未确认营火菜单的原选项，未按 E")
        if attempt:
            log(f"{label} · 原选项仍然有效，重试一次打开菜单", live)
        state_changed = False

        def transitioned(frame):
            nonlocal state_changed
            matched = ready(frame)
            if matched or not previous(frame):
                state_changed = True
            return matched

        game.tap("e")
        if recovery.observe(transitioned, MENU_TRANSITION_TIMEOUT, stable=2) is not None:
            return
        # Even if a menu briefly appeared, do not replay E after any
        # ambiguous transition: it could confirm another action.
        if state_changed or recovery.observe(previous, .8, stable=3) is None:
            log(f"{label} · 营火菜单切换未确认，已保留画面", game.frame())
            raise RecoverableRouteStop(f"{label} · 营火菜单状态变化，停止确认")
    log(f"{label} · 两次打开营火菜单均未成功，已保留画面", game.frame())
    raise RecoverableRouteStop(f"{label} · 未确认打开营火菜单")


def approach_bonfire(leg, step, recovery, field_ready, bonfire_ready, log):
    game = recovery.game
    last = None

    def check(frame):
        nonlocal last
        last = frame
        if not field_ready(frame):
            log(f"{leg.name} · 接近篝火时画面已不安全，停止走位", frame)
            raise RecoverableRouteStop(f"{leg.name}接近篝火时画面不可操作")
        return bonfire_ready(frame)

    def move(seconds):
        deadline = time.monotonic() + seconds
        game.key(step.key, True)
        try:
            return recovery.observe(check, deadline - time.monotonic(), stable=1, interval=.035)
        finally:
            game.key(step.key, False)

    if move(step.hold + .20) is not None:
        return
    # HUD can appear after releasing movement. Wait first, rather than
    # continually walking past the rest prompt.
    if recovery.observe(check, .40, stable=2) is not None:
        return
    # Only extend a short, recorded forward approach, once and by at most
    # 250 ms. All other movement remains within its recorded bound.
    # A frozen pre-movement image must never authorize another step.
    if isinstance(getattr(game, "screen", None), WindowFrameSource):
        live = recovery.observe(field_ready, .35, stable=2)
        if live is None:
            raise RecoverableRouteStop(f"{leg.name}未确认松键后的新画面，未补走")
    else:
        live = game.frame()
    if check(live):
        return
    if step.key == "w" and step.hold <= .65:
        log(f"{leg.name} · 原篝火提示未出现，短步重试一次", live)
        if move(.25) is not None or recovery.observe(check, .40, stable=2) is not None:
            return
    log(f"{leg.name} · 篝火提示未确认，已保留最后画面", last)
    raise RecoverableRouteStop(f"{leg.name}未在记录的走位范围内确认篝火提示")


def play_movement(game, edges):
    held = {}
    previous = 0
    try:
        for stamp, down, key in edges:
            if stamp > previous:
                game.wait(stamp - previous)
            if down:
                held[key] = None
            game.key(key, down)
            if not down:
                held.pop(key)
            previous = stamp
    finally:
        for key in reversed(held):
            game.key(key, False)


def travel_roundtrip(legs, recovery, log):
    outbound, inbound = legs
    follow_leg(outbound, lambda frame: same_firelink_arrival(inbound.start, frame, recovery.vision), recovery, log)
    return follow_leg(inbound, recovery.start_screen, recovery, log, departure_confirmed=True)
