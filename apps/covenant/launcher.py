"""Shared Windows entry for direct, atlas and source launches."""
import ctypes
from ctypes import wintypes
from datetime import datetime
import os
from pathlib import Path
import stat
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


def _write_diagnostic(path, line):
    try:
        if not path.is_absolute() or str(path).startswith("\\\\"):
            return False
        for item in (*reversed(path.parents), path):
            try:
                info = item.lstat()
            except FileNotFoundError:
                continue
            if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return False
            if item == path and (info.st_nlink != 1 or not stat.S_ISREG(info.st_mode)):
                return False
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as stream:
            info = os.fstat(stream.fileno())
            if info.st_nlink != 1:
                return False
            if info.st_size + len(line) > LOG_LIMIT:
                stream.truncate(0)
            stream.write(line)
        return True
    except (OSError, ValueError, RuntimeError):
        return False


def log_failure(exc, stage, atlas, retry):
    """Never persist exception messages, command lines, full paths, or player data."""
    try:
        path = log_path()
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
        inner = getattr(exc, "InnerException", None) or exc.__cause__ or exc.__context__
        hr = getattr(exc, "HResult", None)
        if not isinstance(hr, int):
            hr = getattr(inner, "HResult", None)
        hr = f"0x{hr & 0xffffffff:08X}" if isinstance(hr, int) else "-"
        cause = type(inner).__name__ if inner is not None else "-"
        code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
        code = code if isinstance(code, int) else "-"
        line = (f"{datetime.now().isoformat(timespec='seconds')} "
                f"entry={'atlas' if atlas else 'direct'} attempt={2 if retry else 1} "
                f"stage={stage} error={type(exc).__name__} code={code} hr={hr} inner={cause} "
                f"version=1.0.1 "
                f"at={','.join(trace[-5:]) or '-'}\n").encode("utf-8")
        if _write_diagnostic(path, line):
            return r"data\startup.log"
        local = os.environ.get("LOCALAPPDATA")
        if local and _write_diagnostic(Path(local) / "DS3_Covenant_Plan/logs/startup.log", line):
            return r"%LOCALAPPDATA%\DS3_Covenant_Plan\logs\startup.log"
        return False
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
        if not signal:
            return True
        accepted = kernel.OpenEventW(0x100000, False, name + ".accepted")
        if not accepted:
            return False
        try:
            return (bool(kernel.SetEvent(wintypes.HANDLE(event))) and
                    kernel.WaitForSingleObject(wintypes.HANDLE(accepted), 5000) == 0)
        finally:
            release(accepted)
    finally:
        release(event)


def portable_event():
    name = os.environ.get("DS3_STARTUP_EVENT", "")
    return name if name.startswith("Local\\DS3Covenant.Start.") else ""


def cancelled():
    return bool(portable_event()) and not supervisor()


def progress(phase):
    name = portable_event()
    if name:
        try:
            import mmap
            with mmap.mmap(-1, 4, tagname=name + ".phase") as status:
                status[0] = max(status[0], phase)
        except (OSError, ValueError):
            pass  # Progress reporting is optional. The readiness event is not.


def notify(message, error=True):
    ctypes.windll.user32.MessageBoxW(0, message, TITLE + "启动失败" if error else TITLE, 0x10 if error else 0x40)


def open_window(recording_tab, shown):
    progress(1)
    # Even the import of capture can fail, e.g. with an invalid external data root.
    from capture import enable_dpi
    dpi_mode = enable_dpi()
    from web_launcher import launch_web
    launch_web(dpi_mode, recording_tab, on_shown=shown, startup_cancelled=cancelled, on_progress=progress)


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
        shown = not portable_event() or supervisor(signal=True)
        return shown

    try:
        if cancelled():
            return 12
        mutex, duplicate = acquire()
        if duplicate:
            if not atlas:
                notify("请使用已打开的工具窗口。", False)
            return 0
        stage = "initialize"
        open_window(recording_tab, visible)
        return 12 if not shown and portable_event() else 0
    except Exception as exc:
        if not shown and cancelled():
            return 12
        transient = getattr(exc, "winerror", None) in (32, 33)
        status = 24
        logged = log_failure(exc, "running" if shown else stage, atlas, retry)
        if isinstance(exc, PermissionError):
            status = 21
            hint = "请把整个工具解压到有写入权限的文件夹。"
        elif isinstance(exc, (ImportError, FileNotFoundError)):
            status = 22
            hint = "请完整解压便携包，保留程序文件夹。源码版请先运行 setup.bat。"
        elif "webview" in str(exc).lower() or hasattr(exc, "HResult"):
            status = 23
            hint = "请检查 Microsoft Edge WebView2 运行时是否可用。"
        elif stage == "singleton":
            hint = "无法确认工具是否已打开，请检查当前用户的访问权限。"
        else:
            hint = "请检查程序文件和数据目录是否完整、可写。"
    finally:
        if mutex:
            release(mutex)
    if not shown and not retry and transient:
        if supervisor():
            return RETRY
        try:
            restart_source(recording_tab, atlas)
            return 0
        except OSError as exc:
            logged = log_failure(exc, "restart", atlas, True) or logged
    if not shown and supervisor():
        return status  # The parent owns this error. A failure never signals readiness.
    message = "窗口运行时出现异常。" if shown else ("重试后仍未启动。" if retry else "启动未完成。")
    notify(message + "\n" + hint + ("\n本机诊断记录在 " + logged if logged else ""))
    return 1


if __name__ == "__main__":
    raise SystemExit(main("--recording" in sys.argv[1:]))
