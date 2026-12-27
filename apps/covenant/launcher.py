"""Shared Windows entry for direct, atlas and source launches."""
import ctypes
from ctypes import wintypes
from datetime import datetime
import os
from pathlib import Path
import subprocess
import sys
import time

TITLE = "誓约胜利之剑"
RETRY = 75
LOG_LIMIT = 64 * 1024


def log_path():
    home = Path(os.environ.get("DS3_ROUTE_HOME") or Path(__file__).resolve().parent)
    if not home.is_absolute() or not home.is_dir():
        home = Path(__file__).resolve().parent
    return home / "data" / "startup.log"


def log_failure(exc, stage, atlas, retry):
    """Never persist exception messages, command lines, full paths, or player data."""
    try:
        path = log_path()
        path.parent.mkdir(exist_ok=True)
        trace = []
        tb = exc.__traceback__
        while tb:
            module = tb.tb_frame.f_globals.get("__name__", "")
            if module == "__main__":
                module = "launcher"
            if module in ("launcher", "web_launcher", "launch_controller", "capture", "raw_input",
                          "game_frames", "atlas_inbox", "webview", "webview.guilib",
                          "webview.platforms.winforms", "webview.platforms.edgechromium"):
                trace.append(f"{module}:{tb.tb_lineno}")
            tb = tb.tb_next
        code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
        code = code if isinstance(code, int) else "-"
        line = (f"{datetime.now().isoformat(timespec='seconds')} "
                f"entry={'atlas' if atlas else 'direct'} attempt={2 if retry else 1} "
                f"stage={stage} error={type(exc).__name__} code={code} "
                f"at={','.join(trace[-5:]) or '-'}\n").encode("utf-8")
        if path.is_symlink():
            return False
        rotate = path.exists() and path.stat().st_size + len(line) > LOG_LIMIT
        with path.open("wb" if rotate else "ab") as stream:
            stream.write(line)
        return True
    except (OSError, ValueError, RuntimeError):
        return False


def acquire():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    handle = kernel.CreateMutexW(None, False, "Local\\DS3CovenantRouteTool")
    code = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(code)
    return handle, code == 183


def release(handle):
    ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(handle))


def supervisor(signal=False):
    """A portable parent watches only until the first window. No persistent service."""
    name = os.environ.get("DS3_STARTUP_EVENT", "")
    if not name.startswith("Local\\DS3Covenant.Start."):
        return False
    kernel = ctypes.windll.kernel32
    kernel.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.OpenEventW.restype = wintypes.HANDLE
    event = kernel.OpenEventW(2, False, name)
    if not event:
        return False
    try:
        return not signal or bool(kernel.SetEvent(wintypes.HANDLE(event)))
    finally:
        release(event)


def notify(message, error=True):
    ctypes.windll.user32.MessageBoxW(0, message, TITLE + "启动失败" if error else TITLE, 0x10 if error else 0x40)


def open_window(recording_tab, shown):
    # Even the import of capture can fail, e.g. with an invalid external data root.
    from capture import enable_dpi
    dpi_mode = enable_dpi()
    from web_launcher import launch_web
    launch_web(dpi_mode, recording_tab, on_shown=shown)


def restart_source(recording_tab, atlas):
    # Start clean: WebView2 and a partially initialized raw-input thread are not reusable.
    args = [sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), "--startup-retry"]
    if recording_tab:
        args.append("--recording")
    if atlas:
        args.append("--from-atlas")
    time.sleep(.5)
    subprocess.Popen(args, cwd=Path(__file__).resolve().parent, close_fds=True)


def main(recording_tab=False, args=None):
    if sys.platform != "win32":
        print(f"{TITLE}需要 Windows。", file=sys.stderr)
        return 1
    args = sys.argv[1:] if args is None else args
    atlas, retry = "--from-atlas" in args, "--startup-retry" in args
    shown = False
    mutex = None
    stage = "singleton"

    def visible():
        nonlocal shown
        shown = True
        supervisor(signal=True)

    try:
        mutex, duplicate = acquire()
        if duplicate:
            if not atlas:
                notify("请使用已打开的工具窗口。", False)
            return 0
        stage = "initialize"
        open_window(recording_tab, visible)
        return 0
    except Exception as exc:
        logged = log_failure(exc, "running" if shown else stage, atlas, retry)
        if isinstance(exc, PermissionError):
            hint = "请把整个工具解压到有写入权限的文件夹。"
        elif isinstance(exc, (ImportError, FileNotFoundError)):
            hint = "请完整解压便携包，保留程序文件夹。源码版请先运行 setup.bat。"
        elif "webview" in str(exc).lower():
            hint = "请检查 Microsoft Edge WebView2 运行时是否可用。"
        elif stage == "singleton":
            hint = "无法确认工具是否已打开，请检查当前用户的访问权限。"
        else:
            hint = "请检查程序文件和数据目录是否完整、可写。"
    finally:
        if mutex:
            release(mutex)
    if not shown and not retry:
        if supervisor():
            return RETRY
        try:
            restart_source(recording_tab, atlas)
            return 0
        except OSError as exc:
            logged = log_failure(exc, "restart", atlas, True) or logged
    if atlas and not shown and supervisor():
        return 1  # The atlas displays the failure; do not open a second error dialog.
    supervisor(signal=True)
    message = "窗口运行时出现异常。" if shown else "自动重试后仍未能启动。"
    notify(message + "\n" + hint + ("\n本机诊断记录在 data\\startup.log。" if logged else ""))
    return 1


if __name__ == "__main__":
    raise SystemExit(main("--recording" in sys.argv[1:]))
