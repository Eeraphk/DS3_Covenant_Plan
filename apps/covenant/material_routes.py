"""Single-run replay calibrated from each covenant material's own recording."""

from bisect import bisect_left
from collections import deque
from contextlib import closing
from dataclasses import replace
from functools import lru_cache
from itertools import count
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile

from battle_recording import BATTLE_FRAMES, SOUL_PIXELS, BattleFrameExport, open_battle_recording, timeline_hashes
from capture import MIN_FREE_BYTES
from concord_route import (
    GameFocusLost, GameFocusTimeout, GameWindowUnavailable, QUICK_ITEM_SWITCH_LIMIT, Recording, RecoverableRouteStop,
    RouteRepairError, RouteStop, Vision, load_calibrated_vision,
)
from game_frames import observe_frames
from farm_evidence import crop, save_recovery_pickup
from soul_awards import WIDE_BOX, SoulHUD, WalletGrowth, confirmed_awards
from recovery_loop import (
    RETURN_TIMEOUT, Recovery, SLOT_SETTLE_SECONDS, SLOTS, SlotNotConfirmed, death_banner, health_visible,
    select_return_destination,
)
from replay_route import (
    NS, START_REGIONS, ReplayCheck, ReplayFocusLost, ReplayPlan, ReplayTimingExceeded, RoundInterrupted, image_score,
    pickup_popup, play_replay, recorded_return_checks, recording_context, region_image,
    replay_metadata,
)
from travel_route import load_leg, same_firelink_arrival


# Keep stable settings keys independent of the recorder's display labels.
ROUTE_MATERIALS = {
    "concord": ("约定之证", "约定之证（耳朵）", "亚诺尔隆德"),
    "sunlight": ("太阳徽章", "太阳徽章", "洛斯里克城"),
    "shackle": ("枷锁脊椎骨", "枷锁脊椎骨", "卡萨斯地下墓地"),
    "swordgrass": ("狼血剑草", "狼血剑草", "要塞遗迹"),
    "tongue": ("发青舌头", "发青舌头", "要塞外围"),
    "dregs": ("人心沉淀物", "人心沉淀物", "艾尔德利奇"),
}


# Keep every patch inside the original compact reference crops. Buffs reach y=165,
# and the spell carousel and weapon requirement marker extend to x=465.
MATERIAL_SCENE_REGIONS = (
    ((115, 175, 610, 370), (480, 588, 672, 716), (480, 720, 692, 820)),
    ((1290, 125, 1790, 370), (1255, 588, 1755, 716), (1220, 720, 1485, 820)),
)
MATERIAL_START_REGIONS = {
    # A nearby bloodstain lights up both sides of the Catacombs bonfire.
    # Sample the upper stonework and the passage away from the brightest surfaces.
    "shackle": (((156, 175, 496, 365), (460, 175, 755, 342), (480, 690, 665, 810)),
                ((1150, 264, 1450, 430), (1120, 590, 1370, 733), (1220, 744, 1485, 822))),
    # At Aldrich keep two right-hand stonework patches above the HUD. Avoid the
    # hanging curtain and the lower corner obscured in older desktop recordings.
    "dregs": (((110, 175, 275, 580), (455, 390, 660, 585), (480, 588, 672, 716)),
              ((1500, 330, 1810, 425), (1500, 552, 1805, 610), (1390, 650, 1805, 742))),
}
# Allow at most one 60 Hz frame of accumulated delay in a single material trial.
MATERIAL_REPLAY_SHIFT_NS = NS // 60
FARM_REPLAY_SHIFT_NS = 2 * NS // 60
# The death banner can appear several seconds after the health bar empties.
DEATH_BANNER_WAIT = 8.0
RETURN_ACTIVATION_SECONDS = 3.0
ARRIVAL_TITLE_TIMEOUT = 6.0
# A confirmed respawn is only a reference for this one opening, never a new
# route template. Compare the walls away from the player, location title and HUD.
RESPAWN_REFERENCE_SECONDS = 30.0
RESPAWN_REGIONS = (
    ((120, 184, 360, 344), (378, 190, 644, 350), (84, 362, 620, 514), (480, 585, 698, 827)),
    ((1260, 184, 1500, 344), (1518, 190, 1784, 350), (1300, 362, 1836, 514), (1230, 585, 1528, 827)),
)
DISK_WAIT_SECONDS = 300
# Upper borders can dim or overlap a weapon icon.
WEAPON_HUD = ((108, 751, 205, 759), (356, 751, 452, 759))
ONE_HAND_EACH = (True, True)
RIGHT_TWO_HANDED = (False, True)
GRIP_LABELS = {ONE_HAND_EACH: "左右手各持装备", RIGHT_TWO_HANDED: "右手武器双持"}
WEAPON_SLOTS = {"左手装备", "右手装备"}
MATERIAL_SLOT_MATCH_MIN = .90
MATERIAL_TRAVEL_LEGS = ("outbound", "inbound")
# Packed stroke masks of the fixed Chinese warning line and its single confirm button.
# The item name on the second line varies and is excluded.
STORAGE_LIMIT_CUES = (
    ((814, 838, 1092, 872), (96, 8), 13, bytes.fromhex(
        "000000000000000000000000"
        "3e17133f8b020405048107e0"
        "263f1fbd1fdfc79dcfe107c0"
        "3c3f3f0d1fcf879f8fe1c7e0"
        "313f130d3f179f9d8f6107c0"
        "3f7fbf8319058387cf6fe5ec"
        "00010183090101040040000c"
        "000000000000000000000000"
    )),
    ((930, 920, 994, 951), (24, 8), 11, bytes.fromhex(
        "01010007c5a01fcfe01fc7c01fc7c00bcf8004c8f0000000"
    )),
)


def material_travel_labels(material_id):
    location = ROUTE_MATERIALS[material_id][2]
    return {"outbound": f"{location} → 传火祭祀场", "inbound": f"传火祭祀场 → {location}"}


class MaterialTravelVision(Vision):
    def field_hud(self, frame):
        return health_visible(frame, self.np) and not self.sees(frame, "return_dialog")


def storage_limit_dialog(frame, cv, np):
    kernel = cv.getStructuringElement(cv.MORPH_RECT, (3, 3))
    for (left, top, right, bottom), size, threshold, mask in STORAGE_LIMIT_CUES:
        gray = cv.cvtColor(frame[top:bottom, left:right], cv.COLOR_BGR2GRAY)
        strokes = cv.morphologyEx(gray, cv.MORPH_TOPHAT, kernel)
        ink = cv.resize(strokes, size, interpolation=cv.INTER_AREA).ravel() >= threshold
        expected = np.unpackbits(np.frombuffer(mask, dtype=np.uint8)).astype(bool)
        if np.count_nonzero(ink & expected) < .80 * np.count_nonzero(ink | expected):
            return False
    return True


def validate_material_travel(material_id, combat, folders, cv, np, *, vision=None, anchor=None):
    if anchor is None:
        try:
            _, anchor, _ = prepare_reference(combat, material_id, cv, np)
        except RouteStop as exc:
            raise RouteRepairError(str(exc), "battle", material_id) from exc
    regions = MATERIAL_START_REGIONS.get(material_id, MATERIAL_SCENE_REGIONS)
    expected = scene(anchor, cv, regions)
    if vision is None:
        vision = load_calibrated_vision(cv, np, MaterialTravelVision)
    legs = {}

    def same_material_scene(anchor, frame):
        return matches_scene(scene(anchor, cv, regions), scene(frame, cv, regions), cv)

    for direction, folder in folders.items():
        from travel_route import FixedLeg
        if isinstance(folder, FixedLeg):
            if folder != FixedLeg(material_id, direction):
                raise RouteStop("内置营火与当前路线不一致。")
        else:
            meta = replay_metadata(folder, travel=True)
            context = recording_context(meta)
            if context.get("travel_leg") and (context.get("travel_material_id") != material_id
                                              or context["travel_leg"] != direction):
                raise RouteStop("录像标记与当前材料或传送方向不一致。")
            if meta.get("stop_reason") != "user_stop":
                raise RouteStop("请在传送落地并站稳后结束录像。")
        finish_matches = same_material_scene if direction == "inbound" and material_id in MATERIAL_START_REGIONS else None
        label = material_travel_labels(material_id)[direction]
        leg = load_leg(label, folder, vision, finish_matches=finish_matches)
        origin = leg.start if direction == "outbound" else leg.finish
        if not matches_scene(expected, scene(origin, cv, regions), cv):
            position = "出发位置" if direction == "outbound" else "落地位置"
            raise RouteStop(f"{label} · {position}与战斗录像起点不一致，请对齐站位和镜头。")
        legs[direction] = leg
    if len(legs) == 2:
        firelink = legs["outbound"].finish
        if (matches_scene(expected, scene(firelink, cv, regions), cv)
                or not same_firelink_arrival(firelink, legs["inbound"].start, vision)):
            raise RouteStop("去程落点与返程起点不一致，请检查内置营火参考。")
    return legs


def scene(frame, cv, regions=MATERIAL_SCENE_REGIONS):
    return tuple(tuple(region_image(frame, box, (112, 48), cv) for box in side)
                 for side in regions)


def matches_scene(reference, current, cv, *, allow_lighting=False):
    # Each side contributes three separate scenery patches.
    scores = [sorted((image_score(expected, live, cv) for expected, live in zip(a, b)), reverse=True)
              for a, b in zip(reference, current)]
    if all(side[1] >= .85 for side in scores):
        return True
    # Only for already validated destinations. One borderline patch in a
    # dim room can be rescued by three very strong matches across both sides.
    return (allow_lighting and all(side[0] >= .96 and side[1] >= .82 for side in scores)
            and any(side[1] >= .96 for side in scores))


@lru_cache(maxsize=len(ROUTE_MATERIALS))
def _bonfire_template(key, cv):
    """Keep just six small scenery patches per fixed arrival, never the recording."""
    from travel_route import fixed_routes, load_fixed_leg
    arrival = load_fixed_leg(ROUTE_MATERIALS[key][2], fixed_routes(key)["inbound"], cv)
    return scene(arrival.finish, cv, MATERIAL_START_REGIONS.get(key, MATERIAL_SCENE_REGIONS))


def identify_bonfire(anchor, cv):
    """Suggest a different material only for one unambiguous, two-sided match."""
    result = None
    try:
        for key in ROUTE_MATERIALS:
            candidate = scene(anchor, cv, MATERIAL_START_REGIONS.get(key, MATERIAL_SCENE_REGIONS))
            if matches_scene(_bonfire_template(key, cv), candidate, cv):
                if result is not None:
                    return None
                result = key
    except (RouteStop, OSError, ValueError, TypeError, cv.error):
        return None
    return result


def recorded_bonfire(folder, key):
    """Read the exact pre-input frame used by replay, including for older F8 routes."""
    try:
        import cv2
        import numpy as np
        _, anchor, _ = prepare_reference(folder, key, cv2, np, opening_only=True)
        return identify_bonfire(anchor, cv2)
    except (ImportError, RouteStop, OSError, ValueError, TypeError, AttributeError, RecursionError):
        return None


def material_landing(material_id, cv, *anchors):
    """Use the same two-sided scenery test for travel, recovery and respawn.

    The already validated recordings may show different lighting or bloodstains.
    Never combine the left side of one match with the right side of another.
    """
    regions = MATERIAL_START_REGIONS.get(material_id, MATERIAL_SCENE_REGIONS)
    references = tuple(scene(anchor, cv, regions) for anchor in anchors)

    def matches(image):
        current = scene(image, cv, regions)
        return any(matches_scene(reference, current, cv, allow_lighting=True) for reference in references)

    return matches


def loading_checks(frames, plan, recording, cv, *, hints=None):
    checks = {}
    dark_since = None
    deadlines = [report.ns + plan.first_ns for report in plan.reports]
    stamps = times_ns(frames)
    for previous, current in zip(frames, frames[1:]):
        if previous["black_candidate"]:
            if dark_since is None:
                dark_since = previous["t_ns"]
            if current["black_candidate"]:
                continue
            visible = current["t_ns"]
            if visible - dark_since >= NS // 4:
                first = bisect_left(deadlines, dark_since)
                resumed = bisect_left(deadlines, visible, lo=first)
                pressed = any(down for report in plan.reports[first:resumed] for _, _, down in report.edges)
                # Releases (including F10 cleanup) must not require a new action checkpoint.
                while resumed < len(deadlines) and plan.reports[resumed].release_only:
                    resumed += 1
                early = resumed < len(deadlines) and deadlines[resumed] - visible < 150_000_000
                if (pressed or early) and hints is not None and "加载时按键偏早" not in hints:
                    hints.append("加载时按键偏早")
                if resumed < len(deadlines):
                    deadline = deadlines[resumed]
                    # Preserve the live checkpoint even for an input on the first visible frame.
                    sample = frames[max(bisect_left(stamps, visible), bisect_left(stamps, deadline) - 1)]
                    expected = scene(read_frame(recording, sample), cv)
                    checks[deadline - plan.first_ns] = ReplayCheck(
                        max(visible if not early else dark_since, deadline - 350_000_000) - plan.first_ns,
                        lambda frame, anchor=expected: matches_scene(anchor, scene(frame, cv), cv),
                        "加载后的画面与参考录像不符，已停止发送输入。",
                    )
            dark_since = None
    return checks


def times_ns(frames):
    return [row["t_ns"] for row in frames]


def read_frame(recording, row):
    return recording.frame_at(row["index"], row["t_ns"] / NS)


def prepare_reference(folder, material_id, cv, np, *, open_recording=None, hints=None, opening_only=False):
    """Read the trial anchor, skipping end and checkpoint images for equipment inspection."""
    if hints is None:
        hints = []
    label = ROUTE_MATERIALS[material_id][0]
    regions = MATERIAL_START_REGIONS.get(material_id, MATERIAL_SCENE_REGIONS)
    open_recording = open_recording or open_battle_recording
    try:
        meta = replay_metadata(folder, material_trial=True)
        context = recording_context(meta)
        tagged = context.get("material_route_id")
        original = tagged or material_id
        if (not isinstance(original, str) or original not in ROUTE_MATERIALS
                or context.get("material") not in ROUTE_MATERIALS[original][:2]):
            raise RouteStop(f"这段录像不属于「{label}」。")
        if meta.get("stop_reason") == "duration_limit":
            hints.append("录到时长上限，请核对结尾")
        elif meta.get("stop_reason") != "user_stop":
            raise RouteStop("录像未正常结束，请选用完整的一轮录像。")
        with closing(open_recording(folder, cv, np)) as recording:
            frames = recording.frame_rows
            plan = ReplayPlan.from_rows(folder, meta, recording.events, frames, material_trial=True, hints=hints)
            stamps = times_ns(frames)
            if (len(frames) != meta["counts"]["frame"] or len(frames) < 2
                    or any(row["index"] != index or type(row["t_ns"]) is not int or row["t_ns"] < 0
                           or type(row["black_candidate"]) is not bool for index, row in enumerate(frames))
                    or any(earlier >= later for earlier, later in zip(stamps, stamps[1:]))
                    or stamps[-1] > meta["elapsed_s"] * NS
                    or recording.frame_count() != len(frames)):
                raise RouteStop("画面日志或视频帧数不完整。")
            last_input = plan.first_ns + plan.reports[-1].ns
            start_row, end_row = frames[plan.start_frame], frames[-1]
            start_frame = read_frame(recording, start_row)
            # A deliberate rebind changes the active profile, not the F8 files.
            # Never accept a foreign tag on the strength of a profile alone.
            if original != material_id and identify_bonfire(start_frame, cv) != material_id:
                raise RouteStop(f"这段录像不属于「{label}」。")
            if opening_only:
                return plan, start_frame, {}
            if plan.first_ns - stamps[0] < NS // 2 or start_row["t_ns"] >= plan.first_ns:
                hints.append("起步较快")
            if end_row["t_ns"] - last_input < 1_500_000_000:
                hints.append("收尾停留较短")
            end_frame = read_frame(recording, end_row)
            if end_row["black_candidate"] or not (health_visible(start_frame, np) and health_visible(end_frame, np)):
                hints.append("首尾画面未看清")
            elif not matches_scene(scene(start_frame, cv, regions), scene(end_frame, cv, regions), cv):
                hints.append("起点和终点画面有差异")
            # A return animation and loading can continue long after the last input.
            plan = replace(plan, duration_ns=max(plan.reports[-1].ns, end_row["t_ns"] - plan.first_ns))
            return plan, start_frame, loading_checks(frames, plan, recording, cv, hints=hints)
    except (OSError, KeyError, TypeError, IndexError, ValueError, cv.error) as exc:
        raise RouteStop(f"无法读取「{label}」的参考录像。{exc}") from exc


def require_scene(game, expected, cv, failure, *, regions=MATERIAL_SCENE_REGIONS):
    def correct(image):
        return health_visible(image, game.np) and matches_scene(expected, scene(image, cv, regions), cv)

    frame = observe_frames(game, correct, .8, 2, interval=.12)
    if frame is None:
        raise RouteStop(failure)
    return frame


def active_hands(frame):
    # A lit durability bar is a thin red stripe. Compare against the rows
    # immediately above and below it, independent of the monitor black level.
    def stripe(left):
        band = frame[906:913:2, left:left + 89].astype("int16")
        red = band[:, :, 2] - band[:, :, :2].max(axis=2)
        edge = (red[1] - red[0] >= 12) & (red[1] - red[3] >= 12)
        # For a weak/tone-mapped stripe require a second row of red as well.
        strong = (band[1, :, 2] > 35) & (band[1, :, :2].max(axis=1) < 14)
        stripe_pixels = edge & (strong | ((red[1] >= 24) & (red[2] >= 24)))
        return bool(stripe_pixels.sum() >= 20)

    return stripe(113), stripe(359)


def arrival_title_visible(frame):
    # The centered area title has a thin white rule across the screen.
    band = frame[544:560, 440:1480:4].astype("int16")
    light = band.min(axis=2)
    neutral = band.max(axis=2) - light < 20
    line = light[4:-4]
    contrast = (line - light[:-8] >= 12) & (line - light[8:] >= 12)
    return bool(((line > 65) & neutral[4:-4] & contrast).sum(axis=1).max() >= 160)


def _field_blocker(image, vision, cv, np):
    if not health_visible(image, np):
        return "血条不可见"
    if vision is not None:
        if vision.bonfire_menu(image):
            return "营火菜单未关闭"
        if vision.sees(image, "return_dialog"):
            return "残骸返程菜单未关闭"
        if pickup_popup(image, vision):
            return "拾取提示未关闭"
        if storage_limit_dialog(image, cv, np):
            return "收纳上限提示未关闭"
    return None


def material_field_ready(image, vision, cv, np):
    return _field_blocker(image, vision, cv, np) is None


class _RespawnLanding:
    """Compare fresh frames to the last strictly verified spawn, without learning from retries."""

    def __init__(self, confirmed, landing, cv):
        self.landing = landing
        self.cv = cv
        self.expires = time.monotonic() + RESPAWN_REFERENCE_SECONDS
        self.reference = scene(confirmed, cv, RESPAWN_REGIONS)

    def __call__(self, image):
        if self.landing(image):
            return True
        if time.monotonic() >= self.expires or arrival_title_visible(image):
            return False
        # A nearby effect can cover two adjacent crops in the original test.
        # Require three textured, highly correlated patches on EACH side instead.
        current = scene(image, self.cv, RESPAWN_REGIONS)
        return all(sum(a.std() >= 2 and b.std() >= 2 and image_score(a, b, self.cv) >= .94
                       for a, b in zip(expected, live)) >= 3
                   for expected, live in zip(self.reference, current))

    def wait_for_setup(self, recovery, auto_loadout, log):
        # Use the former two 6 s windows as one passive observation. A stable
        # location alone is insufficient until the title has faded and HUD is ready.
        latest = None
        reason = "没有收到新画面"

        def ready(image):
            nonlocal latest, reason
            latest = image
            reason = _field_blocker(image, recovery.vision, self.cv, recovery.game.np)
            if reason is None:
                if arrival_title_visible(image):
                    reason = "地名尚未淡出"
                elif auto_loadout and not any(active_hands(image)) and not secondary_loadout_hud(
                    image, recovery.vision, self.cv, (opening_icons(recovery.anchor, self.cv),)
                ):
                    reason = "装备栏未显示"
                elif not self(image):
                    reason = "营火位置或视角不符"
            return reason is None

        frame = recovery.observe(ready, 2 * ARRIVAL_TITLE_TIMEOUT)
        if frame is None:
            message = f"复活后未确认开局 · {reason or '画面未连续稳定'}"
            try:
                log(message, latest)
            except (OSError, self.cv.error):
                log(message + " · 诊断截图未能保存")
            raise RecoverableRouteStop(message)
        if not self.landing(frame):
            log("复活后已核对两侧场景，继续当前路线")
        return frame


def material_slot_image(image, name, cv):
    left, top, right, bottom = START_REGIONS[name]
    # Leave out the ornament so a dimmed icon can match the same lit weapon.
    box = (left, max(top, WEAPON_HUD[0][3]), right, bottom) if name == "左手装备" else START_REGIONS[name]
    return region_image(image, box, (48, 64), cv)


def material_slot_target(anchor, name, cv, vision):
    if name == "快捷道具" and vision is not None and vision.sees(anchor, "return_item"):
        return None  # An identified return item is matched by its name, independently of icon lighting.
    return material_slot_image(anchor, name, cv)


def same_slot_icon(name, reference, live, cv, threshold):
    if reference is None or live is None or reference.shape != live.shape:
        return False
    if (reference == live).all():
        return True
    full = image_score(reference, live, cv)
    if full >= threshold:
        return True
    # Weapon slot selection glow is around the border. Preserve the full-image
    # check and permit a fallback only with strong independent inner-icon
    # evidence, not merely because the full-image score almost passed.
    if name not in WEAPON_SLOTS or reference.ndim != 2 or min(reference.shape) < 36 or full < .82:
        return False
    a, b = reference[6:-6, 6:-6], live[6:-6, 6:-6]
    return min(a.std(), b.std()) >= 8 and image_score(a, b, cv) >= max(.96, threshold)


def material_slot_matches(name, target, icon, cv, *, return_item=False):
    if target is None:
        return return_item
    if name in WEAPON_SLOTS:
        return target.min() != target.max() and same_slot_icon(name, target, icon, cv, MATERIAL_SLOT_MATCH_MIN)
    return image_score(target, icon, cv) >= MATERIAL_SLOT_MATCH_MIN


class WeaponUnavailable(SlotNotConfirmed):
    """No usable slot was reached after a bounded, visually checked search."""


def opening_icons(anchor, cv):
    return {name: material_slot_image(anchor, name, cv) for name, _, _ in SLOTS}


def secondary_loadout_hud(frame, vision, cv, references):
    """Both bars can be dark with empty slots. Require a separate known HUD element."""
    # MaterialTravelVision.field_hud only checks the health bar. Do not use
    # that here: on a hidden HUD neither the arrows nor F may be sent.
    icons = opening_icons(frame, cv)
    if any(all(material_slot_matches(name, slots[name], icons[name], cv) for name in WEAPON_SLOTS)
           for slots in references):
        # Both expected icons still visible but both stripes lost is an
        # unreadable grip, not evidence that the player has two empty hands.
        return False
    if vision is not None and vision.sees(frame, "return_item"):
        return True
    for expected in references:
        if any(icons[name].std() >= 4 and material_slot_matches(name, expected[name], icons[name], cv)
               for name in ("法术", "快捷道具")):
            return True
    return False


def missing_weapon_hint(names):
    hands = "、".join(names)
    keys = " / ".join(key for name, key in (("左手装备", "←"), ("右手装备", "→")) if name in names)
    return f"未找到可用的{hands}。请在对应手的任一槽位预装武器，并核对切换键 {keys}。"


def expose_weapon_slots(recovery, frame, allowed, references, release_grip, progress):
    """Find equipped hands before normal slot selection. Never equip from inventory.

    An unlit stripe alone cannot distinguish an empty left hand from the
    dimmed offhand in a right two-handed grip. Only toggle on icon evidence.
    """
    cv = recovery.vision.cv
    game = recovery.game
    switched = []

    def known_offhand(image):
        if active_hands(image) != RIGHT_TWO_HANDED:
            return False
        icon = material_slot_image(image, "左手装备", cv)
        return any(material_slot_matches("左手装备", slots["左手装备"], icon, cv) for slots in references)

    def stable():
        last = None
        count = 0

        def same(image):
            nonlocal last, count
            if not allowed(image):
                last, count = None, 0
                return False
            hands = active_hands(image)
            count = count + 1 if hands == last else 1
            last = hands
            return count >= 3

        live = recovery.observe(same, 1.4, stable=1)
        if live is None:
            raise RecoverableRouteStop("切换武器前未确认安全画面和稳定的装备栏。")
        return live

    if known_offhand(frame):
        return release_grip(frame), (), True
    frame = stable()
    if known_offhand(frame):
        return release_grip(frame), (), True
    # Recover the right weapon first if both hands are dark. A dimmed
    # offhand may then become identifiable without cycling its slot.
    for index in (1, 0):
        name, key, limit = SLOTS[index]
        if active_hands(frame)[index]:
            continue
        if known_offhand(frame):
            frame = release_grip(frame)
            break
        progress(f"{name}未亮，正在查找预装武器。")
        unchanged = 0
        for _ in range(limit):
            before = active_hands(frame)
            old_icon = material_slot_image(frame, name, cv)
            game.tap(key)
            game.wait(SLOT_SETTLE_SECONDS)
            frame = stable()
            if active_hands(frame) == before:
                # Allow a late switch before repeating an unchanged key.
                game.wait(.25)
                frame = stable()
            hands = active_hands(frame)
            if before[1 - index] and not hands[1 - index]:
                raise RecoverableRouteStop("切换武器时另一侧装备栏发生变化，请核对持握。")
            if hands[index] or known_offhand(frame):
                switched.append(name)
                if not hands[index]:
                    frame = release_grip(frame)
                break
            moved = not same_slot_icon(name, old_icon, material_slot_image(frame, name, cv), cv, .94)
            unchanged = 0 if moved else unchanged + 1
            if unchanged >= 2:
                break
    return frame, tuple(switched), False


def switch_material_grip(recovery, image, allowed):
    previous = active_hands(image)
    if previous not in GRIP_LABELS:
        raise RecoverableRouteStop("持握不明确，等待装备栏稳定后再试。")

    wanted = ONE_HAND_EACH if previous == RIGHT_TWO_HANDED else RIGHT_TWO_HANDED

    def changed(live):
        return allowed(live) and active_hands(live) == wanted

    for attempt in range(2):
        if attempt:
            # Only a stable *unchanged* grip permits toggling again.
            unchanged = recovery.observe(lambda f: allowed(f) and active_hands(f) == previous, .8)
            if unchanged is None:
                return_late = recovery.observe(changed, .5, stable=2)
                if return_late is not None:
                    return return_late
                break
            recovery.log("持握未改变，重新确认后补按一次 F")
        recovery.game.tap("f")
        result = recovery.observe(changed, 1.5, stable=2)
        if result is not None:
            return result
    raise RecoverableRouteStop("未确认持握发生切换。请检查游戏的持握键是否为 F、武器是否已预装且可用。")


def restore_material_start(game, anchor, frame, cv, log, *, vision=None, auto_loadout=True, landing=None):
    target = active_hands(anchor) if auto_loadout else None
    if auto_loadout and target not in GRIP_LABELS:
        raise RouteStop("录像开头无法确认装备和持握，请使用装备栏清晰的起点录像。")
    recovery = Recovery(game, anchor, SimpleNamespace(cv=cv, np=game.np), log)
    slots = {name: material_slot_target(anchor, name, cv, vision) for name, _, _ in SLOTS
             if auto_loadout or name == "快捷道具"}

    def allowed(image):
        return (material_field_ready(image, vision, cv, game.np) and (landing is None or landing(image))
                and not arrival_title_visible(image) and (not auto_loadout or any(active_hands(image))
                                                          or secondary_loadout_hud(image, vision, cv, (slots,))))

    def matches_slot(name, image):
        expected = slots[name]
        if expected is None:
            return vision.sees(image, "return_item")
        return material_slot_matches(name, expected, material_slot_image(image, name, cv), cv)

    def all_slots(image):
        return all(matches_slot(name, image) for name, _, _ in SLOTS)

    def ready(image):
        return allowed(image) and active_hands(image) == target and all_slots(image)

    if frame is not None and not allowed(frame):
        log("等待营火画面和装备栏稳定", frame)
        frame = None
    if frame is None:
        frame = recovery.observe(allowed, ARRIVAL_TITLE_TIMEOUT)
        if frame is None:
            raise RecoverableRouteStop("等待营火画面和装备栏稳定超时。请关闭菜单，确认站位和武器可用。")
    if not auto_loadout:
        # Keep the recorded quick item even on respawn or when no coin is used.
        # Trial recordings may start with another item. Farming requires the fragment.
        log("手动配装 · 保留武器、持握和法术，只核对快捷道具", frame)
        return recovery.select_slot(frame, "快捷道具", "down", QUICK_ITEM_SWITCH_LIMIT, allowed,
                                    lambda image: matches_slot("快捷道具", image),
                                    target="螺旋剑残骸" if slots["快捷道具"] is None else "录像中的快捷道具")
    slots_ready = all_slots(frame)
    if slots_ready and active_hands(frame) == target:
        return frame
    log("核对录像开局配装与持握", frame)

    def select_slot(frame, name, key, limit, safe, *, hand=None):
        def selected(image):
            return (hand is None or active_hands(image)[hand]) and matches_slot(name, image)

        def same_icon(previous, current):
            if hand is not None and active_hands(previous)[hand] != active_hands(current)[hand]:
                return False
            return same_slot_icon(name, material_slot_image(previous, name, cv),
                                  material_slot_image(current, name, cv), cv, .94)
        return recovery.select_slot(frame, name, key, limit, safe, selected, same_icon=same_icon)

    if not slots_ready or active_hands(frame) not in GRIP_LABELS:
        if (active_hands(frame) == target == RIGHT_TWO_HANDED
                and all(matches_slot(name, frame) for name in slots if name != "法术")):
            # Cycling spells does not require toggling an already-correct two-handed grip.
            spell = next(slot for slot in SLOTS if slot[0] == "法术")
            frame = select_slot(frame, *spell, lambda image: allowed(image) and active_hands(image) == target)
        else:
            if active_hands(frame) != ONE_HAND_EACH:
                frame, _, _ = expose_weapon_slots(
                    recovery, frame, allowed, (slots,),
                    lambda live: switch_material_grip(recovery, live, allowed), log,
                )
                missing = [slot[0] for slot, lit in zip(SLOTS, active_hands(frame)) if not lit]
                if missing:
                    raise WeaponUnavailable(missing_weapon_hint(missing))
            for index, slot in enumerate(SLOTS):
                # A weapon cycle can pass through an empty slot. Only the
                # hand being changed may go dark, and never accept it as a match.
                hand = index if slot[0] in WEAPON_SLOTS else None

                def safe(image):
                    if not allowed(image):
                        return False
                    hands = active_hands(image)
                    return hands == ONE_HAND_EACH if hand is None else hands[1 - hand]

                frame = select_slot(frame, *slot, safe, hand=hand)

    for _ in range(2):
        if active_hands(frame) == target:
            break
        frame = switch_material_grip(recovery, frame, allowed)
    frame = recovery.observe(ready, 2.5, stable=2)
    if frame is None:
        raise RecoverableRouteStop("复核时未确认录像开局的装备与持握。请检查左右手、法术和快捷道具的预装槽位。")
    log(f"已恢复录像开局配装 · {GRIP_LABELS[target]}", frame)
    return frame


def run_material_trial(game, material_id, reference, folder, cv, log, *, auto_loadout=True):
    """Watch the live game like a demo. Only the journal uses the trial directory."""
    try:
        plan, anchor, checks = prepare_reference(reference, material_id, cv, game.np)
    except RouteStop as exc:
        raise RouteRepairError(str(exc), "battle", material_id) from exc
    regions = MATERIAL_START_REGIONS.get(material_id, MATERIAL_SCENE_REGIONS)
    start = scene(anchor, cv, regions)
    game.guard()
    first = require_scene(game, start, cv, "起点画面与参考录像不符。请回到原站位并对齐镜头。", regions=regions)
    restore_material_start(game, anchor, first, cv, log, auto_loadout=auto_loadout)
    log("已核对起点")
    play_replay(game, plan, None, SimpleNamespace(cv=cv), checks, log,
                death_check=lambda frame: death_banner(frame, game.np), checks_label="加载后",
                shift_budget_ns=MATERIAL_REPLAY_SHIFT_NS, sync_time=True)
    end = game.frame()
    game.guard()
    if health_visible(end, game.np) and matches_scene(start, scene(end, cv, regions), cv):
        log("试跑结束，已回到起点。", end)
    else:
        log("未看清回到起点的画面，请自行核对复位。仍可确认通过。", end)


def prepare_material_farm(material_id, reference, cv, np, vision, *, open_recording=None):
    open_recording = open_recording or open_battle_recording
    plan, anchor, checks = prepare_reference(reference, material_id, cv, np, open_recording=open_recording)
    with closing(open_recording(reference, cv, np)) as recording:
        returns = recorded_return_checks(plan, recording, vision, material=True).checks
    if not returns or not vision.sees(anchor, "return_item"):
        raise RouteStop("长期刷取需要从选中螺旋剑残骸开始，并录到选择及确认最后休息的营火。")
    use_ns = min(returns)
    # The recorded menu can advance faster than the capture cadence. Confirm each step live.
    combat = replace(plan, reports=tuple(report for report in plan.reports if report.ns < use_ns),
                     duration_ns=use_ns)
    checks = {stamp: check for stamp, check in checks.items() if stamp < use_ns}
    return combat, anchor, checks, returns[use_ns].predicate


def export_material_battle(material_id, source, destination, cv, np, vision):
    """Create the battle reference archive from a complete, unmodified AVI route."""
    if destination.exists():
        raise RouteStop("精简战斗资料已存在，请选新文件。")
    if not (source / "route.avi").is_file():
        raise RouteStop("导出需要完整的战斗录像 route.avi。")
    hashes = timeline_hashes(source)
    with TemporaryDirectory(dir=destination.parent) as temporary:
        staging = Path(temporary) / BATTLE_FRAMES
        with ZipFile(staging, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            saved = set()

            def export_recording(folder, cv, _np):
                return BattleFrameExport(folder, cv, archive, saved)

            combat, _, _, _ = prepare_material_farm(
                material_id, source, cv, np, vision, open_recording=export_recording,
            )
            start, end = combat.first_ns / NS, (combat.first_ns + combat.duration_ns) / NS
            with closing(Recording(source, cv)) as recording:
                soul_range = [bisect_left(recording.times, stamp) for stamp in (start, end)]
                hud = SoulHUD(cv, np)
                wallet = WalletGrowth()
                retrievals = set()
                with archive.open(SOUL_PIXELS, "w") as souls:
                    def write_crops():
                        for index, frame in enumerate(recording.frames_between(start, end)):
                            souls.write(crop(frame, WIDE_BOX).tobytes())
                            yield index, frame

                    # Export only the exclusion offsets. No wallet history, centre
                    # screenshots or hard-coded reward totals in the reference.
                    for _ in confirmed_awards(write_crops(), lambda f: hud.award(hud.strokes(f)),
                                              hud, export_retrievals=retrievals, wallet=wallet):
                        pass
                archive.writestr("manifest.json", json.dumps({
                    "version": 1, "frame_count": recording.frame_count(),
                    **({"soul_growth": True} if wallet.confirmed and not wallet.direct else {}),
                    "retrievals": sorted(retrievals),
                    "soul_range": soul_range, "timeline": hashes,
                }))
        if hashes != timeline_hashes(source):
            raise RouteStop("录像时间轴在导出期间发生变化，请重试。")
        staging.rename(destination)


class _LandingWatch:
    """Shorten a failed return only on a continuous run of playable, misplaced frames."""
    def __init__(self, log):
        self.log = log
        self.since = None
        self.latest = None

    def reset(self):
        self.since = None

    def check(self, image, now, misplaced):
        if not misplaced or arrival_title_visible(image):
            self.reset()
            return
        # observe_frames ignores cached frames. Do not count a capture gap either.
        if self.since is None or now - self.latest > .5:
            self.since = now
        self.latest = now
        if now - self.since >= ARRIVAL_TITLE_TIMEOUT:
            message = f"场景已恢复，连续 {ARRIVAL_TITLE_TIMEOUT:g} 秒未确认原营火"
            if self.log is not None:
                self.log(message, image)
            raise RecoverableRouteStop(message)


def wait_for_material_return(recovery, field_ready, at_start, *, clock=time.monotonic,
                             selected=None, log=None, watch_landing=False):
    earliest_arrival = clock() + RETURN_ACTIVATION_SECONDS
    saw_blackout = False
    menu_frames = 0
    same_menu = True
    retried = False
    watch = _LandingWatch(log) if watch_landing else None

    def arrived(image):
        nonlocal saw_blackout, earliest_arrival, menu_frames, same_menu, retried
        if recovery.dead(image):
            raise RoundInterrupted("已识别死亡画面，结束本轮回放", died=True)
        now = clock()
        if selected is not None and recovery.vision.sees(image, "return_dialog"):
            if watch:
                watch.reset()
            still_selected = selected(image)
            same_menu = same_menu and still_selected
            menu_frames = menu_frames + 1 if still_selected else 0
            if same_menu and menu_frames >= 3 and now >= earliest_arrival and not retried:
                same_menu = selected(recovery.game.frame())
                if same_menu:
                    log("返程菜单仍停在同一目标，重发一次确认")
                    recovery.game.tap("e")
                    earliest_arrival = clock() + RETURN_ACTIVATION_SECONDS
                    retried = True
            if menu_frames >= 3 and now >= earliest_arrival and retried:
                raise RecoverableRouteStop("重试后返程菜单仍未关闭。")
            return False
        menu_frames = 0
        same_menu = False
        if recovery.vision.return_loading(image):
            saw_blackout = True
            if watch:
                watch.reset()
            return False
        # A long loading screen proves a transition, not its destination.
        ready = now >= earliest_arrival and saw_blackout and field_ready(image)
        matched = ready and at_start(image)
        if watch:
            watch.check(image, now, ready and not matched)
        return matched

    return recovery.observe(arrived, RETURN_TIMEOUT)


def run_material_farm(game, material_id, reference, folder, cv, log, *, managed, coin=None,
                      prepared=None, vision=None, initial_frame=None, recover_position=None, auto_loadout=True,
                      landing=None, coin_status=None):
    """Replay one recorded round when managed is None, observing frames without a video writer."""
    if vision is None:
        vision = load_calibrated_vision(cv, game.np)
    combat, anchor, checks, can_return = (prepared or
                                          prepare_material_farm(material_id, reference, cv, game.np, vision))
    location = landing or material_landing(material_id, cv, anchor)
    respawn = None

    def field_ready(image):
        return material_field_ready(image, vision, cv, game.np)

    def at_start(image):
        return field_ready(image) and (respawn or location)(image)

    def routine(message, frame=None, **fields):
        log(message, **fields)

    recovery = Recovery(game, anchor, vision, routine)

    # Demo playback has no video or farm ledger to review. Reuse only the fresh
    # landing observations we already make outside the timed combat segment.
    demo_hud = SoulHUD(cv, game.np) if managed is None and landing is not None else None
    before, after = deque(maxlen=2), deque(maxlen=2)

    def sample_balance(predicate, readings):
        if demo_hud is None:
            return predicate

        def checked(image):
            if not predicate(image):
                readings.clear()
                return False
            try:
                readings.append(demo_hud.balance(image))
            except (cv.error, ValueError, IndexError):
                readings.clear()
            return True

        return checked

    returned = sample_balance(location, after)

    def check_death(image):
        if recovery.dead(image):
            raise RoundInterrupted("已识别死亡画面，结束本轮回放", died=True)

    def return_to_bonfire(round_dir, interruption=None):
        def observed(predicate, timeout, message, *, allow_missing=False):
            def test(image):
                check_death(image)
                return predicate(image)

            def matched_frame(seconds):
                if recovery.observe(test, seconds, stable=2) is not None:
                    image = game.frame()
                    if test(image):
                        return image
                return None

            frame = matched_frame(timeout)
            if frame is not None:
                return frame
            live = game.frame()
            check_death(live)
            if not health_visible(live, game.np) and not vision.sees(live, "return_dialog"):
                log("回火时未确认血量，等待死亡提示或画面恢复")
                frame = matched_frame(DEATH_BANNER_WAIT)
                if frame is not None:
                    return frame
                raise RecoverableRouteStop(f"{message} 血条不可见，等待后仍未确认死亡。")
            if allow_missing:
                return None
            raise RecoverableRouteStop(message)

        def storage_warning(image):
            return health_visible(image, game.np) and storage_limit_dialog(image, cv, game.np)

        def return_ready(image):
            return health_visible(image, game.np) and can_return(image) and not vision.bonfire_menu(image)

        ready_message = "未确认当前选中螺旋剑残骸，已停止回火。"

        def field_alive(image):
            check_death(image)
            return field_ready(image) and vision.field_hud(image)

        def loot_open(image):
            return (health_visible(image, game.np) and not vision.bonfire_menu(image)
                    and pickup_popup(image, vision))

        ready = return_ready
        if interruption is not None:
            ready = lambda image: field_alive(image) or loot_open(image)
            ready_message = "回放中断后未确认可回火画面。"
        frame = observed(lambda image: storage_warning(image) or ready(image), 2.5, ready_message)
        if storage_warning(frame):
            observed(storage_warning, 1.5, "持有与收纳上限提示已变化，停止回火。")
            log("已识别持有与收纳上限提示，关闭提示后回火", notice="storage_full")
            game.tap("e")
            frame = observed(lambda image: not storage_warning(image) and ready(image), 2.0,
                             "未确认持有与收纳上限提示已关闭并恢复回火画面。")
        if interruption is not None:
            if loot_open(frame):
                first = (time.perf_counter_ns() - interruption.origin_ns, frame)
                game.wait(.12)
                frame = observed(loot_open, 1.5, "回火前拾取提示已变化，请核对本轮记录。")
                second = (time.perf_counter_ns() - interruption.origin_ns, frame)
                if managed is not None:
                    save_recovery_pickup(round_dir, (first, second), cv)
                observed(loot_open, 1.5, "回火前未确认拾取提示，请核对本轮记录。")
                log("关闭拾取提示后回火")
                game.tap("e")
                frame = observed(field_alive, 2.0, "关闭拾取提示后未确认回火画面。")
            if not can_return(frame):
                try:
                    recovery.select_slot(frame, "快捷道具", "down", QUICK_ITEM_SWITCH_LIMIT,
                                         field_alive, can_return, target="螺旋剑残骸")
                except SlotNotConfirmed:
                    if health_visible(game.frame(), game.np):
                        raise
                    # A killing blow can arrive while the quick item HUD is changing.
                    observed(field_alive, DEATH_BANNER_WAIT, "切换残骸后未确认画面恢复。")
            observed(lambda image: field_alive(image) and can_return(image), 2.0,
                     "回放中断后未确认选中螺旋剑残骸。")
        game.tap("r")
        dialog = lambda image: vision.sees(image, "return_dialog")
        menu_missing = "未确认残骸返程菜单。"
        frame = observed(dialog, 3, menu_missing, allow_missing=True)
        if frame is None:
            # Accept a late menu before considering a second item-use input.
            frame = observed(lambda image: dialog(image) or (field_alive(image) and can_return(image)),
                             1.5, "未见残骸返程菜单，当前画面无法确认可以重试。")
            if not dialog(frame):
                log("残骸返程菜单未打开，已确认仍在场景且选中残骸，重试一次")
                game.tap("r")
                frame = observed(dialog, 3, "重试后仍未确认残骸返程菜单。")
        def observe_choice(predicate, seconds):
            return observed(predicate, seconds, "未确认返程菜单选项。", allow_missing=True)

        select_return_destination(game, vision, frame, observe_choice, log)

    def finish_return():
        try:
            if not vision.last_bonfire(game.frame()):
                raise RecoverableRouteStop("确认回火前返程选项已变化。")
            game.tap("e")
            return wait_for_material_return(recovery, field_ready, returned, selected=vision.last_bonfire,
                                            log=log, watch_landing=True)
        except GameFocusLost:
            log("等待回火时失去焦点，恢复后核对落点或返程菜单")
            game.recover_focus(log)

        log("回火 · 正在核对原营火或残骸返程菜单")
        watch = _LandingWatch(log)
        previous = None

        def known_state(image):
            nonlocal previous
            check_death(image)
            ready = field_ready(image)
            matched = ready and location(image)
            watch.check(image, time.monotonic(), ready and not matched)
            selected = not ready and vision.last_bonfire(image)
            # Never combine field and dialog frames into one stable observation.
            current = "field" if matched else "menu" if selected else None
            stable = current is not None and previous in (None, current)
            previous = current
            return stable

        restored = recovery.observe(known_state, RETURN_TIMEOUT)
        if restored is None or not vision.last_bonfire(restored):
            return restored
        log("已确认返程菜单仍停在最后休息的营火，再确认一次")
        if not vision.last_bonfire(game.frame()):
            raise RecoverableRouteStop("恢复焦点后返程选项已变化。")
        game.tap("e")
        return wait_for_material_return(recovery, field_ready, returned, log=log, watch_landing=True)

    frame = initial_frame if initial_frame is not None else recovery.observe(at_start, 3, stable=2)
    if frame is None:
        raise RecoverableRouteStop("长期刷取未确认起点，请回到录像里的营火站位和镜头。")

    for number in count(1):
        game.guard()
        if managed is not None and shutil.disk_usage(folder).free < MIN_FREE_BYTES:
            respawn = None
            log("记录磁盘剩余空间不足 1 GiB，最多等待 5 分钟，空间恢复后继续")
            deadline = time.monotonic() + DISK_WAIT_SECONDS
            while shutil.disk_usage(folder).free < MIN_FREE_BYTES:
                game.check_stop()
                managed.check_stall()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RouteRepairError("等待 5 分钟后磁盘空间仍不足，已停止写入。", "files", material_id)
                game.stopped.wait(min(8, remaining))
            game.guard()
            frame = recovery.observe(at_start, ARRIVAL_TITLE_TIMEOUT)
            if frame is None:
                raise RecoverableRouteStop("磁盘空间恢复后未确认营火起点。")
        if managed is not None:
            managed.before_round()
        round_dir = folder / f"round_{number:06d}"
        if managed is not None:
            round_dir.mkdir()
        log(f"第 {number} 轮 · 核对开局")
        if respawn is not None:
            try:
                frame = respawn.wait_for_setup(recovery, auto_loadout, log)
            except GameFocusLost:
                respawn = None
                game.recover_focus(log)
                frame = None
        try:
            restore_material_start(game, anchor, frame, cv, routine, vision=vision,
                                   auto_loadout=auto_loadout, landing=respawn or landing)
        except WeaponUnavailable:
            # The bounded equipment search has already retried unchanged slots.
            raise
        except (RecoverableRouteStop, GameFocusLost) as exc:
            if recover_position is None:
                raise
            if isinstance(exc, (GameFocusLost, GameWindowUnavailable)):
                respawn = None
            if isinstance(exc, GameFocusLost):
                game.recover_focus(log)
            log(f"开局配装中断，重新取画面后重试 · {exc}")
            frame = recovery.observe(at_start, 6)
            if frame is None:
                raise RecoverableRouteStop("重试前未确认开局画面。") from exc
            restore_material_start(game, anchor, frame, cv, routine, vision=vision,
                                   auto_loadout=auto_loadout, landing=respawn or landing)
        if managed is not None:
            managed.before_round()
        if coin is not None:
            coin_ready = at_start if landing is not None else field_ready
            try:
                recovery.use_coin(coin, at_start=coin_ready, log_evidence=log, optional=True,
                                  coin_status=coin_status)
            except GameFocusLost:
                game.recover_focus(log)
                raise RecoverableRouteStop("使用硬币期间失焦，重新定位后继续。")
            except RecoverableRouteStop as exc:
                recovery.skip_coin = True
                log(f"本次到访停用硬币，重新核对残骸 · {exc}")
                frame = recovery.observe(coin_ready, 6)
                if frame is None:
                    raise
                recovery.select_slot(frame, "快捷道具", "down", QUICK_ITEM_SWITCH_LIMIT,
                                     coin_ready, can_return, target="螺旋剑残骸")
        game.guard()
        # Item animation, a long review or a focus change can invalidate a
        # previously correct arrival. Check again before creating a receipt.
        if landing is not None and recovery.observe(sample_balance(at_start, before), ARRIVAL_TITLE_TIMEOUT,
                                                    stable=2) is None:
            raise RecoverableRouteStop("开打前未确认目标营火，取消本轮并重新定位。")
        if managed is not None:
            retried = managed.begin(round_dir)
            if retried is True and recovery.observe(at_start, ARRIVAL_TITLE_TIMEOUT, stable=2) is None:
                raise RecoverableRouteStop("写入进度后起点画面已变化，取消本轮并重新定位。")
        # Neither combat nor the next return/death may inherit a previous spawn.
        respawn = None
        interruption = None
        repositioned = None
        died = False
        try:
            try:
                play_replay(game, combat, round_dir if managed is not None else None, vision, checks, log,
                            death_check=recovery.dead, checks_label="加载后",
                            shift_budget_ns=FARM_REPLAY_SHIFT_NS, sync_time=True, demo=managed is None)
            except ReplayTimingExceeded as exc:
                interruption = exc
                log(f"第 {number} 轮 · {exc}，尝试回火")
            except ReplayFocusLost as exc:
                interruption = exc
                log(f"第 {number} 轮 · 魂3失去焦点，已结束本轮回放并松开键鼠")
                game.recover_focus(log)
                log("已确认魂3回到前台，检查本轮能否回火")
            except RoundInterrupted as exc:
                if exc.died:
                    raise
                interruption = exc
                log(f"第 {number} 轮 · {exc} 尝试回火")
            return_to_bonfire(round_dir, interruption)
            if finish_return() is None:
                raise RecoverableRouteStop("未确认回火加载及画面恢复，请查看本轮记录。")
            complete = interruption is None
            if interruption is not None:
                log(f"第 {number} 轮 · 回放中断后已确认回火")
        except RoundInterrupted as exc:
            if not exc.died:
                raise
            complete = False
            died = True
            log(f"第 {number} 轮 · 已确认死亡，等待复活", getattr(exc, "death_frame", None))
            frame = recovery.observe(at_start, RETURN_TIMEOUT)
            if frame is None:
                if recover_position is None:
                    raise RecoverableRouteStop("死亡后未确认回到录制起点，请核对最后休息的营火与复活站位。")
                log("复活后未确认原起点，尝试回祭祀场重新进入路线")
                repositioned = recover_position()
            else:
                log("已确认复活并回到录制起点", frame)
                if managed is not None and landing is not None:
                    respawn = _RespawnLanding(frame, landing, cv)
        except GameFocusTimeout:
            # The campaign waits for a manual return. Do not start another series
            # of activation requests by observing frames while still unfocused.
            raise
        except (RecoverableRouteStop, GameFocusLost) as exc:
            if recover_position is None:
                raise
            if isinstance(exc, GameFocusLost):
                game.recover_focus(log)
            log(f"本轮回火中断，尝试恢复起点后结算 · {exc}")
            repositioned = recovery.observe(at_start, 2.0)
            if repositioned is None:
                repositioned = recover_position()
            complete = False
        if managed is None:
            # A completed input timeline can still miss every enemy. Only an
            # unambiguous unchanged balance is a retry signal. Never award kills
            # for growth (it might be a bloodstain) or infer failure from no drop.
            if (complete and len(before) == len(after) == 2 and before[0] is not None
                    and before[0] == before[1] == after[0] == after[1] < 999_999_999):
                log("演示开打前和回火后魂量相同，本轮未确认有效战斗。")
                return False
            return complete
        done = managed.finish(round_dir, vision, complete, died=died)
        if complete:
            log(f"第 {number} 轮 · 已确认回火")
        if done:
            return
        # Settlement can take several seconds. Only a fresh arrival from travel
        # can be reused; at the same bonfire, observe the current screen again.
        frame = repositioned if repositioned is not None else managed.between_rounds(number)
        if frame is not None:
            respawn = None
