"""Application state for the WebView2 launcher."""

from base64 import b64encode
from collections import deque
import json
from math import ceil
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
import winsound

from atlas_launch import StockPreview
from battle_recording import BATTLE_FRAMES, TIMELINE_FILES
from capture import APP_DIR, BASE, DATA, MATERIALS, Recorder, atomic_json, fit_candidate, read_user_json
from concord_route import (
    RECOVERY_ROUNDS, ROUTE_MODES as LEGACY_MODES, GameFocusLost, GameWindowUnavailable,
    RouteCancelled, RouteRepairError, RouteStop, RouteWindows, run_journaled,
)
from environment_check import inspect_environment, result as environment_result
from farm_campaign import DEFAULT_STALL_MINUTES, FarmJob, FarmRoute, FarmStalled, IncompleteCampaign
from farm_evidence import FarmSamples
from farm_progress import FarmProgress
from recording_storage import maintenance, plain, trim
from farm_time import TIMED_MODES, historical_farm_seconds
from hotkeys import ACTIONS, ShortcutState, key_name
from material_routes import (
    ROUTE_MATERIALS, prepare_reference, recorded_bonfire,
)
from replay_route import MAX_CLIP_SECONDS, ReplayPlan, latest_replay, recording_context, replay_metadata
from route_profiles import discover_defaults, mapping, profile_for
from sample_defaults import SCOPES, restore as restore_samples
from travel_route import fixed_routes


ROUTE_MODES = {
    "farm": "长期刷取",
    "replay": "双背刺回放",
    "loop": f"恢复循环 {RECOVERY_ROUNDS['loop']} 轮",
    "loop10": f"{RECOVERY_ROUNDS['loop10']} 轮连续试跑",
    **LEGACY_MODES,
}
CONCORD_MATERIAL = "约定之证（耳朵）"
AUTO_SHUTDOWN_SECONDS = 60
MAX_TIMER_MINUTES = 99_999
RECORD_REASONS = {
    "user_stop": "手动停止", "duration_limit": "到达时长上限", "focus_lost": "失去游戏焦点",
    "window_changed": "窗口位置、尺寸或 DPI 改变", "low_disk": "磁盘空间不足",
    "black_screen": "测试连续黑屏 2 秒", "black_screen_timeout": "连续黑屏 60 秒",
    "encoding_error": "编码或回读校验失败", "capture_error": "采集异常", "input_error": "输入监听异常",
}
MATERIAL_STATES = {
    "ready": "待试跑", "pending": "待你确认", "passed": "已通过",
    "failed": "未通过", "running": "试跑中断", "empty": "未录制", "missing": "录像已丢失",
    "testing": "试跑中",
}
PAGE_HINTS = {
    "home": "在游戏内按对应快捷键开始。",
    "materials": "选择材料和录像。",
    "demo": "每条路线先演示一轮，中断后最多重试一次。",
}
ROUTE_NOTICE_LABELS = {
    "coin_empty": "生锈硬币已用完",
    "coin_skipped": "硬币已跳过",
    "storage_full": "道具持有与收纳已满",
    "pickup_uncertain": "部分拾取待核对",
    "no_kills": "未识别到击杀，已调整路线",
    "route_deferred": "路线多次中断，已调整队列",
    "route_unavailable": "部分路线资料不可用，已跳过",
}
REPAIR_GUIDES = {
    "battle_missing": ("补战斗录像", "选该材料，按 {record} 录一轮，或选用已有的完整录像目录。"
                       "回到起点按 {trial} 试跑，现场核对后点「确认通过」。"),
    "battle_review": ("完成单次试跑", "回到录像起点，在游戏里按 {trial}。现场核对打怪、拾取和回火后点「确认通过」。"),
    "battle": ("检查战斗录像", "可选用另一个完整录像目录，或按 {record} 重录。"
               "开局选中螺旋剑残骸，录下选择「最后休息的营火」和复位，站稳两秒后按 {stop}。重录后按 {trial} 验收。"),
    "travel": ("检查目标营火", "确认对应营火已解锁。若提示参考损坏，请恢复程序的 navigation 目录。"),
    "samples": ("补充识别截图", "可在「高级设置」恢复默认识别样本。拾取需看清物品名和数量。换周目无需补图，漏记击杀时再补「+魂数」截图。"),
    "trial": ("复核起点和操作", "查看运行日志。回到同一营火站位和镜头，核对键位、装备和持握，再按 {trial} 单次试跑。"
              "自录路线的动作或复位有误时，按 {record} 重录后再验收。"),
    "hub": ("回到传火祭祀场", "手动传送到传火祭祀场，停在刚落地的位置，保持镜头，关闭菜单后重新启动。"),
    "game": ("恢复游戏窗口", "切回离线游戏，关闭菜单并确认游戏客户区是 1920×1080、DPI 96。"
             "使用小键盘快捷键前开启 Num Lock。"),
    "calibration": ("恢复画面校准资料", "重新解压完整分享包中的 data/vision_calibration_v1 目录，或恢复本机的原始校准录像，再重试。"),
    "files": ("检查记录目录", "检查应用目录可写且磁盘有剩余空间。查看运行日志里的文件路径，再重试。"),
    "counts": ("核对库存", "打开「数量与目标」，核对库存、已献和目标。"),
    "logs": ("查看中止位置", "打开本次目录或查看运行日志。按最后一条错误核对游戏状态，再启动原任务。"),
}
ROUTE_SETTING_REPAIRS = {"battle_missing", "battle_review", "battle", "travel", "samples", "trial"}


class LaunchController:
    def __init__(self, dpi_mode, recording_tab=False, *, defer_devices=False):
        self.mouse_pass = None
        self.events = queue.Queue()
        self.recorder = Recorder(self.notify, dpi_mode, defer_devices=defer_devices)
        self.device_issue = "设备尚未就绪。" if defer_devices else ""
        self._monitor_input = not defer_devices
        self.images_available = not defer_devices
        self._stop_pending = threading.Event()
        self.page = "materials" if recording_tab else "home"
        self.task = None
        self.inventory_session = 0
        self.inventory_focus = ""
        self.inventory_revision = 0
        self.inventory_picker = None
        self.inventory_preview = None
        self.inventory_error = ""
        self.unlimited_single = False
        self.running_unlimited = False
        self.closing = False
        self._closing_at = None
        self.route_thread = None
        self.route_mode = None
        self.pending_focus = None
        self.material_arm = None
        self.campaign_arm = None
        self.shutdown_at = None
        self.shutdown_reason = None
        self.stall_wait_until = None
        self.farm_watch = None
        self.environment_stop = None
        self.environment_thread = None
        self.environment_check = None
        self.active_material_trial = None
        self.path = self.image = None
        self.proof_count = 0
        self.confirmed_proof_count = 0
        self.seen_proofs = set()
        self.latest_proof = None
        self.data_root = DATA
        self.settings_path = BASE / "settings.json"
        self.state = "就绪"
        self.tone = "idle"
        self.step = PAGE_HINTS[self.page]
        self.progress = ""
        self.mode = "farm"
        self.replay_folder = latest_replay()
        self.material = next(iter(MATERIALS))
        self.target = str(MATERIALS[self.material])
        self.log = deque(maxlen=200)
        self.log_index = 0
        self.route_notices = {}
        self.repairs = []
        self.demo_excluded = set()
        self.demo_results = {}
        self.demo_retry = None
        self.settings = {}
        self.storage_issue = ""
        try:
            settings = read_user_json(self.settings_path)
            if not isinstance(settings, dict):
                raise ValueError("配置格式错误")
            self.settings = settings
            if self.settings.get("material") in MATERIALS:
                self.material = settings["material"]
                self.target = str(settings.get("remaining_target", MATERIALS[self.material]))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError, TypeError, RecursionError):
            self.settings = {}
            self.storage_issue = "settings.json 无法读取，已保护原文件。请关闭工具并核对配置或备份。"
        self.hotkey_error = ""
        try:
            self.recorder.shortcuts = ShortcutState(self.settings.get("hotkeys"))
        except ValueError as exc:
            self.recorder.shortcuts = ShortcutState()
            self.message("快捷键已回退", f"{exc} 本次使用默认键位，按 F10 停止。", "warning")
        self.recorder.shortcut_page = self.page
        self.defaults = discover_defaults(self.data_root, self.settings, ROUTE_MATERIALS)
        # Check existing user recordings once, never decode video on the UI poll loop.
        self.route_bonfires = {}
        for key in ROUTE_MATERIALS:
            self.check_route_bonfires(key, self.route_profile(key))
        selected = self.settings.get("material_route_selected")
        self.material_route = selected if isinstance(selected, str) and selected in ROUTE_MATERIALS else "concord"
        concord_default = self.target if self.material == CONCORD_MATERIAL else MATERIALS[CONCORD_MATERIAL]
        try:
            self.concord_remaining = int(self.settings.get("concord_remaining", concord_default))
            if not 0 <= self.concord_remaining <= 999:
                raise ValueError()
        except (ValueError, TypeError):
            self.concord_remaining = MATERIALS[CONCORD_MATERIAL]
        if self.material == CONCORD_MATERIAL:
            self.target = str(self.concord_remaining)

        self.endurance_folder = self.endurance_name = None
        reference = self.settings.get("endurance_reference")
        if isinstance(reference, dict):
            folder, name = reference.get("folder"), reference.get("name")
            if isinstance(folder, str) and folder.startswith("route_") and Path(folder).name == folder:
                self.endurance_folder = DATA / folder
                self.endurance_name = name if isinstance(name, str) and name else folder
        coin = self.settings.get("coin_reference")
        if not coin and (self.data_root / "coin_reference.png").is_file():
            coin = "data/coin_reference.png"
        self.coin_reference = self.load_reference_path(coin) if isinstance(coin, str) and coin else None
        self.farm_progress = FarmProgress(self.data_root / "farm_progress.json")
        if self.farm_progress.error:
            self.storage_issue = (self.storage_issue + " farm_progress.json 无法读取，已保留原账本。").strip()
        if defer_devices and not self.storage_issue:
            for path in (self.settings_path, self.farm_progress.path):
                try:
                    meta = path.lstat()
                    if not plain(path) or meta.st_nlink != 1 or not os.access(path, os.W_OK):
                        self.storage_issue = f"{path.name} 为只读文件或链接。请核对目录和写入权限。"
                        break
                except FileNotFoundError:
                    continue
                except OSError:
                    self.storage_issue = f"无法确认 {path.name} 的访问权限，已保留原文件。"
                    break
        try:
            self.farm_seconds = historical_farm_seconds(self.data_root)
        except (OSError, RecursionError, OverflowError):
            self.farm_seconds = 0
            self.storage_issue = (self.storage_issue + " 无法读取 data 目录的历史记录，请检查目录权限与文件。").strip()
        if self.storage_issue:
            self.device_issue = self.storage_issue
            self.message("只读模式", self.storage_issue, "warning")
        elif not defer_devices:
            maintenance(self.data_root, self.farm_progress)
        self.farm_started_at = None
        self.farm_duration = None
        self.farm_stop_at = None
        self.farm_stop_due = False
        self.farm_icons = {}
        for key in ROUTE_MATERIALS:
            self.refresh_farm_icon(key)

    def write_settings(self, settings):
        if self.storage_issue:
            raise PermissionError(self.storage_issue)
        atomic_json(self.settings_path, settings)

    @staticmethod
    def _check_writes(folder):
        """Exercise write, sync and replace using only throwaway sibling files."""
        if not plain(folder, True):
            raise PermissionError("目录不可用")
        paths = []
        try:
            for _ in range(2):
                with tempfile.NamedTemporaryFile(dir=folder, prefix=".ds3-check-", delete=False) as sample:
                    paths.append(Path(sample.name))
                    sample.write(b"check")
                    sample.flush()
                    os.fsync(sample.fileno())
            os.replace(*paths)
        finally:
            for path in paths:
                path.unlink(missing_ok=True)

    def activate_devices(self):
        if self.closing or self.storage_issue:
            return
        for folder, label in ((self.settings_path.parent, "配置目录"), (self.data_root, "data 目录")):
            try:
                self._check_writes(folder)
            except OSError as exc:
                self.storage_issue = f"{label}无法安全写入（{type(exc).__name__}）。请检查空间和写入权限。"
                self.device_issue = self.storage_issue
                self.message("只读模式", self.storage_issue, "warning")
                return
        component = "OpenCV 与 NumPy"
        try:
            import cv2
            import numpy
            if not callable(cv2.imdecode) or not callable(numpy.asarray):
                raise ImportError("不完整的图像库")
            self.images_available = True
            component = "mss"
            import mss.exception
            if not callable(mss.mss):
                raise ImportError("不完整的截图库")
            component = "键鼠监听"
            self.recorder.activate()
            self._monitor_input = True
            self.device_issue = ""
            if not self.farm_progress.snapshot()[1]:
                maintenance(self.data_root, self.farm_progress)
        except (ImportError, OSError, RuntimeError, AttributeError, ValueError) as exc:
            self.device_issue = (f"{component}不可用（{type(exc).__name__}）。可查看进度。"
                                 "请检查启动组件后重新打开。")
            self.message("操作已停用", self.device_issue, "warning")

    @property
    def idle(self):
        return (not self.storage_issue and self.task is None and self.material_arm is None and self.campaign_arm is None
                and self.shutdown_at is None
                and not self.closing and not self.recorder.busy)

    @property
    def keys(self):
        return self.recorder.shortcuts.labels

    @property
    def start_key(self):
        return self.keys["trial"]

    def open_hotkeys(self):
        if self.idle and self.stall_wait_until is None:
            self.task = "hotkeys"
            self.hotkey_error = ""
            self.recorder.shortcut_page = ""

    def close_hotkeys(self):
        if self.task == "hotkeys":
            self.task = None
            self.recorder.shortcut_page = self.page
            self.hotkey_error = ""

    def save_hotkeys(self, values):
        if self.task != "hotkeys" or self.closing:
            return
        try:
            if not isinstance(values, dict) or set(values) != set(ACTIONS):
                raise ValueError("请为所有操作设置快捷键。")
            shortcuts = ShortcutState(values)
            settings = {**self.settings, "hotkeys": shortcuts.values}
            self.write_settings(settings)
        except (OSError, ValueError) as exc:
            self.hotkey_error = f"未保存，原快捷键仍有效。{exc}"
            return
        self.settings = settings
        self.recorder.shortcuts = shortcuts
        self.close_hotkeys()
        self.repairs = [{**row, "instruction": REPAIR_GUIDES[row["area"]][1].format(**self.keys)}
                        for row in self.repairs]
        self.message("快捷键已保存", f"在游戏中按 {self.keys['stop']} 停止任务。", "success")

    @property
    def reference_locked(self):
        return self.mode in ("farm", "loop10")

    def load_reference_path(self, value):
        return self.settings_path.parent / value

    def store_reference_path(self, path):
        root = self.settings_path.parent
        return path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)

    def reference_name(self, folder):
        if folder == self.endurance_folder:
            return self.endurance_name
        return folder.name if folder else None

    @property
    def farm_stop_minutes(self):
        value = self.settings.get("farm_stop_minutes", 0)
        return value if type(value) is int and 0 <= value <= MAX_TIMER_MINUTES else 0

    @property
    def farm_stall_minutes(self):
        value = self.settings.get("farm_stall_minutes")
        return value if type(value) is int and 1 <= value <= MAX_TIMER_MINUTES else DEFAULT_STALL_MINUTES

    @property
    def window_on_top(self):
        return self.settings.get("window_on_top") is True

    def snapshot(self):
        reference = self.endurance_folder if self.reference_locked else self.replay_folder
        counts, pending = self.farm_progress.snapshot()
        for row in counts:
            row["icon"] = self.farm_icons.get(row["id"], "")
            row["shortcut"] = self.keys[row["id"]]
        if pending:
            # The active round is not presented as an outstanding reconciliation mid-run.
            pending = None if self.task == "route" else {**pending, "name": ROUTE_MATERIALS[pending["material"]][0]}
        routes = self.material_routes_snapshot()
        seconds = self.farm_seconds
        countdown, armed_key = None, None
        if self.campaign_arm is not None:
            job, deadline = self.campaign_arm
            countdown = max(0, ceil(deadline - time.monotonic()))
            armed_key = self.keys["demo" if job.demo else
                                  "all" if job.rotate_on_drop else job.routes[0].key]
        if self.farm_started_at is not None:
            seconds += time.monotonic() - self.farm_started_at
        return {
            "page": self.page, "mode": self.mode, "task": self.task, "idle": self.idle,
            "deviceIssue": self.device_issue,
            "imagesAvailable": self.images_available,
            "readOnly": bool(self.storage_issue),
            "state": self.state, "tone": self.tone, "step": self.step, "progress": self.progress,
            "keys": self.keys, "bindings": self.recorder.shortcuts.values, "hotkeyError": self.hotkey_error,
            "startKey": self.start_key, "canStop": (self.task not in (None, "counts", "hotkeys") or self.material_arm is not None
                                                   or self.campaign_arm is not None
                                                   or self.shutdown_at is not None
                                                   or self.stall_wait_until is not None) and not self.closing,
            "canFocus": self.pending_focus is not None and not self.closing,
            "material": self.material, "target": self.target,
            "reference": self.reference_name(reference) or "",
            "referenceId": reference.name if reference else "",
            "referenceLocked": self.reference_locked,
            "coinReference": self.coin_reference.name if self.coin_reference else "",
            "proofCount": self.proof_count, "confirmedProofCount": self.confirmed_proof_count,
            "concordRemaining": self.concord_remaining, "hasProof": self.latest_proof is not None,
            "path": str(self.path) if self.path is not None else "",
            "hasImage": self.image is not None,
            "log": list(self.log),
            "routeNotices": list(reversed(self.route_notices.values())),
            "materialRoutes": routes,
            "materialRoute": self.material_route,
            "materialArmed": self.material_arm is not None,
            "farmCounts": counts, "farmPending": pending, "farmError": self.farm_progress.error,
            "unlimitedSingle": self.unlimited_single,
            "inventory": ({"session": self.inventory_session, "revision": self.inventory_revision,
                           "focus": self.inventory_focus,
                           "busy": self.inventory_picker is not None, "preview": self.inventory_preview,
                           "error": self.inventory_error} if self.task == "counts" else None),
            "farmAllKey": self.keys["all"],
            "environmentCheck": self.environment_check,
            "windowOnTop": self.window_on_top,
            "farmSeconds": int(seconds),
            "farmTiming": self.farm_started_at is not None,
            "farmStopMinutes": self.farm_stop_minutes,
            "farmStopSeconds": (max(0, ceil(self.farm_stop_at - time.monotonic()))
                                if self.farm_stop_at is not None else None),
            "demoSelection": [row["id"] for row in routes if self.demo_ready(row)
                              and row["id"] not in self.demo_excluded],
            "demoResults": dict(self.demo_results),
            "demoRetry": self.demo_retry,
            "startCountdown": countdown, "armedKey": armed_key,
            "demoArmed": self.campaign_arm is not None and self.campaign_arm[0].demo,
            "repairs": self.repairs,
            "autoShutdown": self.settings.get("auto_shutdown") is True,
            "autoShutdownOnStall": self.settings.get("auto_shutdown_on_stall") is True,
            "farmStallMinutes": self.farm_stall_minutes,
            "farmNoKillSeconds": (int(self.farm_watch.seconds_without_kill())
                                  if self.farm_watch is not None and self.farm_watch.last_kill_at is not None else None),
            "shutdownReason": self.shutdown_reason,
            "stallWaitSeconds": (max(0, ceil(self.stall_wait_until - time.monotonic()))
                                 if self.stall_wait_until is not None else None),
            "shutdownSeconds": (max(0, ceil(self.shutdown_at - time.monotonic()))
                                if self.shutdown_at is not None else None),
        }

    def notify(self, kind, payload):
        self.events.put((kind, payload))

    def append_log(self, message, elapsed=None):
        stamp = time.strftime("%H:%M:%S") if elapsed is None else f"+{elapsed:.2f}s"
        self.log_index += 1
        self.log.append((self.log_index, stamp, message))

    def message(self, state, step, tone="idle"):
        self.state, self.step, self.tone = state, step, tone
        self.append_log(step)

    def add_repair(self, area, material=None, detail=""):
        label, instruction = REPAIR_GUIDES[area]
        instruction = instruction.format(**self.keys)
        name = ROUTE_MATERIALS[material][0] if material in ROUTE_MATERIALS else ""
        item = {"title": f"{name} · {label}" if name else label, "instruction": instruction,
                "detail": detail, "material": material, "area": area,
                "action": "materials" if area in ROUTE_SETTING_REPAIRS else "counts" if area == "counts" else ""}
        if item not in self.repairs:
            self.repairs = [*self.repairs, item]

    def explain_route_error(self, error, material=None, *, fallback="logs", detail=""):
        if isinstance(error, RouteRepairError):
            self.add_repair(error.area, error.material or material, detail)
        else:
            area = ("game" if isinstance(error, (GameFocusLost, GameWindowUnavailable))
                    else "files" if isinstance(error, OSError) else fallback)
            self.add_repair(area, material, detail)

    def open_repair_material(self, material):
        if self.idle and isinstance(material, str) and material in ROUTE_MATERIALS:
            self.select_page("materials")
            self.select_material_route(material)

    def select_page(self, page):
        if isinstance(page, str) and page in PAGE_HINTS and not self.closing and self.task != "hotkeys":
            if (self.material_arm is not None and page != "materials"
                    or self.campaign_arm is not None and page != self.page):
                self.stop()
            self.page = page
            self.recorder.shortcut_page = page
            if self.idle and self.state == "就绪":
                self.step = PAGE_HINTS[page]

    def select_mode(self, mode):
        if self.idle and mode in ROUTE_MODES:
            self.mode = mode

    def sample_path(self, key):
        return self.data_root / "farm_samples" / key

    def refresh_farm_icon(self, key):
        try:
            self.farm_icons[key] = b64encode((self.sample_path(key) / "icon.png").read_bytes()).decode("ascii")
        except OSError:
            self.farm_icons.pop(key, None)

    def clear_resolved_sample_repair(self, key):
        remaining = [r for r in self.repairs if r["area"] != "samples" or r["material"] != key]
        if len(remaining) == len(self.repairs):
            return
        import cv2
        import numpy as np

        try:
            FarmSamples(self.sample_path(key), cv2, np).load(material_id=key)
        except (RouteStop, OSError, ValueError, cv2.error):
            return
        self.repairs = remaining

    def save_farm_sample(self, kind, selected, *, slot=1, quantity=1):
        if (not self.images_available or not self.idle or self.page != "materials"
                or kind not in ("pickup", "kill") or not selected):
            return
        import cv2
        import numpy as np

        try:
            FarmSamples(self.sample_path(self.material_route), cv2, np).add(
                kind, Path(selected), slot=slot, quantity=quantity)
        except (RouteStop, OSError, ValueError, TypeError, cv2.error) as exc:
            self.message("样本保存失败", str(exc), "error")
        else:
            self.refresh_farm_icon(self.material_route)
            self.clear_resolved_sample_repair(self.material_route)
            result = "拾取截图已更新" if kind == "pickup" else "击杀截图已添加"
            self.message(result, ROUTE_MATERIALS[self.material_route][0], "success")

    def restore_sample_defaults(self, key, scopes):
        if (not self.images_available or not self.idle or self.page != "materials" or key != self.material_route
                or not isinstance(scopes, list) or not scopes or not all(item in SCOPES for item in scopes)):
            return
        try:
            with restore_samples(self.data_root, APP_DIR / "data", key, scopes) as (coin, backup):
                if coin is not None and coin != self.coin_reference:
                    self._save_coin_reference(coin)
        except (ValueError, OSError) as exc:
            self.message("恢复默认样本失败", str(exc), "error")
            return

        labels = []
        if "pickup" in scopes:
            self.refresh_farm_icon(key)
            labels.append("拾取")
        if "kill" in scopes:
            labels.append("击杀")
        if labels:
            labels = [ROUTE_MATERIALS[key][0] + "的" + "和".join(labels) + "计数"]
            self.clear_resolved_sample_repair(key)
        if coin is not None:
            labels.append("六条路线共用的硬币")
        detail = "、".join(labels) + "已恢复。"
        if backup is not None:
            detail += f"原样本已备份到 data/sample_backups/{backup.name}。"
        self.message("已恢复默认识别样本", detail, "success")

    def set_unlimited_single(self, enabled):
        if self.idle and type(enabled) is bool:
            self.unlimited_single = enabled

    def accept_atlas(self, report, material):
        """Respond without changing an active job, pending start, or unsaved draft."""
        if self.task == "counts" and not self.closing:
            return 5 if report is not None else 2
        if not self.idle or self.pending_focus is not None:
            return 3
        if report is not None:
            self.open_counts()
            self.inventory_focus = material
            self.inventory_preview = report
            self.inventory_revision += 1
        return 2

    def open_counts(self):
        if self.idle and self.pending_focus is None:
            self.task = "counts"
            self.inventory_session += 1
            self.inventory_focus = ""
            self.inventory_error = ""

    def cancel_counts(self):
        if self.task == "counts":
            if self.inventory_picker:
                self.inventory_picker.close()
            self.inventory_picker = self.inventory_preview = None
            self.inventory_focus = ""
            self.inventory_error = ""
            self.task = None

    def request_inventory(self):
        if self.task != "counts" or self.inventory_picker or self.closing:
            return
        self.inventory_error = ""
        try:
            self.inventory_picker = StockPreview(APP_DIR)
        except OSError as exc:
            self.inventory_error = str(exc)

    def check_inventory(self):
        picker = self.inventory_picker
        if picker is None or not picker.finished.is_set():
            return
        picker.close()
        self.inventory_picker = None
        if picker.report is not None:
            self.inventory_revision += 1
            self.inventory_preview = picker.report
        self.inventory_error = picker.error or ("本次已取消，仍显示上次预览。" if (
            picker.report is None and self.inventory_preview is not None) else "")

    def save_farm_counts(self, payload):
        editing = self.task == "counts"
        if (not isinstance(payload, dict) or self.closing or self.inventory_picker
                or (not editing and (not self.idle or "session" in payload))):
            return
        if editing:
            if (type(payload.get("session")) is not int or type(payload.get("revision")) is not int
                    or payload["session"] != self.inventory_session or payload["revision"] != self.inventory_revision):
                self.inventory_error = "预览已变化，请核对后再保存。"
                return
            if self.inventory_preview is not None:
                if (payload.get("confirm") is not True or type(payload.get("slot")) is not int or
                        not any(c["slot"] == payload["slot"] for c in self.inventory_preview["players"])):
                    self.inventory_error = "请选择角色并确认差异。"
                    return
            if self.farm_progress.snapshot()[1] and payload.get("reconcile") is not True:
                self.inventory_error = "有中断轮次，请先核对拾取，避免重复计数。"
                return
            rows = payload.get("rows")
            if not isinstance(rows, dict) or any(not isinstance(row, dict) or
                    row.keys() != {"bag", "box", "offered", "target"} for row in rows.values()):
                self.inventory_error = "请核对库存、已献和目标。"
                return
        try:
            self.farm_progress.edit(payload.get("rows"), reconcile=payload.get("reconcile") is True)
        except (RouteStop, OSError) as exc:
            self.inventory_error = str(exc)
            self.message("数量未保存", str(exc), "error")
        else:
            self.cancel_counts()
            self.message("数量已保存", "已更新库存和目标。", "success")

    def start_environment_check(self, selected=None):
        if self.device_issue or not self.idle:
            return
        if selected is not None and (not isinstance(selected, list) or not selected or
                                     not all(isinstance(k, str) and k in ROUTE_MATERIALS for k in selected)):
            self.message("请选择路线", "至少勾选一条要检查的路线。", "warning")
            return
        entries = {key: self.material_entry(key, active_only=True) for key in ROUTE_MATERIALS
                   if selected is None or key in selected}
        manual = frozenset(k for k, e in entries.items() if e.get("auto_loadout") is False)
        references = {key: self.material_path(entry, "reference") for key, entry in entries.items()
                      if key not in manual}
        stopped = self.environment_stop = self.recorder.route_stop = threading.Event()
        self.task = "environment"
        self.environment_check = {"running": True, "step": "正在等待游戏画面，请切回魂3。",
                                  "selected": list(entries), "rows": []}
        self.environment_thread = threading.Thread(target=self.run_environment_check,
                                                   args=(references, self.coin_reference, stopped, manual), daemon=True)
        try:
            self.environment_thread.start()
        except RuntimeError as exc:
            self.notify("environment_done", (stopped, [environment_result("环境检查", "warning", str(exc))]))

    def run_environment_check(self, references, coin, stopped, manual=()):
        def progress(step):
            self.notify("environment_step", (stopped, step))

        try:
            rows = inspect_environment(references, coin, stopped, self.recorder.input_listener, progress,
                                       manual=manual)
        except Exception as exc:
            rows = [environment_result("环境检查", "warning", f"检查未完成。{exc} 如已切换槽位，请手动核对。")]
        self.notify("environment_done", (stopped, rows))

    def cancel_environment_check(self):
        if self.environment_stop is not None:
            self.environment_stop.set()
            self.environment_check = {**self.environment_check, "step": "正在停止环境检查。"}

    def set_farm_stop_minutes(self, minutes):
        self._save_timer("farm_stop_minutes", minutes, minimum=0, current=self.farm_stop_minutes)

    def set_farm_stall_minutes(self, minutes):
        if self.stall_wait_until is None:
            self._save_timer("farm_stall_minutes", minutes, minimum=1, current=self.farm_stall_minutes)

    def _save_timer(self, key, minutes, *, minimum, current):
        if (not self.idle or type(minutes) is not int or not minimum <= minutes <= MAX_TIMER_MINUTES
                or minutes == current):
            return
        settings = {**self.settings, key: minutes}
        try:
            self.write_settings(settings)
        except OSError as exc:
            self.message("定时设置未保存", str(exc), "error")
        else:
            self.settings = settings

    def set_window_on_top(self, enabled):
        settings = {**self.settings, "window_on_top": enabled}
        self.write_settings(settings)
        self.settings = settings

    def set_auto_shutdown(self, enabled, *, on_stall=False):
        if self.closing or type(enabled) is not bool:
            return
        key = "auto_shutdown_on_stall" if on_stall else "auto_shutdown"
        if not enabled and (self.shutdown_reason == key or (on_stall and self.stall_wait_until is not None)):
            self.cancel_shutdown()
        settings = {**self.settings, key: enabled}
        # A failed disk write must never leave a cancelled shutdown armed.
        if not enabled:
            self.settings = settings
            if on_stall and self.farm_watch is not None:
                self.farm_watch.shutdown_enabled = False
        self.write_settings(settings)
        self.settings = settings
        if on_stall and self.farm_watch is not None:
            self.farm_watch.shutdown_enabled = enabled

    def schedule_shutdown(self, key):
        if not self.closing and not self.device_issue and self.settings.get(key) is True:
            self.shutdown_reason = key
            self.shutdown_at = time.monotonic() + AUTO_SHUTDOWN_SECONDS

    def cancel_shutdown(self):
        if self.stall_wait_until is not None:
            self.stall_wait_until = None
            self.append_log("已取消本次异常关机等待。")
        if self.shutdown_at is not None:
            stalled = self.shutdown_reason == "auto_shutdown_on_stall"
            self.shutdown_at = None
            self.shutdown_reason = None
            if stalled:
                self.message("刷取已停止", f"连续 {self.farm_stall_minutes} 分钟未识别到击杀，已取消本次异常关机。", "warning")
            else:
                self.message("刷取目标已达成", "已取消本次自动关机。", "success")

    def check_shutdown(self):
        if self.device_issue:
            self.cancel_shutdown()
            return
        if self.stall_wait_until is not None:
            if not self.idle or self.settings.get("auto_shutdown_on_stall") is not True:
                self.cancel_shutdown()
            elif time.monotonic() >= self.stall_wait_until:
                self.stall_wait_until = None
                self.schedule_shutdown("auto_shutdown_on_stall")
        if self.shutdown_at is None or time.monotonic() < self.shutdown_at:
            return
        if self.closing or self.task is not None or self.settings.get(self.shutdown_reason) is not True:
            self.cancel_shutdown()
            return
        self.shutdown_at = None
        self.shutdown_reason = None
        try:
            exe = Path(os.environ["SystemRoot"]) / "System32" / "shutdown.exe"
            subprocess.run([str(exe), "/s", "/t", "0"], check=True, timeout=5,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        except (KeyError, OSError, subprocess.SubprocessError) as exc:
            self.message("自动关机失败", str(exc), "error")

    def arm_campaign(self, selected=None, *, verify=False):
        if self.device_issue or not self.idle or (selected is not None and selected not in ROUTE_MATERIALS):
            return
        if verify or self.page != "home":
            return
        job = self._prepare_campaign(selected, verify=verify)
        if job is None:
            return
        self.arm_campaign_job(job, self.keys[selected or "all"])

    def arm_campaign_job(self, job, key):
        self.cancel_shutdown()
        self.campaign_arm = (job, time.monotonic() + 15)
        start_at = "切回游戏"
        skipped = "、".join(ROUTE_MATERIALS[i.material][0] for i in getattr(job, "unavailable", ()))
        detail = f"资料不全，先跳过{skipped}。" if skipped else ""
        self.message("等待启动", f"{detail}{start_at}，15 秒内按 {key} 开始。", "active")

    @staticmethod
    def demo_ready(row):
        return row["activeReady"]

    def select_demo_route(self, value):
        if self.page != "demo" or not self.idle or not isinstance(value, dict):
            return
        key, enabled = value.get("id"), value.get("selected")
        if isinstance(key, str) and key in ROUTE_MATERIALS and type(enabled) is bool:
            if enabled:
                self.demo_excluded.discard(key)
            else:
                self.demo_excluded.add(key)

    def prepare_demo(self):
        ready = {row["id"] for row in self.material_routes_snapshot() if self.demo_ready(row)}
        selected = ready - self.demo_excluded
        if not selected:
            self.repairs = []
            self.message("演示未开始", "请至少勾选一条可演示的路线。" if ready
                         else "请到「路线设置」完成单次试跑。", "warning")
            return
        return self._prepare_campaign(selected, verify=False, demo=True)

    def arm_demo(self):
        if not self.device_issue and self.page == "demo" and self.idle:
            job = self.prepare_demo()
            if job is not None:
                self.arm_campaign_job(job, self.keys["demo"])

    def _prepare_campaign(self, selected, *, verify, demo=False):
        self.repairs = []
        if verify:
            return
        farming = not demo
        unlimited = farming and selected is not None and self.unlimited_single
        if farming and self.farm_progress.error:
            self.message("刷取未开始", self.farm_progress.error, "warning")
            self.add_repair("files")
            return
        rows = {row["id"]: row for row in self.farm_progress.snapshot()[0]} if farming else {}
        selection = selected if demo else (selected,) if selected is not None else ROUTE_MATERIALS
        routes, missing, unavailable = [], [], []
        for key, (name, _, _) in ROUTE_MATERIALS.items():
            if key not in selection:
                continue
            if farming and not unlimited:
                remaining = rows[key]["remaining"]
                if remaining is None:
                    missing.append(f"{name}缺背包数量")
                    self.add_repair("counts")
                    continue
                if remaining == 0:
                    continue
            entry = self.material_entry(key, active_only=True)
            battle = self.material_path(entry, "reference")
            paths = self.material_travel_folders(key)
            samples = self.sample_path(key)
            needs = []
            if not entry and self.has_material_reference(
                    self.material_path(self.material_entry(key), "reference"), battle=True):
                needs.append("单次试跑验收")
                self.add_repair("battle_review", key)
            elif not self.has_material_reference(battle, battle=True):
                needs.append("战斗录像")
                self.add_repair("battle_missing", key)
            elif entry.get("status") != "passed":
                needs.append("单次试跑验收")
                self.add_repair("battle_review", key)
            if farming and not all((samples / f).is_file() for f in ("name.png", "icon.png")):
                needs.append("拾取样本")
                self.add_repair("samples", key)
            if needs:
                reason = f"{name}缺" + "、".join(needs)
                missing.append(reason)
                first = next(item for item in self.repairs if item["material"] == key)
                unavailable.append(RouteRepairError(reason, first["area"], key))
            else:
                routes.append(FarmRoute(key, battle, paths, samples,
                                        auto_loadout=entry.get("auto_loadout") is not False,
                                        approved_custom=self.route_profile(key)["active"] == "custom"))
        # Only one-click farming can run a subset. Unknown counts still
        # require confirmation. Never substitute a different single route.
        partial = farming and selected is None and routes and len(unavailable) == len(missing)
        if missing and not partial:
            self.message("准备不足", "。".join(missing), "warning")
            return
        if not routes:
            self.message("目标已达成", "所选材料已达标。", "success")
            return
        hub = routes[0].travel["inbound"]
        return FarmJob(tuple(routes), hub, self.farm_progress if farming else None,
                       self.coin_reference,
                       rotate_on_drop=farming and selected is None, demo=demo, unlimited=unlimited,
                       unavailable=tuple(unavailable))

    def start_campaign(self, *, verify=False, selected=None):
        if self.device_issue:
            return
        if verify:
            return
        demo = self.page == "demo" and selected is None
        if not demo and self.page != "home":
            return
        job = self.campaign_arm[0] if self.campaign_arm is not None else None
        if job is None and not self.idle:
            return
        if job is not None:
            armed_selection = None if job.rotate_on_drop else job.routes[0].key
            if job.demo != demo or (not demo and armed_selection != selected):
                return
        mode = "campaign_demo" if demo else "campaign"
        try:
            windows = RouteWindows()
            info = windows.current()
            if info is None:
                if self.campaign_arm is not None:
                    key = self.keys["demo" if demo else selected or "all"]
                    self.message("游戏未在前台", f"已收到 {key}。请切回游戏再按一次。", "warning")
                return
            if job is None:
                job = (self.prepare_demo() if demo else
                       self._prepare_campaign(selected, verify=False))
                if job is None:
                    return
            self.campaign_arm = None
            self.route_mode = mode
            if demo:
                self.demo_results.clear()
                self.demo_retry = None
            self.farm_watch = getattr(job, "watch", None) if mode == "campaign" else None
            if self.farm_watch is not None:
                self.farm_watch.stall_minutes = self.farm_stall_minutes
                self.farm_watch.shutdown_enabled = self.settings.get("auto_shutdown_on_stall") is True
            self.running_unlimited = getattr(job, "unlimited", False) is True
            self.recorder.route_stop = threading.Event()
            self.begin("route", "正在核对传火祭祀场起点")
            manual = [ROUTE_MATERIALS[r.key][0] for r in getattr(job, "routes", ())
                      if getattr(r, "auto_loadout", True) is False]
            if manual:
                self.append_log(f"手动配装 · {'、'.join(manual)}。换图或复活后沿用当时的武器、持握和法术。")
            self.start_route_worker(windows, info, mode, job)
        except (OSError, RuntimeError) as exc:
            self.campaign_arm = None
            if self.task:
                self.finish_route(exc)
            else:
                operation = "演示" if demo else "刷取"
                self.message(f"无法开始{operation}", str(exc), "error")
                self.explain_route_error(exc, fallback="game")

    def select_material(self, material):
        if self.idle and material in MATERIALS and material != self.material:
            self.material = material
            self.target = str(self.concord_remaining if material == CONCORD_MATERIAL else MATERIALS[material])

    def set_target(self, target):
        if not self.idle or not isinstance(target, str) or target == self.target:
            return
        try:
            value = int(target)
            if not 0 <= value <= 999:
                raise ValueError()
        except ValueError:
            self.message("设置有误", "剩余数量请输入 0 至 999 的整数。", "error")
            return
        self.save_target(value)

    def save_target(self, target):
        remaining = target if self.material == CONCORD_MATERIAL else self.concord_remaining
        settings = {**self.settings, "material": self.material, "remaining_target": target,
                    "concord_remaining": remaining}
        try:
            self.write_settings(settings)
        except OSError as exc:
            self.message("无法保存设置", str(exc), "error")
            return False
        self.settings = settings
        self.target = str(target)
        self.concord_remaining = remaining
        return True

    def record_proof(self, screenshot, confirmed):
        receipts = self.settings.get("concord_receipts", [])
        receipt = screenshot.relative_to(self.data_root).as_posix() if screenshot.is_relative_to(self.data_root) else None
        if receipt in receipts:
            return
        if screenshot not in self.seen_proofs:
            self.seen_proofs.add(screenshot)
            self.proof_count += 1
            self.latest_proof = screenshot
        if not confirmed:
            return
        try:
            if receipt is None or not screenshot.is_file():
                raise OSError("找不到拾取截图")
            self.farm_progress.credit_legacy_concord(receipt)
            remaining = max(0, self.concord_remaining - 1)
            settings = {**self.settings, "concord_remaining": remaining, "concord_receipts": [*receipts, receipt]}
            if self.settings.get("material", CONCORD_MATERIAL) == CONCORD_MATERIAL:
                settings["remaining_target"] = remaining
            self.write_settings(settings)
        except OSError as exc:
            self.append_log(f"约定之证未记入剩余数量，请核对拾取截图。{exc}")
            return
        self.settings = settings
        self.concord_remaining = remaining
        if self.material == CONCORD_MATERIAL:
            self.target = str(remaining)
        self.confirmed_proof_count += 1
        self.append_log(f"约定之证已记入 1 个，还差 {remaining} 个。")

    def saved_material_routes(self):
        routes = self.settings.get("material_routes")
        return routes if isinstance(routes, dict) else {}

    def route_profile(self, key):
        return profile_for(self.settings, self.defaults, key, self.settings_path.parent)

    def material_entry(self, key, *, active_only=False):
        """The route editor and trial target the candidate until it is approved."""
        profile = self.route_profile(key)
        if profile["draft"] and not active_only:
            return profile["draft"]
        return profile.get(profile["active"], {})

    def check_route_bonfires(self, key, profile):
        for slot in ("draft", "custom"):
            folder = self.material_path(profile[slot], "reference")
            if folder and folder not in self.route_bonfires and self.has_material_reference(folder, battle=True):
                self.route_bonfires[folder] = recorded_bonfire(folder, key)

    def save_profile(self, key, profile):
        # The environment report describes active loadouts, never drafts or trial logs.
        previous = self.material_entry(key, active_only=True)
        # One atomic write for both slots, the candidate and the legacy view.
        profiles = mapping(self.settings.get("route_profiles"))
        entry = profile.get(profile["active"], {})
        if not self.save_material_settings(
                route_profiles={**profiles, key: profile},
                material_routes={**self.saved_material_routes(), key: entry}):
            return False
        self.check_route_bonfires(key, profile)
        if (previous.get("reference") != entry.get("reference")
                or (previous.get("auto_loadout") is False) != (entry.get("auto_loadout") is False)):
            self.demo_results.pop(key, None)
            if self.environment_check and key in self.environment_check.get("selected", ROUTE_MATERIALS):
                self.environment_check = None
        return True

    def rebind_material(self, key, profile, command):
        """Move one user slot and both legacy projections in a single settings write."""
        source = "draft" if profile["draft"] else profile["active"]
        if source not in ("draft", "custom"):
            return
        entry = profile[source]
        folder = self.material_path(entry, "reference")
        target = self.route_bonfires.get(folder)
        if (not target or target == key or target != command.get("target")
                or folder.name != command.get("reference")):
            return
        if not self.has_material_reference(folder, battle=True) or recorded_bonfire(folder, key) != target:
            self.route_bonfires.pop(folder, None)
            self.message("改绑未执行", "起点已变化或无法核对，请重新选择录像。", "warning")
            return
        dest = self.route_profile(target)
        name, _, location = ROUTE_MATERIALS[target]
        if dest["draft"]:
            self.message("改绑未执行", f"{name}还有一段试录，请先确认或放弃。原录像和设置已保留。", "warning")
            return
        if source == "custom":
            profile.update(active="default" if profile["default"] else "", custom={}, custom_legs={})
        else:
            profile["draft"] = {}
        moved = dict(entry)
        if moved.get("status") == "passed" and not dest["custom"]:
            dest.update(active="custom", custom=moved)
            detail = "首页和演示已启用这段录像。"
        else:
            if moved.get("status") == "passed":
                moved.update(status="pending", detail="确认通过后替换原自定义路线。")
            dest["draft"] = moved
            detail = ("请确认通过后再启用，原路线仍保留。" if moved.get("status") == "pending"
                      else f"回到起点按 {self.start_key} 试跑，确认后启用。")
        updates = {key: profile, target: dest}
        routes = {k: p.get(p["active"], {}) for k, p in updates.items()}
        if not self.save_material_settings(
                route_profiles={**mapping(self.settings.get("route_profiles")), **updates},
                material_routes={**self.saved_material_routes(), **routes}, material_route_selected=target):
            return
        self.material_route = target
        self.environment_check = None
        for changed in updates:
            self.demo_results.pop(changed, None)
        self.repairs = []
        self.message(f"已改绑到{name}", f"{location} · {detail}", "success")

    def edit_route(self, value):
        if (not self.idle or self.page != "materials" or not isinstance(value, dict)
                or value.get("id") != self.material_route):
            return
        key = self.material_route
        profile = self.route_profile(key)
        action = value.get("action")
        active = profile["active"]
        if action == "rebind":
            return self.rebind_material(key, profile, value)
        if action == "discard" and profile["draft"]:
            profile["draft"] = {}
            message = "已放弃试录，原录像文件仍保留。"
        elif action in ("default", "custom"):
            if profile["draft"]:
                self.message("正在试录", "先确认或放弃本次试录，再切换路线。", "warning")
                return
            entry = profile[action]
            if entry.get("status") != "passed" or not self.has_material_reference(
                    self.material_path(entry, "reference"), battle=True):
                self.message("路线暂不可用", "请恢复随附路线资料或重新录制自定义路线。", "warning")
                return
            profile["active"] = action
            message = "已恢复默认路线，自定义录像仍保留。" if action == "default" else "已启用自定义路线。"
        elif action == "auto" and type(value.get("enabled")) is bool:
            slot = "draft" if profile["draft"] else active
            if slot not in ("draft", "custom"):
                return
            profile[slot] = {**profile[slot], "auto_loadout": value["enabled"]}
            message = ("按录像恢复开局配装。" if value["enabled"] else
                       "手动配装，换图或复活后请留意武器、持握和法术。")
        else:
            return
        if self.save_profile(key, profile):
            self.repairs = []
            self.message(ROUTE_MATERIALS[key][0], message, "success")

    def material_path(self, entry, field):
        value = entry.get(field)
        return self.load_reference_path(value) if isinstance(value, str) and value else None

    def latest_material_attempt(self, entry):
        recent = entry.get("last_trial")
        return self.material_path(recent, "path") if isinstance(recent, dict) else self.material_path(entry, "attempt")

    @staticmethod
    def has_material_reference(reference, *, battle=False):
        return (reference is not None and all((reference / name).is_file() for name in TIMELINE_FILES)
                and ((reference / "route.avi").is_file() or (battle and (reference / BATTLE_FRAMES).is_file())))

    def material_routes_snapshot(self):
        entries = []
        for key, (label, _, location) in ROUTE_MATERIALS.items():
            profile = self.route_profile(key)
            active = profile["active"]
            current = profile.get(active, {})
            entry = profile["draft"] or current
            reference = self.material_path(entry, "reference")
            attempt = self.latest_material_attempt(entry)
            available = self.has_material_reference(reference, battle=True)
            status = entry.get("status", "ready")
            if not isinstance(status, str) or status not in MATERIAL_STATES:
                status = "ready"
            if not available:
                status = "missing" if reference else "empty"
            if self.active_material_trial and key == self.active_material_trial[0]:
                status = "testing"
            active_reference = self.material_path(current, "reference")
            detected = self.route_bonfires.get(reference) if available else None
            active_detected = self.route_bonfires.get(active_reference) if active == "custom" else None
            active_ready = current.get("status") == "passed" and (
                available if current is entry else self.has_material_reference(active_reference, battle=True))
            detail = entry.get("detail") or ""
            recent = entry.get("last_trial")
            if isinstance(recent, dict) and recent.get("detail"):
                detail = f"最近试跑 · {recent['detail']}"
            # Old settings can still refer to the retired replay viewer.
            if "看试跑录像" in str(detail) or "查看录像核对" in str(detail):
                detail = "试跑完成，请根据现场表现确认。" if status == "pending" else ""
            entries.append({
                "id": key, "name": label, "location": location, "reference": reference.name if reference else "",
                "active": active, "activeReady": active_ready, "draft": bool(profile["draft"]),
                "activeReference": active_reference.name if active_reference else "",
                "mismatch": detected if detected != key else None,
                "activeMismatch": active_detected if active_detected != key else None,
                "hasDefault": bool(profile["default"]), "hasCustom": bool(profile["custom"]),
                "autoLoadout": entry.get("auto_loadout") is not False,
                "activeAuto": current.get("auto_loadout") is not False,
                "available": available, "status": status,
                "label": MATERIAL_STATES[status], "detail": str(detail),
                "hasAttempt": attempt is not None and (attempt / "run.jsonl").is_file(),
            })
        return entries

    def material_travel_folders(self, key):
        return fixed_routes(key)

    def save_material_settings(self, **updates):
        settings = {**self.settings, **updates}
        try:
            self.write_settings(settings)
        except OSError as exc:
            self.message("无法保存材料路线", str(exc), "error")
            return False
        self.settings = settings
        return True

    def save_material_entry(self, key, entry):
        profile = self.route_profile(key)
        if entry.get("status") == "passed":
            if (not profile["draft"] and profile["active"] == "default"
                    and entry.get("reference") == profile["default"].get("reference")):
                profile["default"] = entry
            else:
                profile.update(active="custom", custom=entry, draft={})
        else:
            profile["draft"] = entry
        return self.save_profile(key, profile)

    def select_material_route(self, key):
        if self.idle and self.page == "materials" and isinstance(key, str) and key in ROUTE_MATERIALS:
            if key != self.material_route and self.save_material_settings(material_route_selected=key):
                self.material_route = key

    def select_material_reference(self, selected):
        if selected and self.idle and self.page == "materials":
            self.set_material_reference(self.material_route, Path(selected))

    def set_material_reference(self, key, folder):
        if not self.images_available:
            return False
        import cv2
        import numpy as np

        self.repairs = []
        hints = []
        try:
            prepare_reference(folder, key, cv2, np, hints=hints)
        except RouteStop as exc:
            self.message("材料录像不可用", str(exc), "error")
            self.explain_route_error(exc, key, fallback="battle")
            return
        previous = self.material_entry(key)
        stored = self.store_reference_path(folder)
        same = previous.get("reference") == stored
        entry = {"reference": stored, "status": "ready"}
        if hints:
            entry["detail"] = "、".join(hints) + "。可直接试跑，效果由你确认。"
        if not same and not self.save_material_entry(key, entry):
            return
        self.message("参考录像已选定" if same else "材料录像已保存",
                     (entry.get("detail") or f"{ROUTE_MATERIALS[key][0]}已就绪。") + f"回到录像起点按 {self.start_key} 试跑。",
                     "warning" if hints else "success")

    def arm_material_trial(self):
        if self.device_issue or not self.idle or self.page != "materials":
            return
        key = self.material_route
        folder = self.material_path(self.material_entry(key), "reference")
        if not self.has_material_reference(folder, battle=True):
            self.repairs = []
            self.message("参考录像不可用", "请先录制或选择该材料的一轮参考录像。", "error")
            self.add_repair("battle_missing", key)
            return
        self.material_arm = (key, folder, time.monotonic() + 15)
        self.message("等待游戏前台", f"切回离线游戏，15 秒内在原站位按 {self.start_key} 开始单次试跑。", "active")

    def start_material_trial(self):
        if self.device_issue:
            return
        if self.page != "materials":
            return
        if self.material_arm is None:
            if not self.idle:
                return
            key = self.material_route
            folder = self.material_path(self.material_entry(key), "reference")
        else:
            key, folder, _ = self.material_arm
        try:
            windows = RouteWindows()
            info = windows.current()
            if info is None:
                if self.material_arm is not None:
                    self.message("游戏未在前台", f"请切回游戏再按 {self.start_key}。", "warning")
                return
        except (OSError, RouteStop) as exc:
            self.material_arm = None
            self.repairs = []
            self.message("无法开始试跑", str(exc), "error")
            self.explain_route_error(exc, key, fallback="game")
            return
        self.material_arm = None
        if not self.has_material_reference(folder, battle=True):
            self.repairs = []
            self.message("参考录像不可用", "请先录制或选择该材料的一轮参考录像。", "error")
            self.add_repair("battle_missing", key)
            return
        if not fit_candidate(info):
            self.repairs = []
            self.message("游戏窗口规格不符", "请使用 1920×1080、DPI 96 的游戏客户区。", "error")
            self.add_repair("game", key)
            return
        # The running state is already visible in the snapshot. Save only the result.
        self.active_material_trial = (key, folder)
        self.route_mode = "material_trial"
        self.recorder.route_stop = threading.Event()
        self.begin("route", f"{ROUTE_MATERIALS[key][0]} · 正在核对参考录像和起点")
        try:
            self.start_route_worker(windows, info, self.route_mode, (key, folder))
        except (OSError, RuntimeError) as exc:
            self.finish_route(exc)

    def finish_material_trial(self, error, cancelled):
        key, reference = self.active_material_trial
        self.active_material_trial = None
        if error:
            self.explain_route_error(error, key, fallback="trial")
            error = str(error)
        prior = self.material_entry(key)
        if self.material_path(prior, "reference") != reference:
            self.message("试跑记录未应用", "当前路线已经更换，请试跑新路线。", "warning")
            return
        path = self.store_reference_path(self.path) if self.path else None
        if error or cancelled:
            if prior.get("status") != "passed":
                entry = {**prior, "status": "failed", "detail": error or "试跑已取消。", "attempt": path}
                if not self.save_material_entry(key, entry):
                    return
            elif error and path:
                # Keep the approved route and its original acceptance, but link to the failed run.
                if not self.save_material_entry(key, {**prior, "last_trial": {"path": path, "detail": error}}):
                    return
            self.message("试跑未通过" if error else "试跑已停止", error or "已按要求停止。", "error" if error else "idle")
            return
        if prior.get("status") == "passed":
            detail = "试跑完成，已启用的路线保持不变。"
            if self.save_material_entry(key, {**prior, "last_trial": {"path": path, "detail": detail}}):
                self.message("试跑完成", detail, "success")
            return
        # Completion belongs to this draft. Supporting logs may expire independently.
        entry = {**prior, "status": "pending", "attempt": path}
        entry.pop("detail", None)
        entry.pop("last_trial", None)
        if self.save_material_entry(key, entry):
            self.message("待你确认", "试跑结束。现场表现符合预期就点「确认通过」。", "success")

    def confirm_material_trial(self, approved):
        if not self.idle or self.page != "materials":
            return
        key = self.material_route
        entry = self.material_entry(key)
        reference = self.material_path(entry, "reference")
        if entry.get("status") != "pending":
            return
        if approved and not self.has_material_reference(reference, battle=True):
            self.message("无法确认通过", "战斗路线资料已丢失，请重新选择或录制。", "error")
            self.add_repair("battle_missing", key)
            return
        detail = (f"{ROUTE_MATERIALS[key][0]} · 首页和演示已启用自定义路线。"
                  if approved else "试录未通过，原路线不变。")
        if self.save_material_entry(key, {**entry, "status": "passed" if approved else "failed", "detail": detail}):
            self.message("已通过" if approved else "未通过", detail, "success" if approved else "warning")

    def select_reference(self, selected):
        if not selected or not self.idle or self.reference_locked:
            return
        folder = Path(selected)
        try:
            replay_metadata(folder)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.message("参考录像不可用", str(exc), "error")
        else:
            self.replay_folder = folder

    def _save_coin_reference(self, screenshot):
        settings = {**self.settings, "coin_reference": self.store_reference_path(screenshot)}
        self.write_settings(settings)
        self.settings, self.coin_reference = settings, screenshot
        self.environment_check = None

    def select_coin_reference(self, selected):
        if not selected or not self.idle:
            return
        screenshot = Path(selected)
        try:
            if screenshot.suffix.lower() != ".png" or not screenshot.is_file():
                raise ValueError("请选择当前选中生锈硬币时保存的 PNG 游戏截图")
            self._save_coin_reference(screenshot)
        except (OSError, ValueError) as exc:
            self.message("硬币截图不可用", str(exc), "error")
            return
        self.message("硬币截图已更新", "六条路线共用这张截图。请保留原文件。", "success")

    def open_record(self, kind):
        entry = self.material_entry(self.material_route)
        attempt = self.latest_material_attempt(entry)
        _, pending = self.farm_progress.snapshot()
        pending_path = None
        if pending:
            value = next(iter(pending.get("evidence") or ()), pending["id"])
            candidate = (self.data_root / value).resolve()
            if candidate.is_relative_to(self.data_root.resolve()):
                pending_path = candidate
        path = {"image": self.image, "proof": self.latest_proof, "farm_pending": pending_path,
                "directory": self.path, "all": DATA, "material_attempt": attempt}.get(kind)
        if path is None or not path.exists():
            self.message("记录暂不可用", "该文件或目录还未生成。", "warning")
            return
        try:
            os.startfile(str(path))
        except OSError as exc:
            self.message("无法打开记录", str(exc), "error")

    def begin(self, task, text):
        self.cancel_shutdown()
        self.task = task
        if task == "route" and self.route_mode in TIMED_MODES:
            self.farm_started_at = time.monotonic()
            self.farm_duration = None
            if self.route_mode == "campaign" and self.farm_stop_minutes:
                self.farm_stop_at = self.farm_started_at + 60 * self.farm_stop_minutes
        self.path = None
        self.image = None
        self.progress = ""
        self.log.clear()
        self.route_notices.clear()
        self.repairs = []
        self.message("准备中", text, "active")

    def start_capture(self):
        if self.device_issue or not self.idle or self.page != "materials":
            return
        metadata = {"material": ROUTE_MATERIALS[self.material_route][1], "material_route_id": self.material_route}
        metadata["target_is_manual_metadata"] = True
        label = f"{metadata['material']} · {ROUTE_MATERIALS[self.material_route][2]}"
        self.begin("capture", f"准备录制 · {label}")
        try:
            self.recorder.launch("capture", metadata)
        except (OSError, RuntimeError) as exc:
            self.task = None
            self.message("录像失败", str(exc), "error")
            self.explain_route_error(exc, self.material_route, fallback="game")

    def finish_capture(self, payload):
        path = payload["path"]
        if path:
            self.path = Path(path)
            self.image = max(self.path.glob("snapshot_*.png"), default=None)
            if self.image is None and (self.path / "preview.png").is_file():
                self.image = self.path / "preview.png"
        meta = payload["meta"]
        reason = meta.get("stop_reason") if meta else None
        counts = meta.get("counts", {}) if meta else {}
        if meta:
            self.progress = (f"保存 {counts.get('frame', 0)} 帧   "
                              f"键盘按下/松开 {counts.get('key_down', 0)}/{counts.get('key_up', 0)}   "
                              f"鼠标点击 {counts.get('mouse_down', 0)}   相对移动 {counts.get('mouse_move', 0)} 条")
        if payload["error"]:
            self.message("录像失败", payload["error"], "error")
            self.add_repair("files" if reason in ("low_disk", "encoding_error") else "game", self.material_route)
        elif meta:
            label = {"complete": "录像完成", "interrupted": "录像中断", "failed": "录像失败"}
            self.message(label.get(meta.get("status"), "录像状态待确认"), RECORD_REASONS.get(reason, str(reason)),
                         "success" if meta.get("status") == "complete" else "error")
            context = recording_context(meta)
            material_id = context.get("material_route_id")
            if meta.get("status") != "complete":
                key = material_id
                area = ("files" if reason in ("low_disk", "encoding_error") else
                        "game" if reason in ("focus_lost", "window_changed", "black_screen", "black_screen_timeout") else
                        "battle")
                self.add_repair(area, key)
            if isinstance(material_id, str) and material_id in ROUTE_MATERIALS:
                if self.path and meta.get("status") == "complete":
                    self.set_material_reference(material_id, self.path)
            elif self.path:
                try:
                    replay_metadata(self.path)
                except (OSError, ValueError, TypeError, KeyError):
                    pass
                else:
                    self.replay_folder = self.path
        else:
            self.message("已取消", "未开始保存录像。")
        self.task = None

    def start_route(self, *, from_hotkey=False):
        if self.device_issue or not self.idle:
            return
        key = self.start_key
        if from_hotkey and self.recorder.windows.current() is None:
            self.message(f"已收到 {key} · 魂3未在前台", f"请切回魂3并在游戏前台按 {key}。", "warning")
            return
        mode = self.mode
        self.route_mode = mode
        step = f"已收到 {key}，正在检查起点" if from_hotkey else "正在查找魂3窗口"
        label = ROUTE_MODES[mode]
        self.begin("route", f"{label} · {step}")
        if mode == "replay" or mode in RECOVERY_ROUNDS:
            self.proof_count = 0
            self.confirmed_proof_count = 0
            self.seen_proofs.clear()
            self.latest_proof = None
        self.recorder.route_stop = threading.Event()
        try:
            if from_hotkey:
                try:
                    winsound.MessageBeep()
                except RuntimeError:
                    pass  # Playback does not depend on system audio.
            replay = None
            if self.reference_locked:
                if self.endurance_folder is None:
                    raise RouteStop("未配置固定参考录像。")
                if not self.endurance_folder.is_dir():
                    raise RouteStop(f"找不到固定录像目录：{self.endurance_folder}")
                replay = ReplayPlan.load(self.endurance_folder)
            elif mode == "replay" or mode in RECOVERY_ROUNDS:
                if self.replay_folder is None:
                    raise RouteStop(f"请选择一段 {MAX_CLIP_SECONDS} 秒以内的双背刺录像。")
                replay = ReplayPlan.load(self.replay_folder)
            windows = RouteWindows()
            info = windows.current()
            if info:
                self.start_route_worker(windows, info, mode, replay)
            elif from_hotkey:
                raise RouteStop(f"魂3已失去前台，请切回游戏后按 {key}。")
            else:
                candidate = windows.find_game()
                if candidate is None:
                    raise RouteStop("未找到魂3窗口，请先进入游戏并到亚诺尔隆德篝火。")
                hwnd, pid, _ = candidate
                self.pending_focus = (windows, hwnd, pid, mode, replay, time.monotonic() + 15)
                self.message("等待游戏前台", "已找到魂3，正在自动切换。若没有切换，可点「切换到魂3」或用 Alt+Tab。", "warning")
                self.activate_game()
                self.check_focus()
        except (RouteStop, OSError) as exc:
            self.finish_route(str(exc))

    def activate_game(self):
        if self.pending_focus is not None:
            windows, hwnd, pid, _, _, _ = self.pending_focus
            try:
                windows.activate(hwnd, pid, restore=True)
            except (RouteStop, OSError) as exc:
                self.finish_route(str(exc))

    def check_focus(self):
        if self.pending_focus is None:
            return
        windows, hwnd, pid, mode, replay, deadline = self.pending_focus
        try:
            if self.recorder.route_stop.is_set():
                raise RouteStop("已取消切换。")
            if not self.recorder.input_listener.is_alive():
                raise RouteStop("停止热键监听中断，请重启工具。")
            if windows.game_pid(hwnd) != pid:
                raise RouteStop("魂3窗口已关闭。")
            info = windows.current()
            if info and (info.hwnd, info.pid) == (hwnd, pid):
                self.start_route_worker(windows, info, mode, replay)
            elif time.monotonic() >= deadline:
                raise RouteStop("已找到魂3，但 15 秒内未切到前台。请重新开始试跑。")
        except (OSError, RuntimeError) as exc:
            self.finish_route(str(exc))

    def start_route_worker(self, windows, info, mode, replay):
        if not self.recorder.input_listener.is_alive():
            raise RouteStop("停止热键监听中断，请重启工具。")
        self.pending_focus = None
        state = {"farm": "长期刷取中",
                 "campaign": "刷取中",
                 "campaign_demo": "路线演示中"}.get(mode, "试跑中")
        self.message(state, "已确认魂3在前台。", "active")
        if self.mouse_pass is not None:
            try:
                self.mouse_pass.switch(True)
            except RuntimeError as exc:
                raise RouteStop(str(exc)) from exc
            windows.tool_hwnd = self.mouse_pass.hwnd
        self.route_thread = threading.Thread(target=self.run_route, args=(windows, info, mode, replay), daemon=True)
        self.route_thread.start()

    def run_route(self, windows, info, mode, replay):
        demo_failures = ()
        try:
            travel_folders = tuple(fixed_routes("concord")[k] for k in ("outbound", "inbound")) if mode == "farm" else ()
            notify = lambda kind, value: self.notify("route_" + kind, value)
            if mode == "material_trial":
                run_journaled(windows, info, self.recorder.route_stop, self.recorder.input_listener,
                              mode, 1, 70, notify, material_trial=replay,
                              auto_loadout=self.material_entry(replay[0]).get("auto_loadout") is not False)
            elif mode in ("campaign", "campaign_demo"):
                outcome = run_journaled(windows, info, self.recorder.route_stop, self.recorder.input_listener,
                                        mode, 1, 70, notify, campaign=replay, started_at=self.farm_started_at)
                if mode == "campaign_demo":
                    demo_failures = outcome
            else:
                run_journaled(windows, info, self.recorder.route_stop, self.recorder.input_listener,
                              mode, RECOVERY_ROUNDS.get(mode, 1), 70, notify, replay=replay,
                              reference_name=self.reference_name(replay.folder) if replay else None,
                              travel_folders=travel_folders, coin_reference=self.coin_reference if mode == "farm" else None,
                              started_at=self.farm_started_at)
        except RouteCancelled:
            self.notify("route_cancelled", None)
        except Exception as exc:
            self.notify("route_done", exc)
        else:
            self.notify("route_demo_done" if mode == "campaign_demo" else "route_done",
                        demo_failures if mode == "campaign_demo" else None)

    def finish_route(self, error, *, cancelled=False, demo_failures=()):
        self.pending_focus = None
        stop_event = self.recorder.route_stop
        self.recorder.route_stop = None
        self.task = None
        mode = self.route_mode or self.mode
        self.route_mode = None
        self.demo_retry = None
        try:
            trim(self.data_root)
        except OSError:
            pass
        timed_stop = self.farm_stop_due
        watch, self.farm_watch = self.farm_watch, None
        if mode == "campaign" and self.farm_stop_at is not None and time.monotonic() >= self.farm_stop_at:
            timed_stop = True
        # An unexpected exit can end all retry loops. Keep only the outstanding
        # no-kill interval, without locking the user out of repairs or a new run.
        deadline = watch.stall_deadline if watch is not None else None
        if (mode == "campaign" and error and not cancelled and not timed_stop and not self.closing
                and deadline is not None
                and self.settings.get("auto_shutdown_on_stall") is True
                and stop_event is not None and not stop_event.is_set()):
            if self.farm_stop_at is None or deadline < self.farm_stop_at:
                if time.monotonic() >= deadline:
                    self.schedule_shutdown("auto_shutdown_on_stall")
                else:
                    self.stall_wait_until = deadline
        unlimited = self.running_unlimited
        self.running_unlimited = False
        self.farm_stop_at = None
        self.farm_stop_due = False
        if self.farm_started_at is not None:
            self.farm_seconds += (self.farm_duration if self.farm_duration is not None
                                  else time.monotonic() - self.farm_started_at)
            self.farm_started_at = self.farm_duration = None
        operation = {"farm": "长期刷取",
                     "campaign": "刷取", "campaign_demo": "演示"}.get(mode, "试跑")
        if mode == "material_trial":
            self.finish_material_trial(error, cancelled or (stop_event is not None and stop_event.is_set()))
        elif mode == "campaign" and isinstance(error, FarmStalled) and not timed_stop:
            self.message("刷取已停止", str(error), "warning")
        elif timed_stop and mode == "campaign":
            self.message("刷取已定时停止", f"已到设定的 {self.farm_stop_minutes} 分钟。", "idle")
        elif mode == "campaign" and isinstance(error, IncompleteCampaign):
            for issue in error.issues:
                self.explain_route_error(issue, detail=str(issue))
            self.message("刷取结束 · 目标未全部完成", str(error), "warning")
        elif error:
            self.explain_route_error(error)
            error = str(error)
            self.tone = "error"
            self.state = f"{operation}已停止"
            if self.step.endswith(error) and self.step.startswith("停止"):
                return
            self.message(f"{operation}已停止", error, "error")
        elif mode == "farm":
            self.message("长期刷取已停止", f"本次记入 {self.confirmed_proof_count} 个约定之证，还差 {self.concord_remaining} 个。", "idle")
        elif cancelled:
            detail = (f"已按要求停止。重新演示前，请回到传火祭祀场落点，再按 {self.keys['demo']}。"
                      if mode == "campaign_demo" else "已按要求停止。可查看本次记录，再用原来的快捷键重启任务。")
            self.message(f"{operation}已停止", detail, "idle")
        elif mode == "campaign_demo":
            retried = "、".join(ROUTE_MATERIALS[k][0] for k, status in self.demo_results.items()
                               if status == "重试完成")
            detail = (f"{retried}重试后完成。" if retried else "") + "已回到传火祭祀场。"
            if demo_failures:
                names = "、".join(ROUTE_MATERIALS[issue.material][0] for issue in demo_failures)
                self.message("演示结束 · 部分未完成", f"{names}未跑完。{detail}", "warning")
                for issue in demo_failures:
                    self.explain_route_error(issue, detail=str(issue))
            else:
                self.message("演示完成", detail, "success")
        elif mode == "campaign" and unlimited:
            self.message("单刷已停止", "不限数量模式已结束。", "idle")
        elif mode == "campaign":
            title = "刷取目标已达成"
            self.message(title, "已回到传火祭祀场。", "success")
            if (mode == "campaign" and not self.closing and self.settings.get("auto_shutdown") is True
                    and (stop_event is None or not stop_event.is_set())):
                rows, pending = self.farm_progress.snapshot()
                if not self.farm_progress.error and not pending and all(row["remaining"] == 0 for row in rows):
                    self.schedule_shutdown("auto_shutdown")
        elif mode == "replay":
            self.message("回放结束 · 待核对", "请打开本次目录，查看 replay.avi，确认两次背刺和拾取。", "success")
        elif mode in RECOVERY_ROUNDS:
            self.tone = "success"
            self.state = "恢复循环结束 · 已回到起点"
        else:
            self.message("试跑完成", "本轮已回到亚诺尔隆德篝火。", "success")

    def interrupt(self):
        """Signal worker cancellation immediately. Leave UI state to the controller thread."""
        self._stop_pending.set()
        event = self.recorder.route_stop
        if event is not None:
            event.set()
        if self.recorder.busy:
            self.recorder.stop("user_stop")

    def stop(self):
        self.farm_stop_at = None
        self.cancel_shutdown()
        if self.material_arm is not None or self.campaign_arm is not None:
            self.material_arm = None
            self.campaign_arm = None
            self.message("路线未开始", "已结束等待，可重新选择运行方式。")
        elif self.task == "environment":
            self.cancel_environment_check()
        elif self.task == "route":
            self.recorder.route_stop.set()
            self.demo_retry = None
            self.state = {"farm": "正在停止长期刷取", "campaign": "正在停止刷取",
                          "campaign_demo": "正在停止演示",
                          }.get(
                              self.route_mode, "正在停止试跑")
        elif self.task == "capture":
            self.recorder.stop("user_stop")
            self.state = "正在结束并校验录像"

    def check_farm_stop(self):
        if self.farm_stop_at is None or time.monotonic() < self.farm_stop_at:
            return
        self.farm_stop_due = True
        self.stop()
        self.message("定时停止中", "已到设定时间，正在结束本次刷取。", "active")

    def close(self):
        if not self.closing:
            self._closing_at = time.monotonic()
        self.closing = True
        self.close_hotkeys()
        self.cancel_counts()
        self.stop()

    def _check_slow_exit(self):
        if self._closing_at is None or time.monotonic() - self._closing_at < 8:
            return
        self._closing_at = None
        self.message("正在安全退出", "已发出停止请求，仍在等待清理完成。请不要重复启动。", "warning")

    def stop_and_join(self):
        self.close()
        worker = (self.route_thread if self.task == "route" else
                  self.environment_thread if self.task == "environment" else self.recorder.thread)
        while worker is not None and worker.is_alive():
            worker.join(timeout=.25)
            self._check_slow_exit()
        self.recorder.shutdown()

    def check_input(self):
        if not self._monitor_input or self.closing or self.device_issue:
            return
        listener = getattr(self.recorder, "input_listener", None)
        failure = getattr(self.recorder, "input_error", None)
        if not (isinstance(failure, str) and failure) and (listener is None or listener.is_alive()):
            return
        self.device_issue = "停止键监听已中断，已停止任务并取消自动关机。请重新打开工具。"
        self.stop()
        self.message("操作已停用", self.device_issue, "warning")

    def _hotkeys(self):
        keys = []
        while True:
            try:
                hotkey = self.recorder.control_queue.get_nowait()
            except queue.Empty:
                return keys
            # Accept old queue tokens from existing launcher integrations.
            if hotkey.startswith("Key."):
                physical = key_name({"key": hotkey})
                hotkey = next((a for a, value in self.recorder.shortcuts.values.items()
                               if value == physical and ACTIONS[a][2] in (self.page, "global", "capture")), "")
            keys.append(hotkey)

    def tick(self):
        self.check_input()
        keys = self._hotkeys()
        stop_requested = self._stop_pending.is_set() or "stop" in keys
        if stop_requested:
            self._stop_pending.clear()
            self.stop()
        self.check_focus()
        if self.campaign_arm is not None and time.monotonic() >= self.campaign_arm[1]:
            self.campaign_arm = None
            self.message("路线未开始", "等待已结束。切回游戏后可直接按页面标注的快捷键。", "warning")
        if self.material_arm is not None and time.monotonic() >= self.material_arm[2]:
            self.material_arm = None
            self.message("路线未开始", "15 秒内未收到开始操作。请重新选择运行方式。", "warning")
        for hotkey in keys:
            if self.closing or self.device_issue or stop_requested or self.task in ("route", "environment", "counts", "hotkeys"):
                continue
            if hotkey == "trial" and self.page == "materials":
                self.start_material_trial()
            elif hotkey == "demo" and self.page == "demo":
                self.start_campaign()
            elif (hotkey == "all" or hotkey in ROUTE_MATERIALS) and self.page == "home":
                self.start_campaign(selected=None if hotkey == "all" else hotkey)
            elif (hotkey == "record" and self.page == "materials" and self.idle
                  and self.recorder.windows.current() is not None):
                self.start_capture()
            elif hotkey == "snapshot" and self.task == "capture" and self.recorder.busy:
                self.recorder.snapshot_requested.set()
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "shortcut_notice":
                self.append_log(value)
            elif kind == "environment_step":
                stopped, step = value
                if stopped is self.environment_stop and not stopped.is_set():
                    self.environment_check = {**self.environment_check, "step": step}
            elif kind == "environment_done":
                stopped, rows = value
                if stopped is self.environment_stop:
                    self.environment_stop = self.recorder.route_stop = self.environment_thread = None
                    self.task = None
                    self.environment_check = {"running": False, "rows": rows,
                                              "selected": self.environment_check.get("selected", [])}
            elif kind == "status":
                self.message("录像采集", value, "active")
            elif kind == "progress":
                self.progress = (f"经过 {value['seconds']:.1f} 秒   写入 {value['frames']} 帧   "
                                 f"错过 {value['dropped']} 个采样时隙")
            elif kind == "done":
                self.finish_capture(value)
            elif kind == "route_path":
                self.path = value
            elif kind == "route_proof":
                self.record_proof(*value)
            elif kind == "route_step":
                self.step = value["step"]
                self.append_log(value["step"], value["elapsed_s"])
                result = value.get("demo_result")
                if result and self.route_mode == "campaign_demo" and result["material"] in ROUTE_MATERIALS:
                    self.demo_results[result["material"]] = result["status"]
                    retrying = result.get("retrying") and not self.recorder.route_stop.is_set()
                    self.demo_retry = result["material"] if retrying else None
                code = value.get("notice")
                if code == "kill_confirmed":
                    self.route_notices.pop("no_kills", None)
                elif code in ROUTE_NOTICE_LABELS:
                    previous = self.route_notices.pop(code, None)
                    self.route_notices[code] = {
                        "label": ROUTE_NOTICE_LABELS[code],
                        "count": 1 if previous is None else previous["count"] + 1,
                        "detail": value["step"],
                    }
                if value["frame"] and self.path is not None:
                    self.image = self.path / value["frame"]
            elif kind == "route_duration":
                self.farm_duration = value
            elif kind == "route_demo_done":
                self.finish_route(None, demo_failures=value)
            elif kind == "route_done":
                self.finish_route(value)
            elif kind == "route_cancelled":
                self.finish_route(None, cancelled=True)
        if stop_requested:
            self.cancel_shutdown()
        self.check_farm_stop()
        self.check_shutdown()
        self.check_inventory()
        if self.closing and self.task is None and not self.recorder.busy:
            self.recorder.shutdown()
            return False
        if self.closing:
            self._check_slow_exit()
        return True
