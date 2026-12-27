"""Drive verified routes from the common Firelink arrival point."""

from collections import Counter, deque
from contextlib import closing
from dataclasses import dataclass, field
import time

from mss.exception import ScreenShotError

from battle_recording import battle_kill_frames, open_battle_recording
from concord_route import (
    GameFocusLost, GameFocusTimeout, GameWindowUnavailable, QUICK_ITEM_SWITCH_LIMIT, RecoverableRouteStop, RouteCancelled,
    RouteRepairError, RouteStop,
    load_calibrated_vision,
)
from farm_evidence import FarmSamples, MissingReferenceKills, RoundEvidence, write_png
from material_routes import (
    ARRIVAL_TITLE_TIMEOUT, ROUTE_MATERIALS,
    MaterialTravelVision, WeaponUnavailable, arrival_title_visible, material_field_ready, material_landing,
    prepare_material_farm, run_material_farm, storage_limit_dialog, validate_material_travel,
    wait_for_material_return,
)
from replay_route import NS, RoundInterrupted, pickup_popup
from recovery_loop import RETURN_TIMEOUT, CoinStatus, Recovery, health_visible, select_return_destination
from travel_route import (
    BONFIRE_HIGHLIGHTS, FARM_ROUNDS_PER_VISIT, bonfire_option_matches, destination_menu_open,
    follow_leg, load_leg, same_firelink_arrival,
)


# The HUD and scenery can both be visible before the destination title appears.
MATERIAL_ARRIVAL_GRACE = 1.25
FIRELINK_RECOVERY_LABEL = "螺旋剑残骸 → 传火祭祀场"
FARM_RETRY_SECONDS = 8
MAX_HOME_ATTEMPTS = 4
MAX_SETTLEMENT_ATTEMPTS = 3
MAX_FAILED_VISITS = 3
FINAL_RETRY_DELAY = 30
WINDOW_WAIT_SECONDS = 300
WINDOW_POLL_SECONDS = .5
NO_KILL_ROUNDS = 3
SWITCH_AFTER_SECONDS = 10 * 60
DEFAULT_STALL_MINUTES = 5
FARM_RETRY_ERRORS = (RecoverableRouteStop, GameFocusLost, OSError, ScreenShotError)
HOME_RETRY_ERRORS = (*FARM_RETRY_ERRORS, RoundInterrupted)


class FarmStalled(RouteStop):
    """Only a validated, running campaign can request the optional shutdown."""


class RestartRoute(RecoverableRouteStop):
    """Retry this route from Firelink before yielding to a different material."""


class IncompleteCampaign(RouteStop):
    """Some routes exhausted their retries. Never report a completion."""

    def __init__(self, issues):
        self.issues = tuple(issues)
        names = "、".join(ROUTE_MATERIALS[issue.material][0] for issue in self.issues)
        super().__init__(f"{names}未完成，已保留进度。请按提示检查后重试。")


class FarmWatch:
    """One clock for the whole job. Re-entering a route never resets the kill deadline."""

    def __init__(self):
        self.last_kill_at = None
        self.switch_at = None
        self.failed_visits = Counter()
        self.shutdown_enabled = False
        self.stall_minutes = DEFAULT_STALL_MINUTES

    def reset(self):
        self.last_kill_at = time.monotonic()
        self.switch_at = self.last_kill_at + SWITCH_AFTER_SECONDS

    def seconds_without_kill(self):
        since = self.last_kill_at
        return max(0, time.monotonic() - since) if since is not None else 0

    @property
    def stall_deadline(self):
        if not self.shutdown_enabled or self.last_kill_at is None:
            return None
        return self.last_kill_at + self.stall_minutes * 60

    def check_stall(self):
        deadline = self.stall_deadline
        if deadline is None:
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise FarmStalled(f"连续 {self.stall_minutes} 分钟未识别到击杀，已停止刷取。")
        return remaining

    def rotation_due(self):
        self.check_stall()
        return self.switch_at is not None and time.monotonic() >= self.switch_at

    def rotated(self):
        self.switch_at = time.monotonic() + SWITCH_AFTER_SECONDS


def wait_to_retry(game, watch=None, *, seconds=FARM_RETRY_SECONDS):
    game.check_stop()
    remaining = watch.check_stall() if watch is not None else None
    game.stopped.wait(seconds if remaining is None else min(seconds, remaining))
    game.check_stop()
    if watch is not None:
        watch.check_stall()


def wait_for_farm_window(game, log, *, activate=True, watch=None):
    if watch is not None:
        watch.check_stall()
    try:
        game.guard()
        return
    except GameFocusLost:
        if activate:
            try:
                game.recover_focus(log)
                return
            except GameWindowUnavailable:
                pass
    except GameWindowUnavailable:
        pass
    log("等待原游戏窗口恢复前台和录制规格，最多等待 5 分钟")
    deadline = time.monotonic() + WINDOW_WAIT_SECONDS
    while (remaining := deadline - time.monotonic()) > 0:
        wait_to_retry(game, watch, seconds=min(WINDOW_POLL_SECONDS, remaining))
        try:
            game.guard()
            log("已确认魂3回到前台，正在核对游戏画面")
            return
        except (GameFocusLost, GameWindowUnavailable):
            continue
    game.check_stop()
    raise RouteRepairError("原游戏窗口连续 5 分钟未恢复，已停止输入。", "game")


@dataclass(frozen=True)
class FarmRoute:
    key: str
    battle: object
    travel: dict
    samples: object
    auto_loadout: bool = True
    approved_custom: bool = False


@dataclass(frozen=True)
class FarmJob:
    routes: tuple
    hub_reference: object
    progress: object
    coin: object = None
    verify_only: bool = False
    rotate_on_drop: bool = False
    demo: bool = False
    watch: FarmWatch = field(default_factory=FarmWatch, init=False, compare=False, repr=False)
    unlimited: bool = False
    unavailable: tuple = ()


class ManagedRoute:
    def __init__(self, key, game, job, log, enter, leave, reader, *, rotate_on_drop=False):
        self.key, self.game, self.job, self.log = key, game, job, log
        self.enter, self.leave, self.reader = enter, leave, reader
        self.rotate_on_drop = rotate_on_drop
        self.watch = getattr(job, "watch", None)
        self.remaining = None
        self.zero_kill_rounds = 0
        self.zero_kill_deaths = 0

    def _save_progress(self, operation, *args, **kwargs):
        # Retry just the atomic ledger operation with the same receipt. A
        # transient Windows file lock must not cause another fight or trip.
        for attempt in range(1, MAX_SETTLEMENT_ATTEMPTS + 1):
            try:
                return operation(*args, **kwargs), attempt > 1
            except OSError as exc:
                self.game.check_stop()
                if attempt == MAX_SETTLEMENT_ATTEMPTS:
                    raise RouteRepairError(f"多次无法写入刷取进度，已停止输入。{exc}", "files", self.key) from exc
                self.log(f"暂时无法写入刷取进度，原地重试 {attempt}/{MAX_SETTLEMENT_ATTEMPTS - 1} · {exc}")
                wait_to_retry(self.game, self.watch, seconds=.25 * attempt)

    def begin(self, folder):
        options = {"unlimited": True} if getattr(self.job, "unlimited", False) is True else {}
        _, retried = self._save_progress(self.job.progress.begin, self.key, self.receipt(folder), **options)
        return retried

    def receipt(self, folder):
        return folder.relative_to(self.job.progress.path.parent).as_posix()

    def check_stall(self):
        if self.watch is not None:
            self.watch.check_stall()

    def before_round(self):
        if self.watch is not None and self.watch.rotation_due():
            raise RecoverableRouteStop("连续 10 分钟未识别到击杀，先回传火祭祀场。")

    def settle(self, folder, vision, complete, *, interrupted=False, current_run=True):
        recovery_options = {}
        if interrupted:
            self.game.check_stop()
            result = (self.reader.review(folder, vision, False, self.game.check_stop, allow_partial=True)
                      if self.reader else RoundEvidence(0, 0, 0, 0, True, ()))
            recovery_options["recovery_note"] = (
                "中断后仅结算有画面证据的拾取，请核对拾取记录。"
                if result.uncertain else "中断后按已保存的录像结算。"
            )
        else:
            try:
                result = self.reader.review(folder, vision, complete, self.game.guard)
            except GameFocusLost:
                self.log("结算录像时失去焦点，恢复后重新读取本轮录像")
                self.game.recover_focus(self.log)
                self.log("已确认魂3回到前台，继续结算本轮")
                result = self.reader.review(folder, vision, complete, self.game.guard)
        screenshots = []
        for index, frame in enumerate(result.screenshots, 1):
            target = folder.parent / f"{folder.name}_pickup_{index:02}.png"
            write_png(target, frame, vision.cv)
            screenshots.append(self.receipt(target))
        if interrupted:
            self.game.check_stop()
        fields = dict(units=result.units, kills=result.kills, drops=result.drops,
                      evidence=screenshots, **recovery_options)
        if interrupted:
            # The outer pending-round handler bounds retries for the entire
            # read/review/save sequence. Do not multiply those attempts here.
            remaining = self.job.progress.commit(self.receipt(folder), **fields)
        else:
            remaining, _ = self._save_progress(self.job.progress.commit, self.receipt(folder), **fields)
        from recording_storage import clean_settled
        clean_settled(self.job.progress, folder)
        if current_run and self.watch is not None:
            if result.has_kill:
                self.watch.reset()
            # An interrupted receipt may contain a kill, yet fail at exactly
            # the same return step each time. It must not grant endless visits.
            if result.units > 0 or (not interrupted and result.has_kill):
                self.watch.failed_visits.pop(self.key, None)
        detail = "不限数量" if getattr(self.job, "unlimited", False) is True else (
            f"还差 {remaining} 个" if remaining is not None else "库存待确认")
        if result.has_kill and not result.observed_kills:
            source = "魂量增长" if result.soul_growth else "确认拾取"
            kills = f"{source}，至少击杀 1 次"
        else:
            kills = f"识别击杀 {result.observed_kills}"
        rates = (f"计入爆率 {result.kills} · 掉落击杀 {result.drops}" if result.kills or not result.soul_growth
                 else "击杀次数未确认，不增加爆率样本")
        text = f"本轮拾取 {result.units} 个 · {kills} · {rates} · {detail}"
        if current_run and result.has_kill:
            self.log(text, notice="kill_confirmed")
        else:
            self.log(text)
        if result.uncertain:
            self.log("录像不完整或拾取无法确认，只结算确认的数量" if interrupted
                     else "有拾取无法确认是否新增或数量不清，已保留截图，只结算确认的数量",
                     notice="pickup_uncertain")
        self.remaining = remaining
        return result

    def finish(self, folder, vision, complete, *, died=False):
        result = self.settle(folder, vision, complete)
        remaining = self.remaining
        if getattr(self.job, "unlimited", False) is not True and (remaining == 0 or (self.rotate_on_drop and result.units > 0)):
            return True
        # An interrupted fight (focus loss, timing error, etc.) is still an attempt.
        self.zero_kill_deaths = self.zero_kill_deaths + 1 if died and not result.has_kill else 0
        self.zero_kill_rounds = self.zero_kill_rounds + 1 if not result.has_kill else 0
        if self.zero_kill_rounds >= NO_KILL_ROUNDS:
            outcome = "死亡且" if self.zero_kill_deaths == NO_KILL_ROUNDS else "回火都"
            raise RestartRoute(f"连续 {NO_KILL_ROUNDS} 轮{outcome}未识别到击杀。请核对配装与路线 · {self.receipt(folder)}。")
        if self.zero_kill_rounds:
            self.log(f"连续 {self.zero_kill_rounds}/{NO_KILL_ROUNDS} 轮未识别到击杀（含中断）")
        self.before_round()
        return False

    def between_rounds(self, number):
        if number % FARM_ROUNDS_PER_VISIT == 0:
            self.log(f"第 {number} 轮结束，往返传火祭祀场")
            self.leave()
            return self.enter()
        return None


def settle_interrupted_round(game, job, pending, readers, vision, log, *, current_run=True):
    root = job.progress.path.parent.resolve()
    folder = (root / pending["id"]).resolve()
    if folder == root or not folder.is_relative_to(root):
        raise RouteStop("待核对轮次的记录路径无效。")
    key = pending["material"]
    reader = readers.get(key)
    if reader is None:
        try:
            reader = FarmSamples(root / "farm_samples" / key, vision.cv, vision.np).load(material_id=key)
        except (RouteStop, ValueError) as exc:
            log(f"中断轮次的识别样本不可用，保留记录供核对 · {exc}")
    handler = ManagedRoute(key, game, job, log, None, None, reader)
    handler.settle(folder, vision, False, interrupted=True, current_run=current_run)
    log(f"已处理待核对轮次，继续刷取 · {pending['id']}")
    return handler.remaining


def return_to_firelink(recovery, at_hub, references, log, *, label=FIRELINK_RECOVERY_LABEL):
    """Use calibration only to recognize open menus. Never replay a return trip."""
    game, vision = recovery.game, recovery.vision
    menus = [getattr(leg, "menu_references", ()) or tuple(step.menu for step in leg.steps if step.menu)
             for leg in references]
    targets = tuple(group[-1] for group in menus if group)
    cues = tuple(cue for group in menus for cue in group if cue.highlight in BONFIRE_HIGHLIGHTS)

    def travel_menu(frame):
        return any(target is not None and destination_menu_open(target, frame, vision) for target in targets)

    def rest_menu(frame):
        return any(bonfire_option_matches(cue, frame, vision) for cue in cues)

    def in_field(frame):
        return (material_field_ready(frame, vision, vision.cv, vision.np)
                and not arrival_title_visible(frame) and not travel_menu(frame) and not rest_menu(frame))

    def dialogue(frame):
        return vision.sees(frame, "return_dialog")

    def closeable(frame):
        return (health_visible(frame, vision.np) and not vision.bonfire_menu(frame)
                and (pickup_popup(frame, vision) or storage_limit_dialog(frame, vision.cv, vision.np)))

    log(f"{label} · 核对当前画面")
    frame = recovery.observe(lambda f: dialogue(f) or in_field(f) or travel_menu(f)
                             or rest_menu(f) or closeable(f), RETURN_TIMEOUT)
    if frame is None:
        raise RecoverableRouteStop("未识别可操作场景或返程菜单，无法自动回祭祀场。")

    # A failed outbound trip may leave either menu open. Back out one
    # verified layer at a time. Never confirm a travel destination here.
    def standing(image):
        return in_field(image) and vision.sees(image, "bonfire_prompt")

    for menu, after in ((travel_menu, lambda f: rest_menu(f) or standing(f)), (rest_menu, standing)):
        if dialogue(frame) or not menu(frame):
            continue
        if not menu(game.frame()):
            raise RecoverableRouteStop("退出前营火菜单发生变化，重新核对画面。")
        game.tap("q")
        frame = recovery.observe(after, 6.0)
        if frame is None:
            raise RecoverableRouteStop("退出营火菜单后未确认角色站稳。")

    if not dialogue(frame) and closeable(frame):
        if storage_limit_dialog(frame, vision.cv, vision.np):
            log("已确认持有与收纳上限，关闭提示后再核对出发画面", frame, notice="storage_full")
        else:
            log("已确认拾取提示，关闭后再核对出发画面", frame)
        if not closeable(game.frame()):
            raise RecoverableRouteStop("拾取提示已变化，重新核对画面。")
        game.tap("e")
        frame = recovery.observe(in_field, 3.0)
        if frame is None:
            raise RecoverableRouteStop("未确认拾取提示已关闭，无法自动回祭祀场。")
    if in_field(frame) and at_hub(frame):
        return frame
    frame = confirm_firelink_return(recovery, frame, in_field, at_hub, log)
    if frame is None or not at_hub(frame):
        raise RecoverableRouteStop("返程后未确认传火祭祀场落点，暂不进入下一条路线。")
    log("传火祭祀场返程加载结束")
    return frame


def confirm_firelink_return(recovery, frame, in_field, at_hub, log):
    game, vision = recovery.game, recovery.vision

    def return_item(frame):
        return vision.sees(frame, "return_item")

    def dialogue(frame):
        return vision.sees(frame, "return_dialog")

    if not dialogue(frame):
        recovery.select_slot(frame, "快捷道具", "down", QUICK_ITEM_SWITCH_LIMIT,
                             in_field, return_item, target="螺旋剑残骸")
        def ready_or_dialog(image):
            return dialogue(image) or (in_field(image) and return_item(image))

        for attempt in range(2):
            frame = recovery.observe(ready_or_dialog, 2.0)
            if frame is None:
                raise RecoverableRouteStop("使用残骸前未确认可操作画面和快捷道具。")
            if dialogue(frame):
                break
            if attempt:
                log("仍选中残骸，重试打开祭祀场返程菜单")
            live = game.frame()
            if dialogue(live):
                frame = live
                break
            if not in_field(live) or not return_item(live):
                raise RecoverableRouteStop("使用残骸前画面已变化，重新核对。")
            game.tap("r")
            frame = recovery.observe(dialogue, 3.0)
            if frame is not None:
                break
        if frame is None:
            raise RecoverableRouteStop("未确认螺旋剑残骸返程菜单，无法自动回祭祀场。")
    select_return_destination(game, vision, frame, recovery.observe, log, firelink=True)
    if not vision.firelink_bonfire(game.frame()):
        raise RecoverableRouteStop("确认回祭祀场前返程选项已变化。")
    log("已确认选中祭祀场的营火，等待返程加载")
    game.tap("e")
    return wait_for_material_return(recovery, in_field, at_hub, selected=vision.firelink_bonfire, log=log)


def return_with_retries(recovery, arrival, choices, log, *, label=FIRELINK_RECOVERY_LABEL,
                        activate=True, watch=None, demo=False):
    game = recovery.game
    for attempt in range(1, MAX_HOME_ATTEMPTS + 1):
        if demo:
            game.guard()
        else:
            wait_for_farm_window(game, log, activate=activate, watch=watch)
        try:
            return return_to_firelink(recovery, arrival, choices, log, label=label)
        except HOME_RETRY_ERRORS as exc:
            game.release()
            game.check_stop()
            if attempt == MAX_HOME_ATTEMPTS:
                raise RouteRepairError(f"连续 {attempt} 次未能确认祭祀场，已停止输入。{exc}", "hub") from exc
            log(f"回祭祀场未完成 {attempt}/{MAX_HOME_ATTEMPTS}，重新核对窗口与落点 · {exc}")
            if not demo and isinstance(exc, (GameFocusLost, GameFocusTimeout)):
                # A new loss mid-trip still has its activation budget. An exhausted
                # budget only allows a passive wait for the original window.
                activate = isinstance(exc, GameFocusLost)
            else:
                wait_to_retry(game, watch)
                activate = False


def run_campaign(game, job, folder, cv, log):
    try:
        vision = load_calibrated_vision(cv, game.np, MaterialTravelVision)
    except RouteStop as exc:
        raise RouteRepairError(str(exc), "calibration") from exc
    # A damaged first inbound recording must not prevent checking the
    # other routes. All usable legs still have to match one Firelink anchor.
    if job.verify_only:
        raise RouteStop("往返验证已移除，请使用路线演示。")
    automatic = job.rotate_on_drop and not job.demo
    unfinished = list(job.unavailable)
    for issue in unfinished:
        log(f"{issue}，本次跳过", notice="route_unavailable")
    candidates = [job.hub_reference]
    if automatic:
        for route in job.routes:
            inbound_path = route.travel.get("inbound")
            if inbound_path is not None and inbound_path not in candidates:
                candidates.append(inbound_path)
    for index, path in enumerate(candidates):
        try:
            hub = load_leg("传火祭祀场起点", path, vision).start
            break
        except RouteCancelled:
            raise
        except RouteStop as exc:
            game.check_stop()
            if index + 1 == len(candidates):
                hub_key = next((route.key for route in job.routes if route.travel.get("inbound") == path), None)
                raise RouteRepairError(str(exc), "travel", hub_key) from exc
            log("祭祀场参考不可用，改用下一个营火的参考核对落点")

    def at_hub(frame):
        return same_firelink_arrival(hub, frame, vision)

    def playable(frame):
        return material_field_ready(frame, vision, cv, game.np)

    recovery = Recovery(game, hub, vision, log)
    ready = deque()
    coin = recovery.load_coin(job.coin)
    coin_status = CoinStatus()
    for route in job.routes:
        game.check_stop()
        label = ROUTE_MATERIALS[route.key][0]
        log(f"{label} · 正在核对本地录像")
        area = "battle"
        try:
            prepared = prepare_material_farm(route.key, route.battle, cv, game.np, vision)
            anchor = None if prepared is None else prepared[1]
            area = "travel"
            legs = validate_material_travel(route.key, route.battle, route.travel, cv, game.np, vision=vision, anchor=anchor)
            outbound, inbound = legs["outbound"], legs["inbound"]
            if not at_hub(outbound.finish) or not at_hub(inbound.start):
                raise RouteStop("传火祭祀场站位与统一起点不一致。")
            reader = None
            if not job.demo:
                area = "samples"
                reader = FarmSamples(route.samples, cv, game.np).load(material_id=route.key)
                combat = prepared[0]
                with closing(open_battle_recording(route.battle, cv, game.np)) as reference:
                    frames = battle_kill_frames(reference, combat.first_ns / NS,
                                               (combat.first_ns + combat.duration_ns) / NS)
                    try:
                        expected = reader.calibrate_kills(frames, game.check_stop)
                    except MissingReferenceKills:
                        # Only a player-approved custom recording may lack a visible HUD.
                        # Never manufacture a kill or bypass the live no-kill watchdog.
                        if not route.approved_custom:
                            raise
                        game.check_stop()
                        log(f"{label} · 自录画面未读到入魂提示，按本轮实际画面统计击杀")
                    else:
                        if expected is None:
                            log(f"{label} · 战斗录像有魂量增长，击杀次数未确定，可以继续")
                        else:
                            log(f"{label} · 战斗录像识别 {expected} 次击杀")
        except (OSError, ValueError, RouteStop) as exc:
            if game.stopped.is_set() or isinstance(exc, RouteCancelled):
                raise
            issue = RouteRepairError(f"{label} · {exc}", getattr(exc, "area", area), route.key)
            if not automatic:
                raise issue from exc
            game.check_stop()
            unfinished.append(issue)
            log(f"{issue}，本次跳过", notice="route_unavailable")
            continue
        ready.append((route, outbound, inbound, reader, prepared))
    if not ready and unfinished:
        raise IncompleteCampaign(unfinished)
    departures = {route.key: outbound for route, outbound, *_ in ready}
    readers = {route.key: reader for route, _, _, reader, _ in ready}
    watch = job.watch if not job.demo else None
    if watch is not None:
        # Start only after local calibration succeeds. No timer runs while armed.
        watch.reset()

    def route_hub(key):
        reference = departures[key].finish
        return lambda frame: same_firelink_arrival(reference, frame, vision)

    def go_home(key=None, *, activate=True):
        # Bind the return trip once, including retries. Queue order changes
        # after a drop, a completed route, or a failed visit.
        if key is None:
            choices = tuple(departures.values())
            arrival = at_hub
            label = FIRELINK_RECOVERY_LABEL
        else:
            choices = (departures[key],)
            arrival = route_hub(key)
            label = f"{ROUTE_MATERIALS[key][0]} · {FIRELINK_RECOVERY_LABEL}"

        return return_with_retries(recovery, arrival, choices, log, label=label,
                                   activate=activate, watch=watch, demo=job.demo)

    def settle_pending(*, current_run=True):
        _, pending = job.progress.snapshot()
        if pending is None:
            return None
        for attempt in range(1, MAX_SETTLEMENT_ATTEMPTS + 1):
            try:
                remaining = settle_interrupted_round(game, job, pending, readers, vision, log,
                                                     current_run=current_run)
                return pending["material"], remaining
            except OSError as exc:
                game.check_stop()
                if attempt == MAX_SETTLEMENT_ATTEMPTS:
                    raise RouteRepairError("多次无法保存结算，已保留待核对轮次，未开始下一轮。", "files") from exc
                log(f"暂时无法保存中断轮次，稍后重新结算 · {exc}")
                wait_to_retry(game, watch)

    if job.demo:
        game.guard()
        if recovery.observe(at_hub, 3.0) is None:
            try:
                go_home()
            except HOME_RETRY_ERRORS as exc:
                raise RouteRepairError(str(exc), "hub") from exc
    else:
        wait_for_farm_window(game, log, watch=watch)
        try:
            startup_frame = recovery.observe(at_hub, 3.0)
        except FARM_RETRY_ERRORS:
            startup_frame = None
        if startup_frame is None:
            go_home()
        recovered = settle_pending(current_run=False)
        if recovered is not None and recovered[1] == 0 and getattr(job, "unlimited", False) is not True:
            ready = deque(item for item in ready if item[0].key != recovered[0])

    def rotate_after_stall(item):
        # Only pending, selected routes are in the queue. Never expand a single run.
        watch.rotated()
        ready.append(item)
        next_key = ready[0][0].key
        action = "重进当前路线" if next_key == item[0].key else f"切换至{ROUTE_MATERIALS[next_key][0]}"
        log(f"持续 10 分钟未识别到击杀，已回祭祀场，{action}", notice="no_kills")

    visits = Counter()
    demo_failures = []
    deferred = deque()
    while ready or deferred:
        if not ready:
            # Finish healthy routes first. A backoff also gives a single
            # selected route one last chance without selecting other maps.
            log("其余路线已处理，等待 30 秒后最后重试暂缓的路线")
            wait_to_retry(game, watch, seconds=FINAL_RETRY_DELAY)
            go_home(deferred[0][0].key)
            ready.extend(deferred)
            deferred.clear()
        item = ready.popleft()
        route, outbound, inbound, reader, prepared = item
        label = ROUTE_MATERIALS[route.key][0]
        references = (inbound.finish, outbound.start) if prepared is None else (inbound.finish, outbound.start, prepared[1])
        landing = material_landing(route.key, cv, *references)

        def at_material(frame):
            return playable(frame) and landing(frame)

        def at_departure_hub(frame):
            return same_firelink_arrival(inbound.start, frame, vision)

        def enter():
            follow_leg(inbound, playable, recovery, log, departure_confirmed=True, require_loading=True,
                       departure=at_departure_hub)
            log("等待传送落地画面稳定")
            game.wait(MATERIAL_ARRIVAL_GRACE)
            frame = recovery.observe(
                lambda image: not arrival_title_visible(image) and at_material(image), ARRIVAL_TITLE_TIMEOUT,
            )
            if frame is None:
                log(f"{label} · 落点未确认，保留当前画面", game.frame())
                raise RecoverableRouteStop(f"{label}传送后未确认目标营火，未开始战斗。")
            return frame

        def leave():
            return go_home(route.key)

        log(f"准备进入{label}路线")
        if job.demo:
            # One retry per selected route. Returning home has its own budget:
            # never replay a completed battle because its return trip was slow.
            for attempt in (1, 2):
                game.guard()
                issue = None
                blocked = False
                area = "travel"
                try:
                    initial_frame = enter()
                    area = "trial"
                    complete = run_material_farm(
                        game, route.key, route.battle, folder / route.key, cv, log,
                        coin=coin, coin_status=coin_status, managed=None, prepared=prepared, vision=vision,
                        initial_frame=initial_frame, auto_loadout=route.auto_loadout, landing=landing,
                    )
                except (RouteCancelled, RouteRepairError):
                    raise
                except HOME_RETRY_ERRORS as exc:
                    complete = False
                    blocked = isinstance(exc, WeaponUnavailable)
                    repair_area = "game" if isinstance(exc, (GameFocusLost, GameWindowUnavailable)) else area
                    issue = RouteRepairError(str(exc), repair_area, route.key)
                    game.release()
                    log(f"{label} · 演示中断，尝试回祭祀场 · {exc}")
                except RouteStop as exc:
                    raise RouteRepairError(str(exc), area, route.key) from exc
                game.check_stop()
                try:
                    leave()
                except HOME_RETRY_ERRORS as home_error:
                    raise RouteRepairError(str(home_error), "hub", route.key) from home_error
                if complete:
                    status = "首次完成" if attempt == 1 else "重试完成"
                elif blocked:
                    status = "需检查装备"
                elif attempt == 1:
                    status = "首次未完成"
                else:
                    status = "两次未完成"
                result = {"material": route.key, "attempt": attempt, "status": status}
                # Only a replay miss merits reassurance. Travel, focus and
                # equipment errors retain their own diagnostic messages.
                if attempt == 1 and not complete and issue is None:
                    result["retrying"] = True
                log(f"{label} · {status} · 已回到传火祭祀场", demo_result=result)
                if complete:
                    break
                if blocked or attempt == 2:
                    demo_failures.append(issue or RouteRepairError("两次演示均未跑完，请查看运行日志。", "trial", route.key))
                    break
                game.check_stop()
                log(f"{label} · 重新进图再演示一次（仅重试 1 次）")
            continue

        def recover_position():
            go_home(route.key)
            return enter()

        area = "travel"
        try:
            wait_for_farm_window(game, log, watch=watch)
            if watch.rotation_due():
                rotate_after_stall(item)
                continue
            initial_frame = enter()
            area = "trial"
            route_dir = folder / route.key
            visits[route.key] += 1
            if job.rotate_on_drop or visits[route.key] > 1:
                route_dir = route_dir / f"visit_{visits[route.key]:06d}"
            route_dir.mkdir(parents=True)
            handler = ManagedRoute(route.key, game, job, log, enter, leave, reader,
                                   rotate_on_drop=job.rotate_on_drop and bool(ready))
            run_material_farm(game, route.key, route.battle, route_dir, cv, log,
                              coin=coin, coin_status=coin_status, managed=handler, prepared=prepared, vision=vision,
                              initial_frame=initial_frame, recover_position=recover_position,
                              auto_loadout=route.auto_loadout, landing=landing)
        except RouteRepairError as exc:
            # Recovery called from inside a round may itself exhaust the hub
            # budget. Preserve the last receipt without attempting another trip.
            if exc.area == "hub":
                game.release()
                game.check_stop()
                settle_pending()
            raise
        except WeaponUnavailable as exc:
            # A fresh visit cannot equip absent weapons. Keep other routes,
            # including manual loadouts, and never start a receipt for this one.
            game.release()
            game.check_stop()
            settle_pending()
            go_home(route.key)
            unfinished.append(RouteRepairError(str(exc), "trial", route.key))
            log(f"{label} · 本次跳过 · {exc}", notice="route_unavailable")
            continue
        except HOME_RETRY_ERRORS as exc:
            game.release()
            game.check_stop()
            log(f"刷取中断，等待自动恢复 · {label} · {exc}")
            # Persist any partial evidence before attempting another trip.
            # Failure to return home must not lose or double-count this round.
            settle_pending()
            if not isinstance(exc, (GameFocusLost, GameFocusTimeout)):
                wait_to_retry(game, watch)
            go_home(route.key, activate=not isinstance(exc, GameWindowUnavailable))
            counts, _ = job.progress.snapshot()
            if (getattr(job, "unlimited", False) is not True and
                    any(row["id"] == route.key and row["remaining"] == 0 for row in counts)):
                log(f"{label} · 补结算后已达标，已回到传火祭祀场")
                continue

            watch.failed_visits[route.key] += 1
            failures = watch.failed_visits[route.key]
            if failures > MAX_FAILED_VISITS:
                repair = "game" if isinstance(exc, (GameFocusLost, GameWindowUnavailable)) else area
                unfinished.append(RouteRepairError(str(exc), repair, route.key))
                log(f"{label} · 最后重试未通过，本次不再尝试 · {exc}", notice="route_deferred")
            elif failures == MAX_FAILED_VISITS:
                deferred.append(item)
                log(f"{label} · 连续 {failures} 次恢复仍无进展，暂缓到最后重试", notice="route_deferred")
            elif watch.rotation_due():
                rotate_after_stall(item)
            elif isinstance(exc, RestartRoute) and failures == 1:
                ready.appendleft(item)
                log(f"{label} · 连续 3 轮未识别到击杀，已回祭祀场，重进当前路线", notice="no_kills")
            else:
                ready.append(item)
                log(f"{label} · 已排回刷取队列，本轮连续中断 {failures}/{MAX_FAILED_VISITS}")
            continue
        leave()
        if getattr(job, "unlimited", False) is True:
            ready.append(item)
        elif job.rotate_on_drop and handler.remaining:
            ready.append(item)
            log(f"{label} · 已拾取并回到传火祭祀场，切换至{ROUTE_MATERIALS[ready[0][0].key][0]}")
        else:
            log(f"{label} · 已达标并回到传火祭祀场")
    if job.demo:
        return tuple(demo_failures)
    if unfinished:
        raise IncompleteCampaign(unfinished)
    log("刷取完成，已回到传火祭祀场")
