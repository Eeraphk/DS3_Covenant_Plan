"""Calibrate Chinese HUD samples and review a replay before committing a round."""

from dataclasses import dataclass, replace
import json

from capture import atomic_json
from concord_route import GEOMETRY, RecoverableRouteStop, RouteStop
from replay_route import MAX_LOOT_ROWS, NS, pickup_rows
from soul_awards import (
    PAD, SOUL_BOX, CompactAwards, MixedAward, SoulHUD, WalletGrowth, confirmed_awards, retrieval_banner,
)


NAME_BOX = (747, 818, 1060, 855)
ICON_BOX = (616, 800, 732, 874)
NUMBER_BOX = (1244, 819, 1306, 855)
# Stroke mask for the +2500 silver knight award seen in the Anor Londo replay.
# The manually captured Concord sample can show a different award, such as +3750.
CONCORD_AWARD_2500 = bytes.fromhex(
    "0000000000000000000000000000000000000000000000000000000000000000000000000000"
    "00000000000fc03fc07e01f0000e180ff030c0e00003030600181830000080c1800406180000"
    "0030400300c60000000c1000c0318000000705f0300c4000000381ce0c0310000001c040c300"
    "cc003000e00010c033000c00600006300c403ff03000018c031000c01800006300c600300c00"
    "2018c031800c02010c04181860000080438306060c00007ff06180c30180"
)


def crop(frame, box, slot=0):
    left, top, right, bottom = box
    offset = slot * 120
    return frame[top - offset:bottom - offset, left:right]


def load_png(path, cv, np):
    try:
        return cv.imdecode(np.fromfile(path, dtype=np.uint8), cv.IMREAD_COLOR)
    except (OSError, ValueError, cv.error):
        return None


def write_png(path, frame, cv):
    ok, data = cv.imencode(".png", frame)
    if not ok:
        raise RouteStop("无法保存识别截图。")
    data.tofile(str(path))


def save_recovery_pickup(folder, frames, cv):
    stamps = []
    for index, (stamp_ns, frame) in enumerate(frames, 1):
        write_png(folder / f"return_pickup_{index}.png", frame, cv)
        stamps.append(stamp_ns)
    atomic_json(folder / "return_pickup.json", stamps)


def glyph(image, cv):
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    return cv.inRange(gray, 155, 255)


def digits(image, cv, np):
    return digit_parts(glyph(image, cv), cv)


def readable_other_row(name, amount, cv, np):
    # Keep non-target rows in the list as well. Dropping a dim quantity
    # shifts the slot indexes used to deduplicate a scrolling pickup stack.
    if cv.countNonZero(glyph(name, cv)) >= 40 and digits(amount, cv, np):
        return True
    gray = cv.cvtColor(amount, cv.COLOR_BGR2GRAY)
    levels = quantity_levels(gray, np)
    if not levels:
        return False
    level = levels[1]
    return (cv.countNonZero(cv.inRange(cv.cvtColor(name, cv.COLOR_BGR2GRAY), level, 255)) >= 40
            and bool(digit_parts(cv.inRange(gray, level, 255), cv)))


def quantity_levels(gray, np):
    # Ignore lone highlights and allow a lifted black point. Require enough
    # contrast for a real stroke before trying more than the SDR threshold.
    values = gray.ravel()
    if values.size < 8:
        return ()
    floor = int(np.median(values))
    peak = int(np.partition(values, -8)[-8])
    if floor > 55 or peak - floor < 100:
        return ()
    return tuple(round(floor + share * (peak - floor))
                 for share in (.55, .60, .65, .70, .75, .80))


def digit_parts(mask, cv):
    count, _, stats, _ = cv.connectedComponentsWithStats(mask)
    parts = sorted((x, y, width, height) for x, y, width, height, area in stats[1:count]
                   if 8 <= height <= 28 and 2 <= width <= 21 and area >= 8)
    if not parts or len(parts) > 3:
        return ()
    return tuple(cv.resize(mask[y:y + h, x:x + w], (16, 24), interpolation=cv.INTER_NEAREST)
                 for x, y, w, h in parts)


@dataclass
class RoundEvidence:
    units: int
    observed_kills: int
    kills: int
    drops: int
    uncertain: bool
    screenshots: tuple
    soul_growth: bool = False

    @property
    def has_kill(self):
        return self.observed_kills > 0 or self.soul_growth or self.drops > 0


class UnreadableRoundEvidence(RecoverableRouteStop):
    pass


class MissingReferenceKills(RouteStop):
    """A readable battle movie may lack legible soul evidence."""


class FarmSamples:
    def __init__(self, path, cv, np):
        self.path, self.cv, self.np = path, cv, np

    def metadata(self):
        try:
            data = json.loads((self.path / "samples.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if (not isinstance(data, dict) or type(data.get("kill_samples", 0)) is not int
                or not 0 <= data.get("kill_samples", 0) <= 20):
            raise RouteStop("无法读取识别样本配置。")
        return data

    def add(self, expected, image_path, *, slot=1, quantity=1):
        image = load_png(image_path, self.cv, self.np)
        if image is None or image.shape[:2] != (GEOMETRY[1], GEOMETRY[0]):
            raise RouteStop("请选择 1920×1080 未裁剪的游戏 PNG 截图。")
        data = self.metadata()
        self.path.mkdir(parents=True, exist_ok=True)
        if expected == "pickup":
            if (type(slot) is not int or type(quantity) is not int
                    or not 1 <= slot <= pickup_rows(image, self.cv) or not 1 <= quantity <= 999):
                raise RouteStop("请检查目标道具所在行和显示数量。行号从底部往上数。")
            slot -= 1
            parts = digits(crop(image, NUMBER_BOX, slot), self.cv, self.np)
            if len(parts) != len(str(quantity)):
                raise RouteStop("截图中的数字未读清，请选一张完整、清晰的拾取画面。")
            write_png(self.path / "name.png", crop(image, NAME_BOX, slot), self.cv)
            write_png(self.path / "icon.png", crop(image, ICON_BOX, slot), self.cv)
            for label, part in zip(str(quantity), parts):
                write_png(self.path / f"digit-{label}.png", self.cv.cvtColor(part, self.cv.COLOR_GRAY2BGR), self.cv)
            data["pickup"] = True
        else:
            if retrieval_banner(image, self.cv):
                raise RouteStop("画面中正在取回遗失的灵魂，请改用单独击杀敌人时的截图。")
            if self.cv.countNonZero(glyph(crop(image, SOUL_BOX), self.cv)) < 12:
                raise RouteStop("请选择一张右下角清楚显示本次击杀入魂提示的截图。")
            count = data.get("kill_samples", 0)
            if count == 20:
                raise RouteStop("已保存 20 张击杀截图。可在「高级设置」恢复默认击杀样本后再添加，旧样本会自动备份。")
            write_png(self.path / f"kill-{count}.png", crop(image, SOUL_BOX), self.cv)
            data["kill_samples"] = count + 1
        atomic_json(self.path / "samples.json", data)

    def load(self, *, material_id=None):
        data = self.metadata()
        name = load_png(self.path / "name.png", self.cv, self.np)
        icon = load_png(self.path / "icon.png", self.cv, self.np)
        quantities = {}
        for path in sorted(self.path.parent.glob("*/digit-?.png")):
            label = path.stem[-1]
            if label not in "0123456789":
                continue
            part = load_png(path, self.cv, self.np)
            if part is not None and part.shape[:2] == (24, 16):
                quantities.setdefault(label, []).append(self.cv.cvtColor(part, self.cv.COLOR_BGR2GRAY))
        souls = [load_png(self.path / f"kill-{i}.png", self.cv, self.np)
                 for i in range(data.get("kill_samples", 0))]
        # Old amount-specific samples are optional hints for dim captures.
        expected = (SOUL_BOX[3] - SOUL_BOX[1], SOUL_BOX[2] - SOUL_BOX[0])
        souls = [image for image in souls if image is not None and image.shape[:2] == expected]
        if name is None or icon is None or not quantities:
            raise RouteStop("需补目标拾取截图，请确保物品名、图标和数量清晰。")
        for image, box in [(name, NAME_BOX), (icon, ICON_BOX)]:
            if image.shape[:2] != (box[3] - box[1], box[2] - box[0]):
                raise RouteStop("识别模板尺寸有误，请重新导入原始 PNG。")
        reader = EvidenceReader(self.cv, self.np, name, icon, quantities, souls)
        if material_id == "concord":
            height, width = 22, 66
            strokes = self.np.unpackbits(self.np.frombuffer(CONCORD_AWARD_2500, dtype=self.np.uint8),
                                         count=height * width)
            reader.souls.append(strokes.reshape(height, width) * 255)
        return reader


class EvidenceReader:
    def __init__(self, cv, np, name, icon, quantities, souls):
        self.cv, self.np = cv, np
        self.ink_kernel = np.ones((3, 3), np.uint8)
        self.name = self.ink(name)[4:-5, 3:-3]
        self.icon = cv.cvtColor(icon, cv.COLOR_BGR2GRAY)[4:-5, 3:-3]
        self.quantities = {label: [self.pad_digit(model, 2) for model in models]
                           for label, models in quantities.items()}
        self.souls = [self.ink(image)[6:36, 7:88] for image in souls]
        self.soul_hud = SoulHUD(cv, np)
        self.expected_kills = None

    def ink(self, image):
        gray = self.cv.cvtColor(image, self.cv.COLOR_BGR2GRAY)
        return self.cv.morphologyEx(gray, self.cv.MORPH_TOPHAT, self.ink_kernel)

    def best_match(self, model, sample):
        if model.min() == model.max():
            return 0.0
        scores = self.cv.matchTemplate(sample, model, self.cv.TM_CCOEFF_NORMED)
        return self.cv.minMaxLoc(scores)[1]

    def pad_digit(self, glyph, margin):
        # A thresholded narrow “1” can fill its entire bounding box. Keep the background in the match.
        return self.cv.copyMakeBorder(glyph, margin, margin, margin, margin, self.cv.BORDER_CONSTANT)

    def match_digits(self, parts):
        output = []
        for part in parts:
            window = self.pad_digit(part, 4)
            scores = sorted(((max(self.best_match(model, window) for model in models), label)
                             for label, models in self.quantities.items()), reverse=True)
            if scores[0][0] < .84 or (len(scores) > 1 and scores[0][0] - scores[1][0] < .055):
                return None
            output.append(scores[0][1])
        return int("".join(output)) if output and output[0] != "0" else None

    def read_number(self, image):
        gray = self.cv.cvtColor(image, self.cv.COLOR_BGR2GRAY)
        # Keep the original models and confidence/margin tests. Try local
        # contrast only inside the quantity box of an identified pickup.
        parts = digit_parts(self.cv.inRange(gray, 155, 255), self.cv)
        number = self.match_digits(parts)
        if number is not None:
            return number
        levels = quantity_levels(gray, self.np)
        if not levels:
            return None
        # Clipping bright strokes at 255 changes the useful threshold. A
        # candidate needs support at two distinct levels and an unambiguous
        # digit count. In particular never drop an unreadable leading digit.
        matches = []
        sizes = {len(parts)} if parts else set()
        for level in levels:
            trial = digit_parts(self.cv.inRange(gray, level, 255), self.cv)
            if trial:
                sizes.add(len(trial))
            if len(sizes) > 1:
                return None
            candidate = self.match_digits(trial)
            if candidate is not None:
                matches.append(candidate)
        return matches[0] if len(matches) >= 2 and len(set(matches)) == 1 else None

    def sees_award(self, frame):
        ink = self.soul_hud.strokes(frame)
        location = self.soul_hud.award(ink)
        if location:
            return location
        # Old per-route samples still help in dim scenery. A retrieval veto
        # applies equally to these matches, even if the exact amount is familiar.
        soul = ink[3:39, PAD + 1:PAD + 91]
        return any(self.best_match(model, soul) >= .57 for model in self.souls)

    def kill_events(self, frames, *, wallet=None):
        return confirmed_awards(frames, self.sees_award, self.soul_hud, wallet=wallet)

    def calibrate_kills(self, frames, guard):
        observed = 0
        wallet = WalletGrowth()
        if isinstance(frames, CompactAwards):
            wallet.confirmed = frames.soul_growth
            events = confirmed_awards(enumerate(frames), self.sees_award, self.soul_hud,
                                      known_retrievals=frames.retrievals)
        else:
            events = self.kill_events(enumerate(frames), wallet=wallet)
        for _, _, killed in events:
            guard()
            observed += int(bool(killed))
        self.expected_kills = observed or None
        if not observed and not wallet.confirmed:
            raise MissingReferenceKills("战斗参考录像未识别到击杀，请核对右下角的入魂提示和总魂量是否清晰。")
        return self.expected_kills

    def pickup_crop_score(self, before_frame, frame, box, old_slot, new_slot, transform):
        old = transform(crop(before_frame, box, old_slot))[4:-4, 4:-4]
        new = transform(crop(frame, box, new_slot))
        return self.best_match(old, new)

    def same_pickup_item(self, before_frame, frame, old_slot, new_slot):
        def gray(image):
            return self.cv.cvtColor(image, self.cv.COLOR_BGR2GRAY)

        return (self.pickup_crop_score(before_frame, frame, NAME_BOX, old_slot, new_slot, self.ink) >= .90
                and self.pickup_crop_score(before_frame, frame, ICON_BOX, old_slot, new_slot, gray) >= .85)

    def recover_scrolled_pickups(self, before_frame, before, frame, rows):
        # New loot enters at the bottom. The preceding rows retain their order and
        # the oldest rows can slide off the top when the list reaches capacity.
        added = len(rows) - len(before)
        if (added < 0 or len(before) != pickup_rows(before_frame, self.cv)
                or len(rows) != pickup_rows(frame, self.cv)):
            return rows
        offsets = (added,) if len(rows) < MAX_LOOT_ROWS else range(max(1, added), len(rows) - 1)

        recovered = None
        for offset in offsets:
            if offset < 1 or len(rows) - offset < 2:
                continue
            overlap = tuple(zip(before, rows[offset:]))
            if (not any(old and new is None for old, new in overlap)
                    or any(new is not None and old != new for old, new in overlap)):
                continue
            if not all(self.same_pickup_item(before_frame, frame, slot, slot + offset)
                       for slot in range(len(overlap))):
                continue
            if recovered is not None:
                return rows
            recovered = rows[:offset] + tuple(
                old if old and new is None and self.pickup_crop_score(
                    before_frame, frame, NUMBER_BOX, slot, slot + offset, self.ink) >= .92 else new
                for slot, (old, new) in enumerate(overlap)
            )
        return rows if recovered is None else recovered

    def retains_pickup_stack(self, before_frame, before, frame, rows):
        # In capture order the bottom rows come first. Require a companion item
        # to distinguish retained rows from a fresh pickup of the same material.
        size = len(before)
        return (2 <= size < len(rows) and 0 in before and rows[:size] == before and not any(rows[size:])
                and size == pickup_rows(before_frame, self.cv) and len(rows) == pickup_rows(frame, self.cv)
                and all(self.same_pickup_item(before_frame, frame, slot, slot)
                        and self.pickup_crop_score(before_frame, frame, NUMBER_BOX, slot, slot, self.ink) >= .92
                        for slot in range(size)))

    def scan(self, frames, vision, complete):
        kills, pickups, evidence = [], [], []
        previous, stable = None, 0
        stack_since = None
        best = 0
        last_popup = None
        last_popup_frame = None
        popup_visible = False
        uncertain_pickups = []
        unresolved = set()
        searched = set()
        corpse_candidates = set()
        corpse_since = None
        was_corpse = False
        wallet = WalletGrowth()
        for stamp, frame, killed in self.kill_events(frames, wallet=wallet):
            if killed:
                kills.append(killed.stamp if isinstance(killed, MixedAward) else stamp)
            rows = tuple(self.pickup(frame))
            if rows and vision.sees(frame, "return_dialog"):
                rows = ()
            corpse = bool(kills) and vision.sees(frame, "corpse")
            if corpse and not was_corpse:
                unresolved.update(corpse_candidates)
                corpse_candidates = {i for i, kill in enumerate(kills) if stamp - kill <= 12 and i not in searched}
                if not corpse_candidates:
                    corpse_candidates.add(len(kills) - 1)
                corpse_since = stamp
            elif corpse_since is not None and killed and corpse:
                # The search prompt can precede the soul award by a frame.
                corpse_candidates.difference_update(searched)
                corpse_candidates.add(len(kills) - 1)
            was_corpse = corpse
            stable = stable + 1 if rows == previous else 1
            if stable == 1:
                stack_since = stamp
            previous = rows
            if stable != 2:
                continue
            if not rows:
                popup_visible = False
                continue
            if popup_visible and None not in last_popup and None in rows:
                rows = self.recover_scrolled_pickups(last_popup_frame, last_popup, frame, rows)
            # A new, readable pickup stack resolves the most recent search prompt.
            # An old popup still on screen at the next corpse is not new evidence.
            if corpse_since is not None and corpse_since <= stack_since <= corpse_since + 12 and None not in rows:
                if len(corpse_candidates) == 1:
                    searched.update(corpse_candidates)
                corpse_candidates.clear()
                corpse_since = None
            total = sum(n or 0 for n in rows)
            unclear = None in rows
            if unclear:
                uncertain_pickups.append((stamp, searched.copy()))
                if len(evidence) < 16:
                    evidence.append(frame)
            if total > best:
                pickups.append(stamp)
                best = total
                if not unclear and len(evidence) < 16:
                    evidence.append(frame)
            elif not unclear and total and not popup_visible and pickups and any(k > pickups[-1] for k in kills):
                if not self.retains_pickup_stack(last_popup_frame, last_popup, frame, rows):
                    uncertain_pickups.append((stamp, searched.copy()))
                    if len(evidence) < 16:
                        evidence.append(frame)
            if total:
                last_popup = rows
                last_popup_frame = frame
            popup_visible = bool(total)
        known_drops = set()

        def possible_sources(stamp):
            return {i for i, kill in enumerate(kills) if 0 <= stamp - kill <= 12}

        for stamp in pickups:
            candidates = possible_sources(stamp) - known_drops
            if len(candidates) == 1:
                known_drops.update(candidates)
            else:
                unresolved.update(candidates or range(len(kills)))
        for stamp, already_searched in uncertain_pickups:
            candidates = possible_sources(stamp)
            unresolved.update((candidates - already_searched) or candidates or range(len(kills)))
        drops = len(known_drops)
        unresolved.update(corpse_candidates)
        if complete and len(kills) == self.expected_kills:
            resolved = len(kills) - len(unresolved - known_drops)
        else:
            resolved = drops
        if best and not drops:
            # A confirmed pickup proves at least one successful kill even if its source is ambiguous.
            drops = 1
            resolved += 1
        return RoundEvidence(best, len(kills), resolved, drops, bool(uncertain_pickups), tuple(evidence),
                             soul_growth=not kills and wallet.confirmed)

    def pickup(self, frame):
        for slot in range(pickup_rows(frame, self.cv)):
            name = self.ink(crop(frame, NAME_BOX, slot))
            icon = self.cv.cvtColor(crop(frame, ICON_BOX, slot), self.cv.COLOR_BGR2GRAY)
            name_score, icon_score = self.best_match(self.name, name), self.best_match(self.icon, icon)
            if name_score >= .86 and icon_score >= .70:
                yield self.read_number(crop(frame, NUMBER_BOX, slot))
            elif name_score >= .73 or icon_score >= .81:
                yield None
            elif readable_other_row(crop(frame, NAME_BOX, slot), crop(frame, NUMBER_BOX, slot),
                                    self.cv, self.np):
                yield 0  # A readable row for a different item.

    def review(self, folder, vision, complete, guard, *, allow_partial=False):
        stream = self.cv.VideoCapture(str(folder / "replay.avi"))
        recovery_pickups = []
        partial = False

        def frames():
            nonlocal partial
            try:
                yield from read_frames()
            except (FileNotFoundError, UnreadableRoundEvidence, ValueError, KeyError, TypeError) as exc:
                if not allow_partial:
                    raise UnreadableRoundEvidence("本轮录像无法完整回读。") from exc
                partial = True

        def read_frames():
            last_stamp = None
            with (folder / "frames.jsonl").open(encoding="utf-8") as rows:
                for line in rows:
                    guard()
                    stamp = json.loads(line)["t_ns"]
                    if type(stamp) is not int or (last_stamp is not None and stamp <= last_stamp):
                        raise UnreadableRoundEvidence("本轮录像的时间记录不完整。")
                    ok, frame = stream.read()
                    if not ok:
                        raise UnreadableRoundEvidence("本轮录像无法完整回读。")
                    last_stamp = stamp
                    yield last_stamp / NS, frame
            if last_stamp is None:
                raise UnreadableRoundEvidence("本轮未保存录像帧。")
            pickup = folder / "return_pickup.json"
            if pickup.is_file():
                stamps = json.loads(pickup.read_text(encoding="utf-8"))
                if (last_stamp is None or not isinstance(stamps, list) or len(stamps) != 2
                        or any(type(stamp) is not int for stamp in stamps)
                        or not last_stamp < stamps[0] < stamps[1]):
                    raise UnreadableRoundEvidence("回火拾取截图时间有误。")
                for index, stamp in enumerate(stamps, 1):
                    guard()
                    frame = load_png(folder / f"return_pickup_{index}.png", self.cv, self.np)
                    if frame is None or frame.shape[:2] != (GEOMETRY[1], GEOMETRY[0]):
                        raise UnreadableRoundEvidence("回火拾取截图无法回读。")
                    recovery_pickups.append((frame, pickup_rows(frame, self.cv), tuple(self.pickup(frame))))
                for stamp, (frame, _, _) in zip(stamps, recovery_pickups):
                    yield stamp / NS, frame

        try:
            result = self.scan(frames(), vision, complete)
        finally:
            stream.release()
        if len(recovery_pickups) == 2:
            (_, first_count, first), (frame, second_count, second) = recovery_pickups
            if not (first_count == second_count == len(first) and first and first == second
                    and None not in second):
                return replace(result, uncertain=True, screenshots=(*result.screenshots, frame))
        return replace(result, uncertain=True) if partial else result
