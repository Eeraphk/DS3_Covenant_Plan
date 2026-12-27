"""WebView2 presentation and its local command bridge."""

from base64 import b64encode
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import queue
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


class WebBridge:
    def __init__(self, controller, folder_dialog):
        self._controller = controller
        self._folder_dialog = folder_dialog
        self._commands = queue.Queue()
        self._close_requested = threading.Event()
        self._ready_to_close = threading.Event()
        self._started = threading.Event()
        self._loop_error = None
        self._published = (0, controller.snapshot())
        self._window = None
        self._atlas_inbox = None

    def options(self):
        width, height, dpi = GEOMETRY
        return {
            "geometry": f"{width}×{height} / DPI {dpi}",
            "materialClipSeconds": MATERIAL_CLIP_SECONDS,
            "captureCountdownSeconds": CAPTURE_COUNTDOWN_SECONDS,
            "switchAfterSeconds": SWITCH_AFTER_SECONDS,
            "shutdownDelaySeconds": AUTO_SHUTDOWN_SECONDS,
            "hotkeys": hotkey_options(),
        }

    def poll_state(self, revision):
        current, state = self._published
        if revision != current:
            return {"revision": current, "state": state}
        return None

    def command(self, action, value=None):
        if not self._close_requested.is_set():
            self._commands.put((action, value))

    def _attach(self, window):
        self._window = window
        window.events.closing += self._closing

    def _closing(self):
        if self._ready_to_close.is_set():
            return True
        self._close_requested.set()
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

    def _run(self):
        self._started.set()
        try:
            while True:
                if self._close_requested.is_set():
                    if not self._controller.closing:
                        self._controller.close()
                else:
                    self._process_commands()
                    if self._atlas_inbox is not None:
                        self._atlas_inbox.poll(self._controller, self._window)
                running = self._controller.tick()
                state = self._controller.snapshot()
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
            except (OSError, RuntimeError, TypeError, ValueError) as exc:
                self._controller.message("操作失败", str(exc), "error")

    def _cleanup(self):
        if not self._started.is_set():
            self._controller.close()
            self._controller.tick()
        elif not self._ready_to_close.is_set():
            self._close_requested.set()
            self._ready_to_close.wait()


def dark_title_bar(window):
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


def launch_web(dpi_mode, recording_tab, *, on_shown=None):
    import webview

    document = render_document()
    controller = LaunchController(dpi_mode, recording_tab)
    bridge = WebBridge(controller, webview.FileDialog.FOLDER)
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
        from atlas_inbox import AtlasInbox
        try:
            bridge._atlas_inbox = AtlasInbox()
        except OSError:
            controller.message("图鉴联动不可用", "可在数量与目标中手动核对库存。", "warning")
        window.events.initialized += initialized
        window.events.before_show += dark_title_bar
        if on_shown is not None:
            window.events.shown += on_shown
        webview.start(bridge._run, gui="edgechromium", debug=False)
        if bridge._loop_error is not None:
            raise bridge._loop_error
        if renderer != "edgechromium":
            raise RuntimeError("WebView2 Runtime 不可用，无法启动新版界面。")
    finally:
        bridge._cleanup()
        if bridge._atlas_inbox is not None:
            bridge._atlas_inbox.close()
