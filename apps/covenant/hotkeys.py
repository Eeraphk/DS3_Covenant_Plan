"""Physical keys are matched at capture time. Replays keep their original scan codes."""

from dataclasses import dataclass


# The UI group is also the page where a start shortcut is active.
ACTIONS = {
    "all": ("一键刷齐", "Num3", "home"),
    "concord": ("约定之证", "Num4", "home"),
    "sunlight": ("太阳徽章", "Num5", "home"),
    "shackle": ("枷锁脊椎骨", "Num6", "home"),
    "swordgrass": ("狼血剑草", "Num7", "home"),
    "tongue": ("发青舌头", "Num8", "home"),
    "dregs": ("人心沉淀物", "Num9", "home"),
    "demo": ("开始演示", "Num3", "demo"),
    "record": ("录制 / 停录", "F8", "materials"),
    "trial": ("单次试跑", "F6", "materials"),
    "snapshot": ("录制中截图", "F11", "capture"),
    "stop": ("停止 / 取消", "F10", "global"),
}
DEFAULTS = {action: spec[1] for action, spec in ACTIONS.items()}
# The record shortcut doubles as a stop button during a recording.
CONTEXTS = {action: (group,) for action, (_, _, group) in ACTIONS.items()}
CONTEXTS.update(record=("materials", "capture"), stop=("home", "materials", "demo", "capture", "route"))
MODIFIERS = ("Ctrl", "Alt", "Shift")
# A fast chord may already have been released when WM_INPUT is delivered.
MODIFIER_SETTLE_NS = 250_000_000
MAX_START_KEY_AGE_MS = 32
MOD_VK = {16: "Shift", 17: "Ctrl", 18: "Alt", 160: "Shift", 161: "Shift",
          162: "Ctrl", 163: "Ctrl", 164: "Alt", 165: "Alt"}
KEYS = {
    **{vk: chr(vk) for vk in (*range(48, 58), *range(65, 91))},
    **{112 + i: f"F{i+1}" for i in range(24)},
    **{96 + i: f"Num{i}" for i in range(10)},
    8: "Backspace", 9: "Tab", 13: "Enter", 20: "CapsLock", 27: "Esc", 32: "Space",
    33: "PageUp", 34: "PageDown", 35: "End", 36: "Home", 37: "Left", 38: "Up", 39: "Right",
    40: "Down", 45: "Insert", 46: "Delete", 106: "NumMultiply", 107: "NumAdd",
    109: "NumSubtract", 110: "NumDecimal", 111: "NumDivide", 145: "ScrollLock",
    186: "Semicolon", 187: "Equal", 188: "Comma", 189: "Minus", 190: "Period", 191: "Slash",
    192: "Backquote", 219: "BracketLeft", 220: "Backslash", 221: "BracketRight", 222: "Quote",
}
LABELS = {**{k: k for k in KEYS.values()}, **{f"Num{i}": f"小键盘 {i}" for i in range(10)},
          "NumEnter": "小键盘 Enter", "NumAdd": "小键盘 +", "NumSubtract": "小键盘 -",
          "NumDivide": "小键盘 /", "NumMultiply": "小键盘 *", "NumDecimal": "小键盘 .",
          "Semicolon": ";", "Equal": "=", "Comma": ",", "Minus": "-", "Period": ".",
          "Slash": "/", "Backquote": "\x60", "BracketLeft": "[", "BracketRight": "]",
          "Backslash": "\\", "Quote": "'", "Up": "↑", "Down": "↓", "Right": "→", "Left": "←"}
GAME_KEYS = {**dict.fromkeys("WASD", "移动"), **dict.fromkeys("QXZC", "游戏操作"),
             "E": "互动", "R": "使用道具", "F": "切换持握", "Space": "翻滚或冲刺",
             "Tab": "游戏操作", "Esc": "菜单", "Enter": "确认",
             **dict.fromkeys(("Up", "Down", "Left", "Right"), "切换装备或道具")}
# Numeric keypad keys can arrive as non-extended navigation events with Num Lock off.
NUMPAD_SCAN = {0x52: "Num0", 0x4f: "Num1", 0x50: "Num2", 0x51: "Num3", 0x4b: "Num4",
               0x4c: "Num5", 0x4d: "Num6", 0x47: "Num7", 0x48: "Num8", 0x49: "Num9",
               0x53: "NumDecimal"}
# Compatibility for packets without VK and the launcher's existing queue tokens.
NAMES = {f"Key.{k.lower()}": k for k in (*LABELS, *MODIFIERS)}
NAMES.update({f"Key.{k.lower()}_{side}": k for k in MODIFIERS for side in ("l", "r")})


def key_name(payload):
    vk = payload.get("vk")
    if vk == 13 and payload.get("flags", 0) & 2:
        return "NumEnter"
    if (vk in (12, 33, 34, 35, 36, 37, 38, 39, 40, 45, 46) and not payload.get("flags", 0) & 2
            and payload.get("scan") in NUMPAD_SCAN):
        return NUMPAD_SCAN[payload["scan"]]
    if vk in (91, 92):
        return "Win"
    if vk is not None:
        return KEYS.get(vk) or MOD_VK.get(vk)
    name = payload.get("key", "")
    return NAMES.get(name, name.upper() if len(name) == 1 else None)


def canonical(value):
    if not isinstance(value, str):
        raise ValueError("请按下一个快捷键。")
    *mods, key = value.split("+")
    if key not in LABELS or len(mods) != len(set(mods)) or not set(mods).issubset(MODIFIERS):
        raise ValueError("请使用一个普通按键，或搭配 Ctrl、Alt、Shift。")
    if ((key == "Delete" and {"Ctrl", "Alt"} <= set(mods))
            or (key in ("Tab", "F4", "Space", "Esc") and "Alt" in mods)
            or (key == "Esc" and "Ctrl" in mods)):
        raise ValueError("这个组合由系统处理，请换一个快捷键。")
    return "+".join([m for m in MODIFIERS if m in mods] + [key])


def label(value):
    *mods, key = value.split("+")
    return "+".join([*mods, LABELS[key]])


def bindings(values):
    if isinstance(values, dict):
        values = {k: v for k, v in values.items() if k not in ("verify", "inbound", "outbound")}
    if not isinstance(values, dict) or set(values) - set(ACTIONS):
        raise ValueError("无法识别快捷键设置。")
    result = {}
    for action, default in DEFAULTS.items():
        try:
            result[action] = canonical(values.get(action, default))
        except ValueError as exc:
            raise ValueError(f"{ACTIONS[action][0]} · {exc}") from exc
    used = {}
    for action, chord in result.items():
        title = ACTIONS[action][0]
        for context in CONTEXTS[action]:
            if (chord, context) in used:
                other = used[chord, context]
                raise ValueError(f"{title} 与 {ACTIONS[other][0]} 重复使用 {label(chord)}。")
            used[chord, context] = action
    return result


def options():
    return {"actions": ACTIONS, "keys": {str(k): v for k, v in KEYS.items()},
            "labels": LABELS, "gameKeys": GAME_KEYS, "contexts": CONTEXTS}


@dataclass(frozen=True)
class Stroke:
    consumed: bool = False
    action: str = ""
    modifiers: tuple = ()
    notice: str = ""


class ShortcutState:
    """Only the Raw Input thread changes press state. Replace the whole map when idle."""

    def __init__(self, values=None):
        self.values = bindings({} if values is None else values)
        self.labels = {name: label(value) for name, value in self.values.items()}
        self.by_key = {}
        for name, value in self.values.items():
            *mods, key = value.split("+")
            self.by_key.setdefault(key, []).append((name, tuple(mods)))
        self.modifiers = {}
        self.last_modifier_ns = None
        self.consumed = set()
        self.pending = None

    def _reconcile_start(self, fields, cached_mods, choices, read_modifiers):
        """A missed key-up can leave Ctrl latched. Never synthesize a key-down."""
        live = read_modifiers(fields.get("vk"))
        cached = set(self.modifiers.values())
        if not isinstance(live, (set, frozenset)) or live == cached:
            return "", False
        now = fields.get("observed_ns")
        fresh = (now is not None and self.last_modifier_ns is not None
                 and now - self.last_modifier_ns >= MODIFIER_SETTLE_NS
                 and fields.get("queue_age_ms", 0) <= MAX_START_KEY_AGE_MS)
        if fresh:
            self.modifiers = {side: mod for side, mod in self.modifiers.items() if mod in live}
        # A chord registered on this page must never turn into a different job.
        if not fresh or live - cached or (cached_mods and cached_mods in choices):
            return "快捷键状态刚发生变化，请松开后重新按一次。", True
        missing = "、".join(sorted(cached - live))
        return f"已清除未收到松开信号的 {missing}。", False

    def feed(self, kind, fields, held, page, mode, foreground, *, read_modifiers=None):
        """Emit stop immediately, and start a chord only once every key is released."""
        key = key_name(fields)
        if not key:
            return Stroke()
        down = kind == "key_down"
        if key in MODIFIERS or key == "Win":
            side = (key, fields.get("scan", 0), fields.get("flags", 0) & 2)
            if down != (side in self.modifiers):
                self.last_modifier_ns = fields.get("observed_ns")
            if down:
                self.modifiers[side] = key
                if key == "Win":
                    self.pending = None
            else:
                self.modifiers.pop(side, None)
        mods = tuple(m for m in MODIFIERS if m in self.modifiers.values())
        if not down:
            held.discard(key)
            consumed = key in self.consumed
            self.consumed.discard(key)
            if self.pending is not None:
                action, trigger, origin = self.pending
                if not mods and trigger not in held:
                    self.pending = None
                    if mode == "idle" and page == origin and foreground():
                        return Stroke(True, action)
            return Stroke(consumed)
        if key in MODIFIERS or key == "Win":
            return Stroke()
        if key in held:
            return Stroke(key in self.consumed)
        self.pending = None
        if key not in self.by_key:
            return Stroke()
        notice = ""
        if mode == "idle" and self.modifiers and read_modifiers is not None:
            choices = [required for a, required in self.by_key[key] if ACTIONS[a][2] == page]
            if choices and foreground():
                notice, retry = self._reconcile_start(fields, mods, choices, read_modifiers)
                if retry:
                    held.add(key)
                    return Stroke(notice=notice)
                mods = tuple(m for m in MODIFIERS if m in self.modifiers.values())
        if "Win" in self.modifiers.values():
            return Stroke()
        held.add(key)
        for action, required in self.by_key[key]:
            if action == "stop":
                # A held game modifier (e.g. running with Shift) must not defeat stop.
                if not set(required).issubset(mods):
                    continue
            elif mode == "capture":
                if "capture" not in CONTEXTS[action] or required != mods:
                    continue
            elif (mode != "idle" or ACTIONS[action][2] != page or required != mods or not foreground()):
                continue
            self.consumed.add(key)
            if required and mode == "idle" and action != "stop":
                self.pending = (action, key, page)
                return Stroke(True, notice=notice)
            return Stroke(True, action, required, notice)
        return Stroke(notice=notice)


class RecordingFilter:
    """Delay only unresolved modifier presses, retaining original order and timestamps.

    The producer already checked focus. A matched control is an internal queue
    marker, never a recorded input. Actual gameplay commits the buffered modifier.
    """

    def __init__(self):
        self.pending = []
        self.modifier_at = {}
        self.suppressed = set()

    def feed(self, kind, stamp, fields, append):
        key = key_name(fields) if kind.startswith("key_") else None
        if kind == "shortcut":
            # Only remove the still-held presses, never a completed tap.
            skip = set()
            for side, position in self.modifier_at.items():
                if side[0] in fields["modifiers"]:
                    self.suppressed.add(side)
                    skip.add(position)
            self.flush(append, skip)
            return
        if key in MODIFIERS:
            side = key, fields.get("scan"), fields.get("flags", 0) & 2
            if side in self.suppressed:
                if kind == "key_up":
                    self.suppressed.remove(side)
                return
            if kind == "key_down":
                if side not in self.modifier_at:
                    self.modifier_at[side] = len(self.pending)
                    self.pending.append((kind, stamp, fields))
                return
            self.modifier_at.pop(side, None)
        # Motion or releasing a previous key/button is not a new game action.
        # A new click, wheel step or ordinary press does commit the modifier.
        passive = kind == "key_up" or (
            kind == "mouse_packet" and not fields.get("button_flags", 0) & (0x155 | 0xC00))
        if self.modifier_at and passive and len(self.pending) < 4096:
            self.pending.append((kind, stamp, fields))
            return
        self.flush(append)
        append(kind, stamp, **fields)

    def flush(self, append, skip=()):
        for i, (kind, stamp, fields) in enumerate(self.pending):
            if i not in skip:
                append(kind, stamp, **fields)
        self.pending.clear()
        self.modifier_at.clear()
