"""WebView2 presentation and its local command bridge."""

from base64 import b64encode
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import queue
import secrets
import threading
import time

from capture import APP_TITLE, CAPTURE_COUNTDOWN_SECONDS, DATA, MATERIAL_CLIP_SECONDS
from concord_route import GEOMETRY
from farm_campaign import SWITCH_AFTER_SECONDS
from launch_controller import AUTO_SHUTDOWN_SECONDS, LaunchController
from hotkeys import options as hotkey_options


UI = Path(__file__).with_name("ui")


def _stock_icons():
    """Embed static local art once, separately from all pickup recognition samples."""
    if len(UI.parents) < 4:
        return {}
    folder = UI.parents[1] / "atlas" / "bin" / "Release" / "Art"
    ids = {"concord": "40000174", "sunlight": "40000177", "shackle": "40000176",
           "swordgrass": "4000016e", "tongue": "40000175", "dregs": "4000016f"}
    icons = {}
    header = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x01\x00\x00\x00\x01\x00"
    for key, item in ids.items():
        path = folder / (item + ".png")
        try:
            if folder.is_symlink() or path.is_symlink() or not path.is_file():
                continue
            with path.open("rb") as image:
                png = image.read(128 * 1024 + 1)
            if len(png) <= 128 * 1024 and png.startswith(header) and png.endswith(b"IEND\xaeB\x60\x82"):
                icons[key] = b64encode(png).decode("ascii")
        except OSError:
            pass
    return icons


def render_document():
    document = (UI / "index.html").read_text(encoding="utf-8")
    style = (UI / "theme.css").read_text(encoding="utf-8")
    script = (UI / "interface.js").read_text(encoding="utf-8")
    script = script.replace("/* STOCK_ART */ {}", json.dumps(_stock_icons()))
    # Dark Souls III promotional poster from FromSoftware's product archive.
    # https://www.fromsoftware.jp/ww/detail.html?csm=097
    try:
        backdrop = b64encode((UI / "ds3-poster.webp").read_bytes()).decode("ascii")
    except FileNotFoundError:
        backdrop = None
    image = f'url("data:image/webp;base64,{backdrop}")' if backdrop else "none"
    try:
        font = b64encode((UI / "fonts" / "ma-shan-zheng-headings.woff2").read_bytes()).decode("ascii")
    except FileNotFoundError:
        font_source = 'local("Ma Shan Zheng")'
    else:
        font_source = f'url("data:font/woff2;base64,{font}") format("woff2")'
    style = style.replace("BACKDROP_IMAGE", image).replace("HEADING_FONT_SOURCE", font_source)
    return (document.replace("{{APP_TITLE}}", APP_TITLE)
            .replace("/* STYLE */", style)
            .replace("/* SCRIPT */", script))


class MousePassThrough:
    """Change only our own top-level window, never the game or global cursor."""
    LAYERED = 0x80000
    TRANSPARENT = 0x20

    def __init__(self, window):
        self.window = window
        self.hwnd = None
        self.added = 0
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.user.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
        self.user.SetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.LONG)
        self.user.SetLayeredWindowAttributes.argtypes = (
            wintypes.HWND, wintypes.DWORD, wintypes.BYTE, wintypes.DWORD)
        self.user.GetForegroundWindow.restype = wintypes.HWND

    def _style(self, hwnd, value=None):
        ctypes.set_last_error(0)
        result = (self.user.GetWindowLongW(hwnd, -20) if value is None
                  else self.user.SetWindowLongW(hwnd, -20, value))
        if not result and ctypes.get_last_error():
            raise ctypes.WinError(ctypes.get_last_error())
        return result

    def _apply(self, hwnd, enable):
        current = self._style(hwnd)
        if enable:
            mask = self.LAYERED | self.TRANSPARENT
            self.added = mask & ~current
            self.hwnd = hwnd
            try:
                self._style(hwnd, current | mask)
                if self.added & self.LAYERED:
                    if not self.user.SetLayeredWindowAttributes(hwnd, 0, 255, 2):
                        raise ctypes.WinError(ctypes.get_last_error())
                if self._style(hwnd) & mask != mask:
                    raise OSError("窗口未接受鼠标穿透")
            except OSError:
                self._apply(hwnd, False)
                raise
        else:
            self._style(hwnd, current & ~self.added)
            if self._style(hwnd) & self.added:
                raise OSError("未能恢复窗口交互")
            self.hwnd = None
            self.added = 0

    def switch(self, enable):
        if enable == bool(self.hwnd):
            return
        try:
            from System import Action

            def apply():
                self._apply(self.window.native.Handle.ToInt64(), enable)
            self.window.native.Invoke(Action(apply))
        except Exception as exc:
            raise RuntimeError(f"无法切换鼠标穿透，请重启工具。{exc}") from exc

    def sync(self, controller):
        if controller.task not in ("route", "capture", "environment"):
            self.switch(False)
        elif self.hwnd:
            if self.user.GetForegroundWindow() == self.hwnd:
                controller.stop()
                self.switch(False)
        elif controller.task in ("capture", "environment"):
            # Wait for the player to switch from the countdown/dialog to DS3.
            windows = controller.recorder.windows
            stopped = (controller.environment_stop if controller.task == "environment"
                       else controller.recorder.stop_event)
            if windows and stopped and not stopped.is_set() and windows.current():
                try:
                    self.switch(True)
                except RuntimeError as exc:
                    controller.stop()
                    controller.message("无法启动鼠标穿透", str(exc), "error")


class WebBridge:
    def __init__(self, controller, folder_dialog, *, desktop=False, on_ready=None,
                 startup_cancelled=None, on_progress=None):
        self._controller = controller
        self._folder_dialog = folder_dialog
        self._commands = queue.Queue()
        self._close_requested = threading.Event()
        self._ready_to_close = threading.Event()
        self._started = threading.Event()
        self._loop_error = None
        self._published = (0, controller.snapshot())
        self._startup_id = secrets.token_hex(16)
        self._delivered = None
        self._rendered = threading.Event()
        self._visible = threading.Event()
        self._minimized = threading.Event()
        self._background = False
        self._last_render = None
        self._desktop = desktop
        self._on_ready = on_ready
        self._startup_cancelled = startup_cancelled
        self._progress = on_progress
        self._window = None
        self._mouse = None
        self._atlas_inbox = None

    def options(self):
        if self._progress:
            self._progress(4)
        width, height, dpi = GEOMETRY
        return {
            "geometry": f"{width}×{height} / DPI {dpi}",
            "startupId": self._startup_id,
            "materialClipSeconds": MATERIAL_CLIP_SECONDS,
            "captureCountdownSeconds": CAPTURE_COUNTDOWN_SECONDS,
            "switchAfterSeconds": SWITCH_AFTER_SECONDS,
            "shutdownDelaySeconds": AUTO_SHUTDOWN_SECONDS,
            "hotkeys": hotkey_options(),
        }

    def poll_state(self, revision, background=False):
        current, state = self._published
        if self._rendered.is_set() and type(revision) is int and revision == self._delivered:
            self._last_render = time.monotonic()
            self._background = background is True
        if revision != current:
            if self._progress and self._delivered is None:
                self._progress(5)
            self._delivered = current
            return {"revision": current, "state": state}
        return None

    def ready(self, token, revision):
        if (self._close_requested.is_set() or token != self._startup_id
                or type(revision) is not int or revision != self._delivered):
            return False
        self._last_render = time.monotonic()
        self._rendered.set()
        return True

    def command(self, action, value=None):
        if not self._close_requested.is_set() and (not self._desktop or self._rendered.is_set()):
            if action == "stop":
                self._controller.interrupt()
                self._commands = queue.Queue()
                return
            self._commands.put((action, value))

    def _shown(self):
        self._visible.set()
        if self._progress:
            self._progress(3)

    def _attach(self, window):
        self._window = window
        window.events.closing += self._closing
        if self._desktop:
            window.events.shown += self._shown
            window.events.before_show += self._watch_webview
            if hasattr(window.events, "minimized"):
                window.events.minimized += self._minimized.set
                window.events.restored += self._minimized.clear
                window.events.maximized += self._minimized.clear

    def _page_failed(self, reason):
        if not self._close_requested.is_set():
            self._loop_error = RuntimeError("WebView2 " + reason)
            self._closing()

    def _watch_webview(self, window):
        # before_show runs on the WinForms thread, before the first navigation.
        view = getattr(getattr(window, "native", None), "webview", None)
        if view is None:
            return

        def process_failed(sender, args):
            kind = str(args.ProcessFailedKind)
            if kind in ("BrowserProcessExited", "RenderProcessExited", "RenderProcessUnresponsive"):
                self._page_failed(kind)

        def initialized(sender, args):
            if not args.IsSuccess:
                self._page_failed("初始化失败")
                return
            sender.CoreWebView2.ProcessFailed += process_failed

        core = view.CoreWebView2
        if core is None:
            view.CoreWebView2InitializationCompleted += initialized
        else:
            core.ProcessFailed += process_failed

    def _closing(self):
        if self._ready_to_close.is_set():
            return True
        self._close_requested.set()
        self._controller.interrupt()
        return False

    def _apply_window_on_top(self, enabled):
        from System import Action

        def apply():
            self._window.on_top = enabled

        try:
            self._window.native.Invoke(Action(apply))
        except Exception as exc:
            raise RuntimeError(f"无法切换窗口置顶。{exc}") from exc

    def _dispatch(self, action, value):
        controller = self._controller
        if action in ("farm_sample", "restore_samples", "choose_material_reference", "choose_coin") and not controller.images_available:
            return
        if action == "farm_start" and (value is None or isinstance(value, str)):
            controller.arm_campaign(value)
        elif action == "hotkeys_open":
            controller.open_hotkeys()
        elif action == "hotkeys_save":
            controller.save_hotkeys(value)
        elif action == "hotkeys_cancel":
            controller.close_hotkeys()
        elif action == "demo_start":
            controller.arm_demo()
        elif action == "demo_select":
            controller.select_demo_route(value)
        elif action == "repair_material":
            controller.open_repair_material(value)
        elif action == "counts_open" and value is None:
            controller.open_counts()
        elif action == "counts_cancel" and value is None:
            controller.cancel_counts()
        elif action == "inventory_preview" and value is None:
            controller.request_inventory()
        elif action == "unlimited_single" and type(value) is bool:
            controller.set_unlimited_single(value)
        elif action == "farm_counts" and controller.task == "counts":
            controller.save_farm_counts(value)
        elif action == "environment_check":
            controller.start_environment_check(value)
        elif action == "environment_cancel":
            controller.cancel_environment_check()
        elif action == "window_on_top" and type(value) is bool and value != controller.window_on_top:
            previous = controller.window_on_top
            self._apply_window_on_top(value)
            try:
                controller.set_window_on_top(value)
            except OSError:
                self._apply_window_on_top(previous)
                raise
        elif action == "farm_stop_minutes":
            controller.set_farm_stop_minutes(value)
        elif action == "farm_stall_minutes":
            controller.set_farm_stall_minutes(value)
        elif action == "auto_shutdown":
            controller.set_auto_shutdown(value)
        elif action == "auto_shutdown_on_stall":
            controller.set_auto_shutdown(value, on_stall=True)
        elif action == "farm_sample" and controller.idle and controller.page == "materials" and isinstance(value, dict):
            material = value.get("material", controller.material_route)
            if material != controller.material_route or value.get("kind") not in ("pickup", "kill"):
                return
            from webview import FileDialog

            paths = self._window.create_file_dialog(FileDialog.OPEN, directory=str(DATA),
                                                    file_types=("PNG 图片 (*.png)",))
            if paths and material == controller.material_route:
                controller.save_farm_sample(value.get("kind"), paths[0], slot=value.get("slot", 1),
                                            quantity=value.get("quantity", 1))
        elif action == "restore_samples" and isinstance(value, dict):
            controller.restore_sample_defaults(value.get("material"), value.get("scopes"))
        elif action == "choose_coin" and controller.idle and controller.page == "materials":
            from webview import FileDialog

            paths = self._window.create_file_dialog(FileDialog.OPEN, directory=str(DATA),
                                                    file_types=("PNG 图片 (*.png)",))
            if paths:
                controller.select_coin_reference(paths[0])
        elif action == "choose_material_reference" and controller.idle and controller.page == "materials":
            paths = self._window.create_file_dialog(self._folder_dialog, directory=str(DATA))
            if paths:
                controller.select_material_reference(paths[0])
        elif action == "material_route":
            controller.select_material_route(value)
        elif action == "route_edit":
            controller.edit_route(value)
        elif action == "material_capture" and value == "capture":
            controller.start_capture()
        elif action == "material_trial":
            controller.arm_material_trial()
        elif action == "material_review" and isinstance(value, bool):
            controller.confirm_material_trial(value)
        elif action == "page":
            controller.select_page(value)
        elif action == "stop":
            controller.stop()
        elif action == "open":
            if controller.idle:
                controller.open_record(value)

    def _wait_for_page(self):
        if not self._desktop:
            return
        while not (self._rendered.is_set() and self._visible.is_set()):
            if self._startup_cancelled and self._startup_cancelled():
                self._close_requested.set()
                return
            if self._close_requested.wait(.05):
                return
        if self._close_requested.is_set():
            return
        if self._on_ready and self._on_ready() is False:
            self._close_requested.set()
            return
        threading.Thread(target=self._watch_page, name="PageWatch", daemon=True).start()
        self._controller.activate_devices()
        try:
            from atlas_inbox import AtlasInbox
            self._atlas_inbox = AtlasInbox()
        except (ImportError, OSError, ValueError):
            self._controller.message("图鉴联动不可用", "可在数量与目标中手动核对库存。", "warning")

    def _watch_page(self):
        # Hidden Chromium tabs may run timer callbacks only once a minute.
        while not self._close_requested.wait(.4):
            grace = 120 if self._minimized.is_set() or self._background else 20
            if self._last_render is not None and time.monotonic() - self._last_render > grace:
                self._page_failed("界面长时间未响应")
                return

    def _run(self):
        self._started.set()
        try:
            self._wait_for_page()
            while True:
                if self._close_requested.is_set():
                    if not self._controller.closing:
                        self._controller.close()
                else:
                    if self._desktop:
                        self._controller.check_input()
                    self._process_commands()
                    if self._atlas_inbox is not None:
                        self._atlas_inbox.poll(self._controller, self._window)
                running = self._controller.tick()
                if self._mouse is not None:
                    self._mouse.sync(self._controller)
                state = self._controller.snapshot()
                if self._mouse is not None:
                    state["mousePass"] = bool(self._mouse.hwnd)
                revision, previous = self._published
                if state != previous:
                    self._published = (revision + 1, state)
                if not running:
                    break
                # Retain the previous launcher's task polling cadence.
                time.sleep(.06)
        except Exception as exc:
            self._loop_error = exc
            self._controller.stop_and_join()
        finally:
            self._close_requested.set()
            try:
                if self._mouse is not None:
                    self._mouse.switch(False)
            finally:
                self._ready_to_close.set()
                self._window.destroy()

    def _process_commands(self):
        while not self._close_requested.is_set():
            try:
                action, value = self._commands.get_nowait()
            except queue.Empty:
                break
            try:
                self._dispatch(action, value)
            except (ImportError, OSError, RuntimeError, TypeError, ValueError) as exc:
                self._controller.message("操作失败", str(exc), "error")

    def _cleanup(self):
        if not self._started.is_set():
            self._controller.close()
            self._controller.tick()
        elif not self._ready_to_close.is_set():
            self._closing()
            if not self._ready_to_close.wait(8):
                # The UI loop may already be gone. Retain the process mutex until cleanup.
                import sys
                from launcher import log_failure, notify
                log_failure(TimeoutError(), "shutdown_wait", "--from-atlas" in sys.argv, "--startup-retry" in sys.argv)
                threading.Thread(target=notify, args=("已请求停止，仍在等待安全退出。请不要重复启动。", False),
                                 daemon=True).start()
                while not self._ready_to_close.wait(.5):
                    self._controller.interrupt()


def dark_title_bar(window):
    # The portable WebView2 process is pythonw.exe. Use the same icon as the
    # launcher instead of Python's icon on the title bar and taskbar.
    if len(UI.parents) >= 4 and UI.parents[2].name == "程序文件":
        try:
            from System.Drawing import Icon
            entry = UI.parents[3] / "启动誓约胜利之剑.exe"
            if entry.is_file():
                icon = Icon.ExtractAssociatedIcon(str(entry))
                if icon is not None:
                    window.native.Icon = icon
        except Exception:
            pass  # The icon is optional and must not prevent the window opening.
    try:
        handle = window.native.Handle.ToInt64()
        enabled = ctypes.c_int(1)
        dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
        dwm.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
        dwm(handle, 20, ctypes.byref(enabled), ctypes.sizeof(enabled))
        # Windows 11 border, caption and caption text colors use COLORREF (BGR).
        for attribute, bgr in ((34, 0x00322A63), (35, 0x00120F12), (36, 0x00E9EAF3)):
            color = wintypes.DWORD(bgr)
            dwm(handle, attribute, ctypes.byref(color), ctypes.sizeof(color))
    except (AttributeError, OSError, TypeError):
        pass


def launch_web(dpi_mode, recording_tab, *, on_shown=None, startup_cancelled=None, on_progress=None):
    import webview

    document = render_document()
    controller = LaunchController(dpi_mode, recording_tab, defer_devices=True)
    bridge = WebBridge(controller, webview.FileDialog.FOLDER, desktop=True, on_ready=on_shown,
                       startup_cancelled=startup_cancelled, on_progress=on_progress)
    renderer = None

    def initialized(selected):
        nonlocal renderer
        renderer = selected
        return selected == "edgechromium"

    try:
        window = webview.create_window(
            APP_TITLE, html=document, js_api=bridge, width=1060, height=730,
            min_size=(700, 540), background_color="#0d0c0e", text_select=True,
            on_top=controller.window_on_top,
        )
        if window is None:
            raise RuntimeError("无法创建 WebView2 窗口。")
        bridge._attach(window)
        bridge._mouse = MousePassThrough(window)
        controller.mouse_pass = bridge._mouse
        window.events.initialized += initialized
        window.events.before_show += dark_title_bar
        if on_progress:
            on_progress(2)
        webview.start(bridge._run, gui="edgechromium", debug=False)
        if bridge._loop_error is not None:
            raise bridge._loop_error
        if renderer != "edgechromium":
            raise RuntimeError("WebView2 Runtime 不可用，无法启动新版界面。")
    finally:
        bridge._cleanup()
        if bridge._atlas_inbox is not None:
            bridge._atlas_inbox.close()
