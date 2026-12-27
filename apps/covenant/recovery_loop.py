"""Bounded recovery and repeat playback for the recorded Anor Londo route."""

from dataclasses import dataclass
from itertools import count
import shutil
import time

from capture import MIN_FREE_BYTES, atomic_json
from game_frames import observe_frames
from concord_route import GEOMETRY, QUICK_ITEM_SWITCH_LIMIT, RecoverableRouteStop, RouteStop
from replay_route import (
    ReturnMenuMissing, RoundInterrupted, START_REGIONS, SCENE_REGIONS, image_score, load_replay_reference,
    pickup_popup, play_replay, region_score, review_loot, start_scores,
)
from travel_route import FARM_ROUNDS_PER_VISIT, load_roundtrip, travel_roundtrip


RETURN_TIMEOUT = 45
SLOT_SETTLE_SECONDS = .45
SPELL_RETURN_LIMIT = 2  # Allow one repeated starting icon before concluding a cycle.
SLOTS = (
    ("左手装备", "arrow_left", 3),
    ("右手装备", "arrow_right", 3),
    ("法术", "up", 14),
    ("快捷道具", "down", QUICK_ITEM_SWITCH_LIMIT),
)
COIN_ICON = (235, 853, 323, 945)
COIN_NAME = (229, 995, 327, 1019)
COIN_RECOVERY_SECONDS = 4.0
MAX_UNCONFIRMED_COIN_VISITS = 2
# Dim single zero from the 1920x1080 quick-item HUD.
COIN_ZERO_MASK = bytes.fromhex(
    "00000000000000082040410088022008802200c803200c80320088022008402101020800000000000000"
)


class SlotNotConfirmed(RecoverableRouteStop):
    pass


@dataclass
class CoinStatus:
    """One job's search budget. An unreadable bar never establishes a zero."""
    depleted: bool = False
    unconfirmed_visits: int = 0

    @property
    def skip_search(self):
        return self.depleted or self.unconfirmed_visits >= MAX_UNCONFIRMED_COIN_VISITS


def death_banner(frame, np):
    # Blood effects can fill the same area as the banner while the player is alive.
    if health_visible(frame, np):
        return False
    # The red YOU DIED lettering spans the center even as it fades in and out.
    blue, green, red = np.moveaxis(frame[470:625, 590:1330], 2, 0).astype(np.int16)
    ink = (red > 22) & (5 * red > 9 * green + 25) & (5 * red > 9 * blue + 25)
    rows = ink.sum(axis=1)
    return bool(rows.max() > 210 and (rows > 60).sum() > 35 and
                sum(block.sum() > 150 for block in np.array_split(ink, 8, axis=1)) >= 6)


def health_visible(frame, np):
    blue, green, red = np.moveaxis(frame[76:80, 196:220], 2, 0).astype(np.int16)
    return bool(((red > 60) & (red > green + 22) & (red > blue + 22)).sum() >= 24)


def select_return_destination(game, vision, frame, observe, log, *, firelink=False):
    target, other = vision.last_bonfire, vision.firelink_bonfire
    key, label = "down", "最后休息的营火"
    if firelink:
        target, other = other, target
        key, label = "up", "祭祀场的营火"

    for attempt in range(3):
        if target(frame):
            return frame
        if not other(frame):
            frame = observe(lambda image: target(image) or other(image), 1.2)
            if frame is None:
                break
            if target(frame):
                return frame
        if attempt:
            log(f"返程菜单仍在原选项，重新选择{label}（第 {attempt} 次重试）")
        game.tap(key)
        selected = observe(target, 1.2)
        if selected is not None:
            return selected
        frame = game.frame()
    if frame is not None and target(frame):
        return frame
    raise RecoverableRouteStop(f"未确认选中{label}。")


class Recovery:
    def __init__(self, game, anchor, vision, log):
        self.game, self.anchor, self.vision, self.log = game, anchor, vision, log
        self.skip_coin = False

    def observe(self, predicate, seconds, stable=3, *, interval=.11):
        return observe_frames(self.game, predicate, seconds, stable, interval)

    def dead(self, frame):
        return death_banner(frame, self.vision.np)

    def start_screen(self, frame):
        return (health_visible(frame, self.vision.np)
                and all(region_score(self.anchor, frame, box, (128, 96), self.vision.cv) >= .85
                        for box in SCENE_REGIONS)
                and not self.vision.bonfire_menu(frame) and not self.vision.sees(frame, "return_dialog"))

    def safe_field(self, frame):
        return (health_visible(frame, self.vision.np) and self.vision.field_hud(frame)
                and not self.vision.bonfire_menu(frame) and not self.dead(frame))

    def wait_start(self, reason):
        self.log(reason)
        frame = self.observe(self.start_screen, RETURN_TIMEOUT)
        if frame is None:
            raise RouteStop("等待超时，未确认回到亚诺尔隆德及录制起点")
        self.log("已确认亚诺尔隆德起点和镜头", frame)
        return frame

    def select_slot(self, frame, name, key, limit, allowed, matches, *, target=None, same_icon=None,
                    stop_on_return=False):
        def same_as(previous, image):
            if same_icon is not None:
                return same_icon(previous, image)
            return region_score(previous, image, START_REGIONS[name], (48, 64), self.vision.cv) >= .94

        def advance():
            self.game.tap(key)
            if name == "法术" or (same_icon is not None and name in ("左手装备", "右手装备")):
                # Do not step past an icon while it slides in or mistake
                # the intervening dark animation for an empty weapon slot.
                self.game.wait(SLOT_SETTLE_SECONDS)

        initial, returns = frame, 0
        for switched in range(limit + 1):
            if not allowed(frame):
                raise SlotNotConfirmed(f"恢复{name}前未确认可操作画面")
            if matches(frame):
                return frame
            if stop_on_return and switched and same_as(initial, frame):
                break
            if name == "法术" and switched and same_as(initial, frame):
                returns += 1
                if returns >= SPELL_RETURN_LIMIT:
                    break
            if switched == limit:
                break
            previous = frame
            ambiguous = False

            def changed(image):
                nonlocal ambiguous
                if not allowed(image):
                    ambiguous = True
                    return False
                moved = matches(image) or not same_as(previous, image)
                ambiguous |= moved
                return moved

            advance()
            frame = self.observe(changed, 1.0, stable=2)
            if frame is None and not ambiguous:
                # Wait for a delayed update before cycling again. Only retry
                # from the prior, unchanged slot. Never repeat an item use.
                still = self.observe(lambda live: not changed(live) and not ambiguous, .65)
                if still is not None and not ambiguous:
                    self.log(f"{name}未变化，确认原槽位后补按一次方向键")
                    advance()
                frame = self.observe(changed, 1.0, stable=2)
            if frame is None:
                raise SlotNotConfirmed(f"未确认{name}发生切换，请核对方向键键位和已预装槽位")
            self.log(f"{name}切换第 {switched + 1} 次", frame)
        if name == "法术":
            raise SlotNotConfirmed("未找到录像开局的法术。请在营火记忆对应法术，默认路线使用隐形身躯。")
        raise SlotNotConfirmed(f"已检查预装槽位，未识别到{target or f'录制时的{name}'}")

    def restore_loadout(self, frame, *, require_return_item=True):
        self.log("核对起点配装")
        for name, key, limit in SLOTS:
            def matches(image):
                return region_score(self.anchor, image, START_REGIONS[name], (48, 64), self.vision.cv) >= .82
            frame = self.select_slot(frame, name, key, limit, self.start_screen, matches)

        def ready(image):
            if not self.start_screen(image):
                return False
            _, items = start_scores(self.anchor, image, self.vision.cv)
            return min(items.values()) >= .82 and (
                not require_return_item or self.vision.sees(image, "return_item")
            )

        frame = self.observe(ready, 2.5)
        if frame is None:
            raise RouteStop("复核时未确认录制配装")
        quick_item = "螺旋剑残骸" if require_return_item else "快捷道具"
        self.log(f"已确认起点、武器、法术和{quick_item}", frame)
        return frame

    def interrupted(self, failure):
        if failure.died:
            return self.wait_start("已确认死亡，等复活回到起点")

        state = previous = None
        consecutive = 0
        deadline = time.monotonic() + RETURN_TIMEOUT
        while time.monotonic() < deadline:
            frame = self.game.frame()
            if self.start_screen(frame):
                state = "start"
            elif self.dead(frame):
                state = "dead"
            elif self.vision.sees(frame, "return_dialog"):
                state = "menu"
            elif self.safe_field(frame):
                state = "field"
            else:
                state = None
            consecutive = consecutive + 1 if state == previous else 1
            if state and consecutive >= (9 if state == "field" else 3):
                break
            previous = state
            self.game.wait(.11)
        else:
            raise RouteStop("回放中断后未确认复活、返程菜单或可回火画面")

        if state == "start":
            return frame
        if state == "dead":
            return self.wait_start("已确认死亡，等复活回到起点")
        if state == "field":
            frame = self.game.frame()
            if self.safe_field(frame) and pickup_popup(frame, self.vision):
                self.log("拾取弹窗仍在，按 E 确认后再回火", frame)
                self.game.tap("e")
                frame = self.observe(lambda image: self.return_field(image)
                                     or self.vision.sees(image, "return_dialog"), 2.0)
                if frame is None:
                    raise RouteStop("拾取弹窗仍未关闭或画面发生变化，已停止回火")
        if state == "field" and not self.vision.sees(frame, "return_dialog"):
            self.log("角色仍在场景中，尝试用螺旋剑残骸回火", frame)
            try:
                self.select_slot(frame, "快捷道具", "down", QUICK_ITEM_SWITCH_LIMIT, self.return_field,
                                 lambda image: self.vision.sees(image, "return_item"))
            except SlotNotConfirmed:
                if self.safe_field(self.game.frame()):
                    raise
                return self.wait_start("切换期间离开可操作画面，等待确认复活")
            latest = self.game.frame()
            if not (self.return_field(latest) and self.vision.sees(latest, "return_item")):
                return self.wait_start("使用残骸前画面发生变化，等待确认复活")
            self.game.tap("r")
            frame = self.observe(lambda image: self.vision.sees(image, "return_dialog"), 3.0)
            if frame is None:
                return self.wait_start("未见返程菜单，等待确认是否复活或回火")
        if not self.vision.last_bonfire(frame):
            if not self.vision.sees(self.game.frame(), "return_dialog"):
                return self.wait_start("返程菜单已消失，等待确认复活或回火")
            self.game.tap("down")
        frame = self.observe(self.vision.last_bonfire, 2.0)
        if frame is None or not self.vision.last_bonfire(self.game.frame()):
            return self.wait_start("未确认返程选项，等待确认复活或回火")
        self.log("确认最后休息的营火处高亮", frame)
        self.game.tap("e")
        return self.wait_start("已发出回火确认，等待加载和起点画面")

    def return_field(self, frame):
        return self.safe_field(frame) and not pickup_popup(frame, self.vision)

    def coin_matches(self, reference, frame):
        cv = self.vision.cv
        icon = region_score(reference, frame, COIN_ICON, (70, 72), cv)
        if icon < .75:
            return False
        left, top, right, bottom = COIN_NAME
        kernel = cv.getStructuringElement(cv.MORPH_RECT, (3, 3))

        def name_strokes(image):
            gray = cv.cvtColor(image[top:bottom, left:right], cv.COLOR_BGR2GRAY)
            return cv.morphologyEx(gray, cv.MORPH_TOPHAT, kernel)

        # Match the bright strokes of the four-character name through the translucent HUD.
        name = image_score(name_strokes(reference), name_strokes(frame), cv)
        if icon >= .88 and name >= .90:
            return True
        # A depleted icon can be dim. This fallback is *only* evidence for
        # skipping use, never permission to press R on an uncertain item.
        return (name >= .94 or (icon >= .94 and name >= .65)) and self.empty_coin_slot(frame)

    @staticmethod
    def coin_quantity(frame):
        crop = frame[960:984, 282:333]
        return (crop.min(axis=2) > 112) & ((crop.max(axis=2) - crop.min(axis=2)) < 40)

    @staticmethod
    def empty_coin_slot(frame):
        import numpy as np

        crop = frame[960:984, 282:333]
        gray = crop.min(axis=2)
        neutral = (crop.max(axis=2) - gray) < 30
        zero = np.unpackbits(np.frombuffer(COIN_ZERO_MASK, dtype=np.uint8)).astype(bool)
        # HDR can shift the dimmed zero below the normal white-number cutoff.
        # At either exposure require the complete glyph and no preceding digit.
        peak = int(gray[:, 37:].ravel()[zero].max())
        for threshold in (90, max(56, round(peak * .65))):
            ink = (gray >= threshold) & neutral
            if ink[:, :37].sum() > 3:
                continue
            digit = ink[:, 37:].ravel()
            if np.count_nonzero(digit & zero) >= .72 * np.count_nonzero(digit | zero):
                return True
        return False

    def load_coin(self, path):
        if path is None:
            return None
        try:
            frame = self.vision.cv.imdecode(self.vision.np.fromfile(str(path), dtype="uint8"),
                                           self.vision.cv.IMREAD_COLOR)
        except (OSError, ValueError, self.vision.cv.error) as exc:
            self.log(f"无法读取生锈硬币截图，本次刷取跳过硬币。{exc}", notice="coin_skipped")
            return None
        if (frame is None or frame.shape[:2] != (GEOMETRY[1], GEOMETRY[0])
                or self.vision.sees(frame, "return_item") or self.coin_quantity(frame).sum() < 12):
            self.log("硬币截图不可用，本次刷取跳过硬币。请使用选中硬币且数量可见的 1920×1080 截图。",
                     notice="coin_skipped")
            return None
        return frame

    def use_coin(self, reference, *, at_start=None, log_evidence=None, optional=False, coin_status=None):
        if self.skip_coin or (coin_status is not None and coin_status.skip_search):
            return
        allowed = self.start_screen if at_start is None else at_start

        def depleted():
            self.skip_coin = True
            if coin_status is not None:
                coin_status.depleted = True
            self.log("硬币数量为 0，本次任务跳过用币。补充后重新启动任务即可重新检测。", notice="coin_empty")

        def coin_ready(image):
            return allowed(image) and self.coin_matches(reference, image)

        def restore_return_item(image):
            return self.select_slot(image, "快捷道具", "down", QUICK_ITEM_SWITCH_LIMIT, allowed,
                                    lambda live: self.vision.sees(live, "return_item"), target="螺旋剑残骸")

        try:
            self.select_slot(self.game.frame(), "快捷道具", "down", QUICK_ITEM_SWITCH_LIMIT,
                             allowed, lambda image: self.coin_matches(reference, image), target="锈斑硬币",
                             stop_on_return=True)
        except SlotNotConfirmed as exc:
            restored = restore_return_item(self.game.frame())
            scope = "本轮"
            if optional:
                self.skip_coin = True
                scope = "本次到访"
                if coin_status is not None:
                    coin_status.unconfirmed_visits += 1
                    if coin_status.skip_search:
                        scope = "连续两次到访未确认硬币，本次任务"
            self.log(f"{scope}跳过生锈硬币。{exc}", notice="coin_skipped")
            return restored
        if coin_status is not None:
            coin_status.unconfirmed_visits = 0
        # The slot template can match while its HUD is still animating.
        self.game.wait(.35)
        baseline = None
        was_empty = False

        def stable_quantity(image):
            nonlocal baseline, was_empty
            previous, previous_empty = baseline, was_empty
            baseline = self.coin_quantity(image) if coin_ready(image) else None
            was_empty = baseline is not None and self.empty_coin_slot(image)
            if baseline is None or (not was_empty and baseline.sum() < 12):
                baseline = None
                return False
            return previous is not None and previous_empty == was_empty and (baseline != previous).sum() < 8

        before = self.observe(stable_quantity, 2.0)
        if before is None:
            self.log("使用前未确认生锈硬币数量稳定，本轮跳过硬币。", notice="coin_skipped")
            return restore_return_item(self.game.frame())
        if self.empty_coin_slot(before):
            depleted()
            return restore_return_item(before)
        quantity = self.coin_quantity(before)
        self.game.tap("r")
        self.log("已发送一次硬币使用指令，等待动作收完后核对数量")
        # The quantity and equipment HUD can update while the animation still blocks movement.
        self.game.wait(COIN_RECOVERY_SECONDS)
        latest = None
        empty_frames = 0

        def spent(image):
            nonlocal latest, empty_frames
            latest = image
            if not coin_ready(image):
                empty_frames = 0
                return False
            empty = self.empty_coin_slot(image)
            empty_frames = empty_frames + 1 if empty else 0
            return empty or (self.coin_quantity(image) != quantity).sum() >= 8

        frame = self.observe(spent, 3.0)
        if frame is None:
            save = log_evidence if log_evidence is not None else self.log
            save("硬币使用前画面", before)
            if latest is not None:
                save("硬币使用后最后一帧", latest)
            if optional and latest is not None and allowed(latest):
                self.skip_coin = True
                self.log("未确认硬币扣减，已保留画面。本次到访不再使用硬币，恢复残骸后继续刷取",
                         notice="coin_skipped")
                return restore_return_item(self.game.frame())
            if optional:
                raise RecoverableRouteStop("未确认硬币数量变化，已保留使用记录")
            raise RouteStop("未确认硬币数量变化，已停止并保留使用记录")
        self.log("已使用一枚生锈硬币，正在恢复螺旋剑残骸")
        if empty_frames >= 3:
            depleted()
        return restore_return_item(frame)


def play_and_return(game, plan, round_dir, vision, checks, recovery, log, result, *, coin=None):
    recovery.restore_loadout(game.frame())
    if coin is not None:
        recovery.use_coin(coin)
    try:
        play_replay(game, plan, round_dir, vision, checks, log, death_check=recovery.dead)
    except RoundInterrupted as failure:
        result.update(interruption=str(failure), died=failure.died)
        log(f"回放中断，开始恢复。{failure}")
        recovery.interrupted(failure)
    else:
        recovery.wait_start("回放已发出返程确认，等待回到录制起点")


def review_round_loot(round_dir, vision, log, number, *, interrupted=False, log_pickups=False,
                      stacked_pickups=False):
    if interrupted and not all((round_dir / name).is_file() for name in ("frames.jsonl", "replay.avi")):
        return None

    def save_proof(stamp, index, frame, confirmed):
        item = "约定之证" if confirmed else "疑似约定之证"
        log(f"第 {number} 轮 · 回放 +{stamp:.2f}s · 发现{item}，已保存拾取截图",
            frame, proof=f"proof_round_{number:06}_pickup_{index}.png", proof_confirmed=confirmed)

    try:
        return review_loot(round_dir, vision, log, on_proof=save_proof, log_pickups=log_pickups,
                           stacked_pickups=stacked_pickups)
    except Exception as exc:
        if not interrupted:
            raise
        log(f"第 {number} 轮的中断录像未完整复核。{exc}")
        return None


def run_replay(game, plan, folder, cv, log):
    anchor, vision, checks = load_replay_reference(game, plan, cv)
    recovery = Recovery(game, anchor, vision, log)
    frame = recovery.observe(recovery.start_screen, 3.0)
    if frame is None:
        raise RouteStop("站位或镜头与参考录像不符，请按同样方式回到篝火起点")
    recovery.restore_loadout(frame, require_return_item=False)
    try:
        try:
            play_replay(game, plan, folder, vision, checks, log)
        except ReturnMenuMissing as failure:
            log(f"战斗回放结束，正在处理回火。{failure}")
            recovery.interrupted(failure)
    except Exception:
        review_round_loot(folder, vision, log, 1, interrupted=True)
        raise
    review_round_loot(folder, vision, log, 1, log_pickups=True)


def run_farm(game, plan, folder, vision, checks, recovery, log, travel, coin):
    round_dir = folder / "working_round"
    completed = recovered = 0
    for number in count(1):
        game.guard()
        if shutil.disk_usage(folder).free < MIN_FREE_BYTES:
            raise RouteStop("记录磁盘剩余空间不足 1 GiB，已停止长期刷取")
        round_dir.mkdir()
        log(f"第 {number} 轮 · 准备双背刺回放")
        result = {}

        try:
            play_and_return(game, plan, round_dir, vision, checks, recovery, log, result, coin=coin)
        except Exception:
            review_round_loot(round_dir, vision, log, number, interrupted=True, stacked_pickups=True)
            log(f"第 {number} 轮停止，已保留本轮诊断文件")
            raise

        review_round_loot(round_dir, vision, log, number, stacked_pickups=True)
        for filename in ("replay.avi", "frames.jsonl", "timing.jsonl"):
            (round_dir / filename).unlink(missing_ok=True)
        round_dir.rmdir()
        if "interruption" in result:
            recovered += 1
            outcome = "中断后已恢复"
        else:
            completed += 1
            outcome = "正常回火"
        log(f"第 {number} 轮 · {outcome} · 正常 {completed} 轮 / 恢复 {recovered} 轮")
        if number % FARM_ROUNDS_PER_VISIT == 0:
            log(f"已完成第 {number} 轮，开始本批往返传送")
            # The explicit recording check below still exercises both legs.
            from farm_campaign import return_with_retries
            from travel_route import follow_leg, same_firelink_arrival

            outbound, inbound = travel

            def at_hub(image):
                return same_firelink_arrival(inbound.start, image, vision)

            return_with_retries(recovery, at_hub, (outbound,), log)
            follow_leg(inbound, recovery.start_screen, recovery, log, departure_confirmed=True,
                       require_loading=True, departure=at_hub)


def run_travel_check(game, plan, travel_folders, cv, log):
    anchor, vision, _ = load_replay_reference(game, plan, cv)
    recovery = Recovery(game, anchor, vision, log)
    legs = load_roundtrip(travel_folders, recovery)
    frame = recovery.observe(recovery.start_screen, 3.0)
    if frame is None:
        raise RouteStop("未确认亚诺尔隆德起点，未开始验证")
    log("已确认亚诺尔隆德起点，开始一次往返", frame)
    frame = travel_roundtrip(legs, recovery, log)
    log("传送往返通过，已回到亚诺尔隆德", frame)


def run_recovery_loop(game, plan, folder, cv, log, *, rounds, reference_name=None, travel_folders=(),
                      coin_reference=None):
    label = "长期刷取" if rounds is None else f"{rounds} 轮试跑"
    log(f"检查{label}的参考录像 · {reference_name or plan.folder.name}")
    anchor, vision, checks = load_replay_reference(game, plan, cv)
    if not vision.sees(anchor, "return_item"):
        raise RouteStop("参考录像起点未识别到螺旋剑残骸，请在录制前选中残骸")
    if not checks:
        raise RouteStop("参考录像末尾未识别到完整回火操作，请录到选择并确认最后休息的营火")
    if len(checks) < 3:
        raise RouteStop("参考录像未识别到第二名银骑士的击杀入魂，请录到击杀和拾取")
    # A long run retains drop evidence and stop diagnostics without saving routine HUD frames.
    recovery_log = (lambda message, frame=None, **fields: log(message, **fields)) if rounds is None else log
    recovery = Recovery(game, anchor, vision, recovery_log)
    if rounds is None:
        if len(travel_folders) != 2:
            raise RouteStop("请先配置两段往返传送录像")
        travel = load_roundtrip(travel_folders, recovery)
        coin = recovery.load_coin(coin_reference)
    frame = recovery.observe(recovery.start_screen, 3.0)
    if frame is None:
        raise RouteStop("请从与录像相同的亚诺尔隆德起点开始恢复循环")
    if rounds is None:
        run_farm(game, plan, folder, vision, checks, recovery, log, travel, coin)
        return
    results_path = folder / "round_results.json"
    results = {
        "reference": plan.folder.name,
        "reference_name": reference_name or plan.folder.name,
        "planned_rounds": rounds,
        "rounds": [],
    }
    log(f"逐轮结果保存于 {results_path.name}")
    for number in range(1, rounds + 1):
        started = time.monotonic()
        round_dir = folder / f"round_{number:02}"
        result = {"round": number, "directory": round_dir.name, "outcome": "running",
                  "possible_proof": None}
        results["rounds"].append(result)
        atomic_json(results_path, results)
        try:
            round_dir.mkdir()
            log(f"第 {number}/{rounds} 轮 · {round_dir.name} · 准备双背刺回放")
            try:
                play_and_return(game, plan, round_dir, vision, checks, recovery, log, result)
            except Exception:
                result["possible_proof"] = review_round_loot(round_dir, vision, log, number, interrupted=True,
                                                            stacked_pickups=True)
                raise
            result["possible_proof"] = review_round_loot(round_dir, vision, log, number, log_pickups=True,
                                                        stacked_pickups=True)
        except Exception as exc:
            result.update(outcome="stopped", reason=str(exc),
                          elapsed_s=round(time.monotonic() - started, 2))
            atomic_json(results_path, results)
            log(f"第 {number}/{rounds} 轮停止 · {exc}")
            raise

        recovered = "interruption" in result
        result.update(outcome="recovered" if recovered else "completed",
                      elapsed_s=round(time.monotonic() - started, 2))
        atomic_json(results_path, results)
        outcome = "中断后已恢复" if recovered else "回放后已回火"
        log(f"第 {number}/{rounds} 轮{outcome}")

    clean = sum(result["outcome"] == "completed" for result in results["rounds"])
    candidates = sum(result["possible_proof"] for result in results["rounds"])
    log(f"已结束 {rounds} 轮 · 正常回火 {clean} 轮 · 中断后恢复 {rounds - clean} 轮 · "
        f"疑似约定之证 {candidates} 轮")
