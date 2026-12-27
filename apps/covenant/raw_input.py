"""Windows Raw Input message pump for keyboard and mouse reports."""

import ctypes as ct
from ctypes import wintypes as w
import threading
import time


WM_INPUT = 0x00FF
WM_QUIT = 0x0012
# Legacy packet names, retained for the CLI and existing recording metadata.
# Only hotkeys.ShortcutState assigns actions to physical keys.
START_KEY = "F6"
START_EVENT = f"Key.{START_KEY.lower()}"
FARM_ALL_EVENT = "Key.num3"
FARM_SINGLE_EVENTS = tuple(f"Key.num{digit}" for digit in range(4, 10))
SNAPSHOT_KEY = "F11"
SNAPSHOT_EVENT = f"Key.{SNAPSHOT_KEY.lower()}"
RID_INPUT = 0x10000003
RIDEV_INPUTSINK = 0x100
RIDEV_REMOVE = 0x01
MOUSE_MOVE_ABSOLUTE = 0x01
RI_KEY_BREAK = 0x01
HOTKEYS = {
    0x63: FARM_ALL_EVENT,
    **dict(enumerate(FARM_SINGLE_EVENTS, 0x64)),
    0x75: START_EVENT,
    0x77: "Key.f8", 0x79: "Key.f10", 0x7A: SNAPSHOT_EVENT,
}
CONTROL_EVENTS = frozenset(HOTKEYS.values())
KEY_NAMES = {
    0x09: "Key.tab", 0x0D: "Key.enter", 0x10: "Key.shift", 0x11: "Key.ctrl",
    0x12: "Key.alt", 0x1B: "Key.esc", 0x20: "Key.space", 0x25: "Key.left",
    0x26: "Key.up", 0x27: "Key.right", 0x28: "Key.down",
    0xA0: "Key.shift", 0xA1: "Key.shift_r", 0xA2: "Key.ctrl_l",
    0xA3: "Key.ctrl_r", 0xA4: "Key.alt_l", 0xA5: "Key.alt_r",
}


class Device(ct.Structure):
    _fields_ = [("page", w.USHORT), ("usage", w.USHORT), ("flags", w.DWORD), ("target", w.HWND)]


class Header(ct.Structure):
    _fields_ = [("kind", w.DWORD), ("size", w.DWORD), ("device", w.HANDLE), ("param", w.WPARAM)]


class Mouse(ct.Structure):
    _fields_ = [
        ("flags", w.USHORT), ("buttons", w.ULONG), ("raw_buttons", w.ULONG),
        ("x", w.LONG), ("y", w.LONG), ("extra", w.ULONG),
    ]


class Keyboard(ct.Structure):
    _fields_ = [("scan", w.USHORT), ("flags", w.USHORT), ("reserved", w.USHORT),
                ("vk", w.USHORT), ("message", w.UINT), ("extra", w.ULONG)]


class Payload(ct.Union):
    _fields_ = [("mouse", Mouse), ("keyboard", Keyboard)]


class Packet(ct.Structure):
    _fields_ = [("header", Header), ("data", Payload)]


def decode(packet, tick):
    header = packet.header
    fields = {"device": header.device or 0, "message_time_ms": tick}
    if header.kind == 0:
        mouse = packet.data.mouse
        fields.update(flags=mouse.flags, x=mouse.x, y=mouse.y,
                      relative=not bool(mouse.flags & MOUSE_MOVE_ABSOLUTE),
                      button_flags=mouse.buttons & 0xffff,
                      button_data=ct.c_short(mouse.buttons >> 16).value,
                      raw_buttons=mouse.raw_buttons)
        return "mouse_packet", fields
    if header.kind == 1:
        key = packet.data.keyboard
        name = chr(key.vk).lower() if 0x30 <= key.vk <= 0x39 or 0x41 <= key.vk <= 0x5A else (
            HOTKEYS.get(key.vk) or KEY_NAMES.get(key.vk) or f"VK_{key.vk:02X}"
        )
        fields.update(key=name, vk=key.vk, scan=key.scan, flags=key.flags)
        return ("key_up" if key.flags & RI_KEY_BREAK else "key_down"), fields
    raise ValueError(f"Unexpected Raw Input packet type {header.kind}")


class RawInput(threading.Thread):
    def __init__(self, notify, on_error):
        super().__init__(name="raw-input", daemon=True)
        self.notify = notify
        self.on_error = on_error
        self.ready = threading.Event()
        self.exiting = threading.Event()
        self.error = None
        self.thread_id = None
        self.user = ct.WinDLL("user32", use_last_error=True)
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        self.current_thread_id = kernel.GetCurrentThreadId
        self.current_thread_id.restype = w.DWORD
        self.tick = kernel.GetTickCount
        self.tick.restype = w.DWORD
        self.user.CreateWindowExW.argtypes = (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                                               ct.c_int, ct.c_int, ct.c_int, ct.c_int,
                                               w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
        self.user.CreateWindowExW.restype = w.HWND
        self.user.DestroyWindow.argtypes = (w.HWND,)
        self.user.DefWindowProcW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        self.user.DefWindowProcW.restype = ct.c_ssize_t
        self.user.GetMessageW.argtypes = (ct.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
        self.user.PostThreadMessageW.argtypes = (w.DWORD, w.UINT, w.WPARAM, w.LPARAM)
        self.user.RegisterRawInputDevices.argtypes = (ct.POINTER(Device), w.UINT, w.UINT)
        self.user.GetRawInputData.argtypes = (w.HANDLE, w.UINT, w.LPVOID, ct.POINTER(w.UINT), w.UINT)
        self.user.GetRawInputData.restype = w.UINT

    def register(self, flags, hwnd):
        devices = (Device * 2)(Device(1, 2, flags, hwnd), Device(1, 6, flags, hwnd))
        if not self.user.RegisterRawInputDevices(devices, len(devices), ct.sizeof(Device)):
            raise ct.WinError(ct.get_last_error())

    def run(self):
        hwnd = None
        registered = False
        try:
            hwnd = self.user.CreateWindowExW(0, "Static", "", 0, 0, 0, 0, 0, -3, None, None, None)
            if not hwnd:
                raise ct.WinError(ct.get_last_error())
            self.thread_id = self.current_thread_id()
            self.register(RIDEV_INPUTSINK, hwnd)
            registered = True
            self.ready.set()
            msg = w.MSG()
            packet = Packet()
            while not self.exiting.is_set():
                result = self.user.GetMessageW(ct.byref(msg), None, 0, 0)
                if result == -1:
                    raise ct.WinError(ct.get_last_error())
                if not result:
                    break
                if msg.message == WM_INPUT and msg.hWnd == hwnd:
                    observed_ns = time.perf_counter_ns()
                    try:
                        size = w.UINT(ct.sizeof(packet))
                        received = self.user.GetRawInputData(msg.lParam, RID_INPUT, ct.byref(packet),
                                                             ct.byref(size), ct.sizeof(Header))
                        if received == 0xffffffff:
                            raise ct.WinError(ct.get_last_error())
                        kind, fields = decode(packet, msg.time)
                        fields["observed_ns"] = observed_ns
                        fields["queue_age_ms"] = (self.tick() - msg.time) & 0xffffffff
                        self.notify(kind, fields)
                    finally:
                        if msg.wParam == 0:
                            self.user.DefWindowProcW(hwnd, msg.message, msg.wParam, msg.lParam)
        except Exception as exc:
            self.error = str(exc)
            self.on_error(self.error)
        finally:
            self.ready.set()
            try:
                if registered:
                    self.register(RIDEV_REMOVE, None)
            finally:
                if hwnd:
                    self.user.DestroyWindow(hwnd)

    def close(self):
        self.exiting.set()
        if self.thread_id and self.is_alive():
            self.user.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
            self.join(timeout=2)
