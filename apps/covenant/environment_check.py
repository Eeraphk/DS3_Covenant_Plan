"""Check whether the game can reach each route's pre-equipped slots."""

import time

from capture import WindowFitError, fit_game_window
from concord_route import (
    GEOMETRY, Game, GameFocusLost, GameWindowUnavailable, RouteCancelled, RouteStop, RouteWindows, load_calibrated_vision,
)
from game_frames import WindowFrameSource, open_game_screen
from material_routes import (
    GRIP_LABELS, ONE_HAND_EACH, RIGHT_TWO_HANDED, ROUTE_MATERIALS, active_hands, arrival_title_visible,
    WEAPON_SLOTS, expose_weapon_slots, material_slot_image, material_slot_matches as environment_slot_matches, material_slot_target,
    missing_weapon_hint, prepare_reference, same_slot_icon, secondary_loadout_hud, storage_limit_dialog,
)
from recovery_loop import Recovery, SLOT_SETTLE_SECONDS, SLOTS, SPELL_RETURN_LIMIT, death_banner, health_visible
from replay_route import pickup_popup


def result(name, tone, detail):
    return {"name": name, "tone": tone, "detail": detail}


def display_hint(info):
    # Windows can report HDR on one monitor while the game is captured in
    # SDR. This optional label must never choose a recognition path or gate play.
    try:
        from display_mode import game_display_mode
        mode = game_display_mode(info.hwnd)
    except Exception:
        mode = None
    label = f"游戏所在屏幕 · Windows {mode}" if mode else "未获取显示模式"
    return result("亮度适配", "success", f"{label}。自动适配已启用，保持当前设置即可试跑。")


def field_issue(frame, vision, *, check_hands=True, references=()):
    cv, np = vision.cv, vision.np
    sample = frame[::12, ::12]
    if sample.mean() < 3 and sample.std() < 3:
        return "当前为黑屏，可能正在加载。"
    if death_banner(frame, np):
        return "识别到死亡画面，请等复活。"
    if vision.sees(frame, "return_dialog") or vision.bonfire_menu(frame):
        return "请关闭返程或营火菜单。"
    if storage_limit_dialog(frame, cv, np) or pickup_popup(frame, vision):
        return "请关闭持有上限或拾取提示。"
    if arrival_title_visible(frame):
        return "请等区域标题淡出。"
    if not health_visible(frame, np) or (check_hands and not any(active_hands(frame))
                                         and not secondary_loadout_hud(frame, vision, cv, references)):
        return "未确认可操作画面。请进入安全场景并显示装备栏。"
    return ""


def load_targets(references, cv, np, vision):
    targets, issues = {}, {}
    for key, folder in references.items():
        if folder is None:
            issues[key] = "缺参考录像。可在路线设置中录制或选用已有录像。"
            continue
        try:
            _, anchor, _ = prepare_reference(folder, key, cv, np, opening_only=True)
        except (OSError, RouteStop, cv.error) as exc:
            issues[key] = f"无法读取开局配装。{exc}"
        else:
            targets[key] = (
                active_hands(anchor),
                {name: material_slot_target(anchor, name, cv, vision) for name, _, _ in SLOTS},
            )
    return targets, issues


SLOT_STABLE_MIN = .96
SLOT_RESTORE_MIN = .94
SLOT_UNCHANGED_GRACE_NS = 900_000_000
SLOT_STABLE_FRAMES = 3
SLOT_OBSERVE_PASSES = 2
SLOT_OBSERVE_SECONDS = 1.4
SLOT_SCAN_PASSES = 2
SLOT_RESTORE_PASSES = 2


def wait_stable_slot(recovery, name, ready, *, after_ns=None, previous=None):
    """Wait passively for three distinct, mutually consistent safe samples.

    WGC can return the same cached frame on consecutive reads. Never count it
    twice, or count a pre-key frame as evidence that a post-key slot changed.
    Only a temporary frame freshness failure gets retried; a lost window,
    changed geometry, cancel or any unsafe scene must not cause another tap.
    """
    game, cv = recovery.game, recovery.vision.cv
    screen = getattr(game, "screen", None)
    uses_wgc = isinstance(screen, WindowFrameSource)
    floor = after_ns if after_ns is not None else (time.perf_counter_ns() if uses_wgc else None)
    for _ in range(SLOT_OBSERVE_PASSES):
        last_stamp = None
        anchor = None
        count = 0

        def stable(image):
            nonlocal last_stamp, anchor, count
            if not ready(image):
                anchor, count = None, 0
                return False
            stamp = screen.last_grab_ns if uses_wgc else time.perf_counter_ns()
            if stamp is None or stamp == last_stamp or (floor is not None and stamp <= floor):
                return False
            last_stamp = stamp
            icon = material_slot_image(image, name, cv)
            # A real unchanged slot is allowed (one equipped weapon, for
            # example), but only after extra time for a delayed input/update.
            if previous is not None and after_ns is not None and (
                stamp - after_ns < SLOT_UNCHANGED_GRACE_NS
                and same_slot_icon(name, previous, icon, cv, SLOT_RESTORE_MIN)
            ):
                anchor, count = None, 0
                return False
            if anchor is not None and same_slot_icon(name, anchor, icon, cv, SLOT_STABLE_MIN):
                count += 1
            else:
                anchor, count = icon, 1
            return count >= SLOT_STABLE_FRAMES

        try:
            frame = recovery.observe(stable, SLOT_OBSERVE_SECONDS, stable=1)
        except GameWindowUnavailable as exc:
            if "画面暂未更新" not in str(exc):
                raise
            frame = None
            game.wait(.2)
        if frame is not None:
            return frame, material_slot_image(frame, name, cv)
    raise RouteStop(f"{name}连续两次等待后仍未确认装备栏稳定，请在游戏中核对。")


def scan_slot(frame, slot, recovery, ready, visit):
    name, key, limit = slot
    game, cv = recovery.game, recovery.vision.cv
    if not ready(frame):
        raise RouteStop(f"{name}检查已中断，当前画面不适合切换。")
    frame, initial = wait_stable_slot(recovery, name, ready)
    icon = initial
    changed = False

    def is_initial(other):
        return same_slot_icon(name, initial, other, cv, SLOT_RESTORE_MIN)

    def advance(image, prior):
        if not ready(image):
            raise RouteStop(f"{name}检查已中断，当前画面不适合切换。")
        game.tap(key)
        after_ns = time.perf_counter_ns()
        game.wait(SLOT_SETTLE_SECONDS)
        return wait_stable_slot(recovery, name, ready, after_ns=after_ns, previous=prior)

    found = visit(frame, icon)
    if found:
        return frame, False

    returns = 0
    # A missing optional coin must not drive another lap of the quick bar.
    # Keep the separate restore budget if the original icon was not seen.
    for _ in range(1 if name == "快捷道具" else SLOT_SCAN_PASSES):
        # A single duplicate-looking icon does not prove the end of a slot cycle.
        for _ in range(limit):
            frame, icon = advance(frame, icon)
            original = is_initial(icon)
            changed |= not original
            found = found or visit(frame, icon)
            if found:
                break
            if name == "快捷道具" and original:
                # Allow one lost press on a one-item bar. Once a different
                # item has been seen, the first stable return ends this scan.
                returns += 1
                if changed or returns >= 2:
                    return frame, not changed
            if name == "法术" and original:
                # Already restored. Do not spend two full 14-key scans on a
                # single wrong spell or a short bar without the target.
                returns += 1
                if returns >= SPELL_RETURN_LIMIT:
                    return frame, not changed

        # Before any retry, restore against the original stable fingerprint,
        # never reset the target to the last observed (possibly wrong) slot.
        # Only another bounded cycle is allowed after a passive recheck.
        for restore_pass in range(SLOT_RESTORE_PASSES):
            for _ in range(limit):
                if is_initial(icon):
                    break
                frame, icon = advance(frame, icon)
                changed |= not is_initial(icon)
                found = found or visit(frame, icon)
            if is_initial(icon):
                break
            if restore_pass + 1 < SLOT_RESTORE_PASSES:
                frame, icon = wait_stable_slot(recovery, name, ready)
                found = found or visit(frame, icon)
                if is_initial(icon):
                    break
        if not is_initial(icon):
            raise RouteStop(f"未确认已切回原来的{name}（已重试），请在游戏中核对。")
        if found:
            return frame, not changed

    return frame, not changed


class GripNotChanged(RouteStop):
    def __init__(self, frame):
        super().__init__("重试后仍未确认持握切换，请检查 F 键和装备。")
        self.frame = frame


def wait_stable_grip(recovery, allowed, *, after_ns=None, previous=None):
    """Passively confirm the same known grip in three fresh safe frames."""
    game = recovery.game
    screen = getattr(game, "screen", None)
    uses_wgc = isinstance(screen, WindowFrameSource)
    floor = after_ns if after_ns is not None else (time.perf_counter_ns() if uses_wgc else None)
    for _ in range(SLOT_OBSERVE_PASSES):
        stamp_seen, last, count = None, None, 0

        def stable(image):
            nonlocal stamp_seen, last, count
            if not allowed(image):
                last, count = None, 0
                return False
            stamp = screen.last_grab_ns if uses_wgc else time.perf_counter_ns()
            if stamp is None or stamp == stamp_seen or (floor is not None and stamp <= floor):
                return False
            stamp_seen = stamp
            current = active_hands(image)
            if current not in GRIP_LABELS or (
                previous is not None and current == previous and after_ns is not None
                and stamp - after_ns < SLOT_UNCHANGED_GRACE_NS
            ):
                last, count = None, 0
                return False
            count = count + 1 if current == last else 1
            last = current
            return count >= SLOT_STABLE_FRAMES

        try:
            frame = recovery.observe(stable, SLOT_OBSERVE_SECONDS, stable=1)
        except GameWindowUnavailable as exc:
            if "画面暂未更新" not in str(exc):
                raise
            frame = None
            game.wait(.2)
        if frame is not None:
            return frame
    raise RouteStop("无法稳定确认当前持握，请在游戏中核对。")


def ensure_environment_grip(recovery, frame, allowed, wanted):
    """Retry F only after observing a stable known grip that is still wrong."""
    if not allowed(frame):
        raise RouteStop("当前画面不适合切换持握，请在游戏中核对。")
    frame = wait_stable_grip(recovery, allowed)
    for _ in range(2):
        previous = active_hands(frame)
        if previous == wanted:
            return frame
        if previous not in GRIP_LABELS or not allowed(frame):
            raise RouteStop("当前画面不适合切换持握，请在游戏中核对。")
        recovery.game.tap("f")
        after_ns = time.perf_counter_ns()
        recovery.game.wait(SLOT_SETTLE_SECONDS)
        frame = wait_stable_grip(recovery, allowed, after_ns=after_ns, previous=previous)
        if active_hands(frame) == wanted:
            return frame
    raise GripNotChanged(frame)


def scan_loadout(game, vision, frame, targets, issues, coin_path, progress, rows):
    cv = vision.cv
    recovery = Recovery(game, frame, vision, lambda *_args, **_kwargs: None)
    references = tuple(required for _, required in targets.values())

    def allowed(image):
        return not field_issue(image, vision, references=references)

    initial_hands = active_hands(frame) if targets else None
    switched, missing_hands = (), ()
    if targets and initial_hands != ONE_HAND_EACH:
        frame, switched, released = expose_weapon_slots(
            recovery, frame, allowed, references,
            lambda live: ensure_environment_grip(recovery, live, allowed, ONE_HAND_EACH), progress,
        )
        # Only a verified F transition proves we started with a two-handed grip.
        # Do not put a newly recovered weapon back into an empty slot.
        available = active_hands(frame)
        missing_hands = tuple(slot[0] for slot, lit in zip(SLOTS, available) if not lit)
        initial_hands = RIGHT_TWO_HANDED if released else available
        if missing_hands:
            rows.append(result("、".join(missing_hands), "warning", missing_weapon_hint(missing_hands)))
    else:
        available = initial_hands

    def ready(image):
        if not targets or not any(available):
            return not field_issue(image, vision, check_hands=False)
        return allowed(image) and active_hands(image) == available

    if not ready(frame):
        raise RouteStop("请先回到可操作的游戏画面，再检查开局配装。")

    coin_reference = recovery.load_coin(coin_path)
    coin_seen, coin_empty, coin_stock, return_seen = False, False, False, False
    matched = {key: set() for key in targets}
    unchanged = set()
    for index, slot in enumerate(SLOTS):
        name = slot[0]
        if name in missing_hands or (not targets and name != "快捷道具"):
            continue

        def can_scan(image):
            if name not in WEAPON_SLOTS:
                return ready(image)
            return allowed(image) and active_hands(image)[1 - index] == available[1 - index]

        def visit(image, icon):
            nonlocal coin_seen, coin_empty, coin_stock, return_seen
            if name in WEAPON_SLOTS and not active_hands(image)[index]:
                return False
            is_return_item = name == "快捷道具" and vision.sees(image, "return_item")
            for key, (_, required) in targets.items():
                if name not in matched[key] and environment_slot_matches(name, required[name], icon, cv,
                                                                         return_item=is_return_item):
                    matched[key].add(name)
            if name == "快捷道具":
                return_seen = return_seen or is_return_item
                if coin_reference is not None and recovery.coin_matches(coin_reference, image):
                    coin_seen = True
                    if recovery.empty_coin_slot(image):
                        coin_empty = True
                    elif recovery.coin_quantity(image).sum() >= 12:
                        coin_stock = True
            routes_ready = all(name in found for found in matched.values())
            if name == "快捷道具":
                return routes_ready and return_seen and (coin_reference is None or coin_seen)
            return routes_ready

        progress(f"正在检查{name}，请保持游戏在前台。")
        frame, unresponsive = scan_slot(frame, slot, recovery, can_scan, visit)
        if name in WEAPON_SLOTS and not ready(frame):
            raise RouteStop(f"未确认已恢复{name}，请核对当前槽位。")
        if unresponsive:
            unchanged.add(name)

    needs_double_grip = any(hands == RIGHT_TWO_HANDED for hands, _ in targets.values())
    grip_verified = not missing_hands and initial_hands == RIGHT_TWO_HANDED
    if not missing_hands and (initial_hands == RIGHT_TWO_HANDED or needs_double_grip):
        progress("正在核对持握键并恢复开局选择。")
        try:
            frame = ensure_environment_grip(recovery, frame, allowed, RIGHT_TWO_HANDED)
        except GripNotChanged as exc:
            # A known safe original grip may be reported as a route warning.
            # Never turn focus loss, cancelled checks or unreadable frames into success.
            if initial_hands != ONE_HAND_EACH or active_hands(exc.frame) != ONE_HAND_EACH:
                raise
            frame = exc.frame
        else:
            grip_verified = active_hands(frame) == RIGHT_TWO_HANDED
            if initial_hands == ONE_HAND_EACH:
                frame = ensure_environment_grip(recovery, frame, allowed, ONE_HAND_EACH)
    if targets and active_hands(frame) != initial_hands:
        raise RouteStop("未确认已恢复检查前的持握，请在游戏中核对。")
    if missing_hands:
        rows.append(result("槽位恢复", "warning", "已核对其余可用槽位，未验证持握切换。"))
    elif switched:
        rows.append(result("槽位恢复", "success", f"已切出{'、'.join(switched)}，保留左右手各持。其余槽位已恢复。"))
    else:
        rows.append(result("槽位恢复", "success", "已切回检查前可识别的槽位和持握。" if targets else "已恢复原快捷道具。"))
    if unchanged:
        names = "、".join(name for name, _, _ in SLOTS if name in unchanged)
        rows.append(result("切换响应", "warning", f"{names}外观未变化。若这些栏位缺项，请核对预装槽和方向键。"))
    rows.append(result("螺旋剑残骸", "success" if return_seen else "warning",
                       "可从快捷栏切出。" if return_seen else "遍历时未识别到，请预装到快捷栏。"))
    if coin_stock:
        coin_detail = "可切出，画面显示有余量。"
    elif coin_empty:
        coin_detail = "已装备，数量显示为 0。已用完，可继续刷取。"
    elif coin_seen:
        coin_detail = "可切出，暂时读不清数量。"
    elif coin_reference is None:
        coin_detail = "未配置有效硬币样本。可在路线设置导入硬币数量可见的截图。"
    else:
        coin_detail = "本次未确认硬币状态，可继续刷取。可选中硬币后再检查。"
    rows.append(result("生锈硬币", "success" if coin_stock else "warning", coin_detail))

    for key, (label, _, _) in ROUTE_MATERIALS.items():
        if key in issues:
            rows.append(result(label, "warning", issues[key]))
            continue
        if key not in targets:
            continue
        hands, required = targets[key]
        missing = [name for name in required if name not in matched[key]]
        details = [f"未找到录像中的{'、'.join(missing)}。"] if missing else []
        if "法术" in missing:
            details.append("请在营火记忆开局法术，默认路线使用隐形身躯。")
        if hands not in GRIP_LABELS:
            details.append("录像开局持握未识别。")
        elif hands == RIGHT_TWO_HANDED and not grip_verified and not missing_hands:
            details.append("未确认右手双持键能切换。")
        rows.append(result(label, "warning" if details else "success",
                           "".join(details) or f"所需槽位均已识别 · {GRIP_LABELS[hands]}。"))


def inspect_environment(references, coin_path, stopped, listener, progress, *, manual=()):
    import cv2 as cv
    import mss
    import numpy as np

    windows = RouteWindows()
    deadline = time.monotonic() + 8
    info = windows.current()
    while info is None and time.monotonic() < deadline:
        if stopped.wait(.1):
            return [result("环境检查", "warning", "已取消。")]
        info = windows.current()
    if info is None:
        found = windows.find_game()
        detail = ("未找到魂3窗口，请先打开游戏。" if found is None else
                  "魂3窗口已最小化，请恢复窗口后复查。" if found[2] else
                  "魂3未在前台。请开始检查后切回游戏。")
        return [result("游戏窗口", "warning", detail)]

    before = info
    try:
        info = fit_game_window(windows, info, stopped)
    except WindowFitError as exc:
        return [result("游戏窗口", "warning", str(exc))]
    size = f"{info.width}×{info.height} / DPI {info.dpi}"
    if before != info:
        size += " · 已自动适配 1080p 窗口"
    if (info.width, info.height, info.dpi) != GEOMETRY:
        return [result("游戏窗口", "warning", f"当前 {size}。画面识别需要 1920×1080 / DPI 96。")]

    rows = [result("游戏窗口", "success", f"魂3在前台 · {size}"), display_hint(info)]
    try:
        progress(f"正在读取 {len(references)} 条路线的开局配装。" if references else "只核对游戏状态和公共道具。")
        rows.extend(result(label, "manual", "手动配装 · 武器、持握和法术自行准备。")
                    for key, (label, _, _) in ROUTE_MATERIALS.items() if key in manual)
        vision = load_calibrated_vision(cv, np)
        targets, issues = load_targets(references, cv, np, vision)
        with open_game_screen(info, stopped) as (screen, source):
            rows.append(result("画面来源", "success" if isinstance(screen, WindowFrameSource) else "warning", source))
            game = Game(screen, windows, info, np, stopped, listener)
            try:
                frame = game.frame()
                issue = field_issue(frame, vision, check_hands=bool(targets),
                                    references=tuple(required for _, required in targets.values()))
                if issue:
                    return rows + [result("游戏画面", "warning", issue)]
                rows.append(result("游戏画面", "success", "已确认游戏场景，可检查开局状态。"))
                scan_loadout(game, vision, frame, targets, issues, coin_path, progress, rows)
            finally:
                game.release()
    except RouteCancelled:
        rows.append(result("环境检查", "warning", "已取消。若检查时已切换槽位，请手动核对。"))
    except GameFocusLost:
        rows.append(result("环境检查", "warning", "魂3失去前台，检查已中断。请核对当前槽位后重试。"))
    except (OSError, RouteStop, mss.exception.ScreenShotError, cv.error) as exc:
        rows.append(result("环境检查", "warning", f"{exc} 如已切换槽位，请手动核对。"))
    return rows
