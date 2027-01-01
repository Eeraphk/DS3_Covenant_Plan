"""Windows process tests on disposable copies. Desktop tests require --windows. Never starts a game."""
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import hashlib
import ctypes
from contextlib import contextmanager
from ctypes import wintypes
import threading
import time
import os
import shutil
import subprocess
import sys
import unittest

import portable

MANAGED = (
    "pythonnet/runtime/Python.Runtime.dll",
    "webview/lib/Microsoft.Web.WebView2.Core.dll",
    "webview/lib/Microsoft.Web.WebView2.WinForms.dll",
)
SITE = portable.RUNTIME + "Lib/site-packages/"
ZONE = b"[ZoneTransfer]\r\nZoneId=3\r\n"
EXE = "启动誓约胜利之剑.exe"
CHECKER = "启动检查（无法启动时使用）.exe"
ATLAS_ENTRY = "启动全收集图鉴.exe"
ATLAS_APP = "程序文件/apps/atlas/bin/Release/全收集图鉴.exe"
RESTORE = "修复并启动"
SOURCE = "我确认此包来自 Eeraphk / DS3_Covenant_Plan 官方发布页"
FIX = "修复并启动"
WINDOWS = "--windows" in sys.argv
if WINDOWS:
    sys.argv.remove("--windows")


def window_texts(pid):
    """Read only windows belonging to the disposable process launched by this test."""
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.SendMessageTimeoutW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                         wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t))
    texts = {}
    enum = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @enum
    def collect(handle, child):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(wintypes.HWND(handle), ctypes.byref(owner))
        if owner.value == pid and user.IsWindowVisible(wintypes.HWND(handle)):
            buf = ctypes.create_unicode_buffer(16384)
            received = ctypes.c_size_t()
            if user.SendMessageTimeoutW(handle, 13, len(buf), ctypes.addressof(buf), 2, 500, ctypes.byref(received)):
                texts[handle] = buf.value
            if not child:
                user.EnumChildWindows(wintypes.HWND(handle), collect, 1)
        return True

    user.EnumWindows(collect, 0)
    return texts


def button(process, caption, wait=9, *, after_text=None):
    until = time.monotonic() + wait
    texts = {}
    while time.monotonic() < until and process.poll() is None:
        texts = window_texts(process.pid)
        # A view can swap child windows while EnumChildWindows is running.
        if after_text and not any(after_text in value for value in texts.values()):
            time.sleep(.08)
            continue
        for handle, text in texts.items():
            if text == caption:
                owner = wintypes.DWORD()
                user = ctypes.windll.user32
                user.GetWindowThreadProcessId(wintypes.HWND(handle), ctypes.byref(owner))
                if owner.value == process.pid:
                    user.PostMessageW(wintypes.HWND(handle), 0x00f5, 0, 0)  # BM_CLICK
                    return "\n".join(texts.values())
        time.sleep(.08)
    raise AssertionError((caption, process.poll(), list(texts.values())[:6]))


def tag(path):
    return Path(str(path) + ":Zone.Identifier")


def control(process, caption, *, enabled=True, wait=6):
    user = ctypes.windll.user32
    end = time.monotonic() + wait
    while process.poll() is None and time.monotonic() < end:
        fields = window_texts(process.pid)
        for handle, value in fields.items():
            if value == caption and bool(user.IsWindowEnabled(wintypes.HWND(handle))) == enabled:
                return wintypes.HWND(handle)
        time.sleep(.06)
    raise AssertionError((caption, enabled, process.poll(), list(window_texts(process.pid).values())[:8]))


class PortableStart(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory(prefix="DS3 中文 #")
        self.addCleanup(portable.finish_io, scratch.cleanup)
        self.root = Path(scratch.name)
        self.program = self.root / "程序文件"
        self.dlls = [self.root / SITE / name for name in MANAGED]
        pins = portable.lock()
        with ZipFile(inputs) as z:
            for name in MANAGED:
                key = SITE + name
                data = z.read(portable.NAME + "/" + key)
                self.assertEqual(hashlib.sha256(data).hexdigest(), pins[key])
                portable.write(self.root, key, data)
        self.entry = self.root / EXE
        portable.compile_entry(self.entry, "FARM", self.root)
        self.addCleanup(portable.finish_io, self.entry.unlink)

    def check_text(self):
        return subprocess.run([self.entry, "--check", "--text"], cwd=self.root,
                              capture_output=True, encoding="utf-8-sig", timeout=18)

    def open_entry(self, *args):
        return self.open_executable(self.entry, *args)

    def open_executable(self, exe, *args):
        # Drive only these disposable windows by verified process ID. Avoid
        # taking focus and receiving the desktop user's Enter/Escape input.
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = 4  # SW_SHOWNOACTIVATE
        process = subprocess.Popen([exe, *args], cwd=self.root, startupinfo=info)

        def close_test_dialog():
            if process.poll() is None:
                for handle in window_texts(process.pid):
                    hwnd = wintypes.HWND(handle)
                    if not ctypes.windll.user32.GetParent(hwnd):
                        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)
                process.wait(8)

        self.addCleanup(close_test_dialog)
        return process

    def atlas_stub(self, code=0):
        app = self.root / ATLAS_APP
        app.parent.mkdir(exist_ok=True, parents=True)
        cs = self.root / "AtlasProbe.cs"
        cs.write_text('class Probe { static int Main() { System.IO.File.AppendAllText("opened.txt","1"); return %d; } }' % code, "ascii")
        csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run([csc, "/nologo", "/target:winexe", "/platform:x64", "/out:" + str(app), cs], check=True)

    def add_startup(self, *, atlas=False, stub=False):
        pins = portable.lock()
        with ZipFile(inputs) as z:
            if atlas:
                for key in (ATLAS_ENTRY, ATLAS_APP):
                    if stub and key == ATLAS_APP:
                        self.atlas_stub()
                    else:
                        portable.write(self.root, key, z.read(portable.NAME + "/" + key))
            for name in pins:
                if not name.startswith(portable.RUNTIME) or (self.root / name).exists():
                    continue
                if name.startswith((SITE+"numpy/", SITE+"cv2/", SITE+"numpy.libs/")):
                    continue
                data = z.read(portable.NAME + "/" + name)
                self.assertEqual(hashlib.sha256(data).hexdigest(), pins[name])
                portable.write(self.root, name, data)
        app = portable.ROOT / "apps/covenant"
        for path in [*app.glob("*.py"), *[app/"ui"/n for n in ("index.html", "theme.css", "interface.js")]]:
            portable.write(self.root, portable.APP + path.relative_to(app).as_posix(), path.read_bytes())

    def old_tree(self):
        old = self.root / "旧目录 # 1"
        with ZipFile(inputs) as z:
            for name in z.namelist():
                key = name.split("/", 1)[1]
                if (key == EXE or (key.startswith(portable.APP) and key.endswith((".py", ".js", ".css", ".html")))
                        or (key.startswith(portable.RUNTIME) and not key.startswith(
                            (SITE+"numpy/", SITE+"cv2/", SITE+"numpy.libs/")))):
                    portable.check_name(key)
                    portable.write(old, key, z.read(name))
        return old

    def child_fixture(self, program, *, include_checker=False):
        """Compile a disposable pair with a deterministic child at the OS process boundary."""
        self.add_startup(atlas=include_checker, stub=include_checker)
        source = self.root / "fixture"
        shutil.copytree(portable.ROOT / "scripts", source / "scripts")
        app = self.program / "apps/covenant"
        (app / "launcher.py").write_text(program, "utf-8")
        shutil.copytree(app, source / "apps/covenant")
        portable.finish_io(self.entry.unlink)
        subprocess.run([sys.executable, "-B", "-c",
                        "from pathlib import Path; import sys, portable; "
                        "p = Path(sys.argv[1]); portable.compile_entry(p, 'FARM', p.parent); "
                        "sys.argv[2] and portable.compile_entry(p.parent / sys.argv[2], 'CHECK', p.parent)",
                        self.entry, CHECKER if include_checker else ""], cwd=source / "scripts", check=True)

    def shared_checker(self):
        self.add_startup(atlas=True)
        checker = self.root / CHECKER
        portable.compile_entry(checker, "CHECK", self.root)
        return checker

    def shared_text(self, checker):
        return subprocess.run([checker, "--check", "--text"], cwd=self.root,
                              capture_output=True, encoding="utf-8-sig", timeout=18)

    def assert_consent_is_clear(self, proc, caption):
        # The owner-drawn WinForms checkbox returns zero to BM_GETCHECK even
        # while checked. Verify its visible state and both real transitions.
        control(proc, SOURCE)
        control(proc, "请先核对来源")
        control(proc, caption, enabled=False)
        button(proc, SOURCE)
        control(proc, "已确认来源")
        control(proc, caption)
        button(proc, SOURCE)
        control(proc, "请先核对来源")
        control(proc, caption, enabled=False)

    def test_shared_report_catches_a_missing_atlas_even_when_sword_is_healthy(self):
        checker = self.shared_checker()
        (self.root / ATLAS_APP).unlink()
        before = sorted(self.root.rglob("*"))
        report = self.shared_text(checker)
        self.assertEqual(report.returncode, 1)
        self.assertIn("全收集图鉴.exe missing", report.stdout)
        self.assertIn("启动全收集图鉴.exe OK", report.stdout)
        self.assertIn("启动誓约胜利之剑.exe OK", report.stdout)
        self.assertNotIn(str(self.root), report.stdout)
        self.assertEqual(self.check_text().returncode, 0)
        self.assertEqual(before, sorted(self.root.rglob("*")))

    def test_shared_report_keeps_wpf_and_sword_dependencies_independent(self):
        checker = self.shared_checker()
        (self.root / SITE / "webview/lib/runtimes/win-x64/native/WebView2Loader.dll").unlink()
        tag(self.root / ATLAS_APP).write_bytes(ZONE)
        result = self.shared_text(checker)
        self.assertEqual(result.returncode, 1)
        self.assertIn("誓约胜利之剑 · 异常", result.stdout)
        self.assertIn("全收集图鉴 · 正常", result.stdout)
        self.assertIn("WebView2Loader.dll missing", result.stdout)
        for assembly in ("PresentationCore", "PresentationFramework", "WindowsBase", "System.Xaml"):
            self.assertIn(assembly + " OK", result.stdout)
        self.assertNotIn("repairable=", result.stdout)
        self.assertEqual(tag(self.root / ATLAS_APP).read_bytes(), ZONE)
        self.assertFalse((self.root / "用户数据").exists())

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_shared_checker_opens_on_broken_atlas_and_switches_without_a_second_report(self):
        checker = self.shared_checker()
        atlas = self.root / ATLAS_APP
        atlas.write_bytes(b"unexpected version")
        for args in [(), ("--check",)]:
            proc = self.open_executable(checker, *args)
            header = control(proc, "图鉴启动检查未通过")
            control(proc, "全收集图鉴 · 异常")
            text = button(proc, "查看原文")
            self.assertNotIn(SOURCE, text)
            raw = button(proc, "返回明细", after_text="全收集图鉴.exe hash-mismatch")
            self.assertNotIn("WebView2Loader.dll", raw)
            button(proc, "誓约胜利之剑 · 需注意")
            self.assertEqual(control(proc, "部分采集组件异常").value, header.value)
            button(proc, "全收集图鉴 · 异常")
            control(proc, "图鉴启动检查未通过")
            button(proc, "关闭")
            self.assertEqual(proc.wait(6), 1)
            self.assertEqual(atlas.read_bytes(), b"unexpected version")

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_shared_recheck_refreshes_both_tools_and_never_carries_consent(self):
        checker = self.shared_checker()
        tag(self.dlls[0]).write_bytes(ZONE)
        proc = self.open_executable(checker)
        button(proc, SOURCE)
        control(proc, FIX)
        button(proc, "全收集图鉴 · 正常")
        control(proc, "图鉴启动组件正常")
        self.assertNotIn(SOURCE, window_texts(proc.pid).values())
        button(proc, "誓约胜利之剑 · 可修复")
        control(proc, FIX, enabled=False)
        button(proc, "全收集图鉴 · 正常")
        (self.root / ATLAS_ENTRY).write_bytes(b"another build")
        tag(self.dlls[0]).unlink()
        button(proc, "重新检查")
        control(proc, "图鉴启动检查未通过")
        control(proc, "全收集图鉴 · 异常")
        button(proc, "誓约胜利之剑 · 需注意")
        control(proc, "部分采集组件异常")
        button(proc, "关闭")
        self.assertEqual(proc.wait(6), 1)

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_atlas_recovery_is_inline_and_only_offered_after_a_trusted_match(self):
        checker = self.shared_checker()
        app = self.root / ATLAS_APP
        app.unlink()
        before = sorted(self.root.rglob("*"))
        for args in [("--check",), ()]:
            proc = self.open_executable(checker, *args)
            control(proc, "图鉴缺少启动文件")
            control(proc, "全收集图鉴 · 可修复")
            if args:
                self.assertNotIn(SOURCE, window_texts(proc.pid).values())
                self.assertNotIn(RESTORE, window_texts(proc.pid).values())
            else:
                control(proc, RESTORE, enabled=False)
                button(proc, SOURCE)
                control(proc, RESTORE)
            button(proc, "关闭")
            self.assertEqual(proc.wait(5), 1)
            self.assertEqual(sorted(self.root.rglob("*")), before)
        (self.root / ATLAS_ENTRY).write_bytes(b"mixed versions")
        proc = self.open_executable(checker)
        text = button(proc, "关闭", after_text="图鉴启动检查未通过")
        self.assertNotIn(SOURCE, text)
        self.assertNotIn(RESTORE, text)
        self.assertEqual(proc.wait(5), 1)
        self.assertFalse(app.exists())

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_atlas_restores_both_known_files_without_touching_sword_marks_or_player_data(self):
        self.add_startup(atlas=True, stub=True)
        checker = self.root / CHECKER
        portable.compile_entry(checker, "CHECK", self.root)
        tag(self.dlls[0]).write_bytes(ZONE)
        stock = {self.root / key: (self.root / key).read_bytes() for key in (ATLAS_ENTRY, ATLAS_APP)}
        prefs = self.root / "用户数据/图鉴/backup-folder.txt"
        prefs.parent.mkdir(parents=True)
        prefs.write_bytes(b"keep this preference")
        before = sorted(self.root.rglob("*"))
        for file in stock:
            file.unlink()
        proc = self.open_executable(checker)
        header = control(proc, "检测到下载限制")
        button(proc, SOURCE)
        control(proc, FIX)
        button(proc, "全收集图鉴 · 可修复")
        control(proc, RESTORE, enabled=False)
        button(proc, SOURCE)
        action = control(proc, RESTORE)
        for _ in range(2):
            ctypes.windll.user32.PostMessageW(action, 0x00f5, 0, 0)
        control(proc, "全收集图鉴 · 正常", wait=12)
        self.assertEqual(control(proc, "检测到下载限制").value, header.value)
        probe = (self.root / ATLAS_APP).parent / "opened.txt"
        self.assertEqual(probe.read_text(), "1")
        control(proc, FIX, enabled=False)
        button(proc, "关闭")
        self.assertEqual(proc.wait(7), 1)
        self.assertEqual(tag(self.dlls[0]).read_bytes(), ZONE)
        self.assertEqual(prefs.read_bytes(), b"keep this preference")
        for path, content in stock.items():
            self.assertEqual(path.read_bytes(), content)
            self.assertFalse(tag(path).exists())
        self.assertEqual(sorted(self.root.rglob("*")), sorted(before + [probe]))

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_fixing_sword_keeps_pending_atlas_visible_and_requires_new_consent(self):
        self.child_fixture(
            "import ctypes, os\n"
            "k=ctypes.windll.kernel32\n"
            "name=os.environ['DS3_STARTUP_EVENT']\n"
            "event=k.OpenEventW(2,False,name)\n"
            "ack=k.OpenEventW(0x100000,False,name+'.accepted')\n"
            "assert k.SetEvent(event) and k.WaitForSingleObject(ack,5000)==0\n", include_checker=True)
        tag(self.root / CHECKER).write_bytes(ZONE)
        entry = self.root / ATLAS_ENTRY
        original = entry.read_bytes()
        entry.unlink()
        tag(self.dlls[0]).write_bytes(ZONE)
        proc = self.open_executable(self.root / CHECKER)
        title = control(proc, "检测到下载限制")
        button(proc, SOURCE)
        button(proc, FIX)
        control(proc, "全收集图鉴 · 可修复", wait=22)
        self.assertEqual(control(proc, "图鉴缺少启动文件").value, title.value)
        self.assertFalse(entry.exists())
        self.assertFalse(tag(self.dlls[0]).exists())
        control(proc, RESTORE, enabled=False)
        button(proc, SOURCE)
        button(proc, RESTORE)
        self.assertEqual(proc.wait(12), 0)
        self.assertEqual(entry.read_bytes(), original)
        self.assertEqual(tag(entry).read_bytes(), ZONE)
        self.assertEqual(((self.root / ATLAS_APP).parent / "opened.txt").read_text(), "1")

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_an_atlas_file_arriving_after_consent_stops_the_whole_repair(self):
        checker = self.shared_checker()
        app, entry = self.root / ATLAS_APP, self.root / ATLAS_ENTRY
        original = app.read_bytes()
        app.unlink()
        entry.unlink()
        proc = self.open_executable(checker)
        button(proc, SOURCE)
        control(proc, RESTORE)
        app.write_bytes(original)
        button(proc, RESTORE)
        control(proc, "文件已变化，未执行修复")
        control(proc, RESTORE, enabled=False)
        button(proc, "关闭")
        self.assertEqual(proc.wait(6), 13)
        self.assertFalse(entry.exists())
        self.assertEqual(app.read_bytes(), original)

    def test_atlas_incomplete_folder_unsafe_file_or_ambiguous_origin_is_diagnostic_only(self):
        checker = self.shared_checker()
        app, entry = self.root / ATLAS_APP, self.root / ATLAS_ENTRY
        original = app.read_bytes()
        entry.unlink()
        app.unlink()
        app.parent.rmdir()
        report = self.shared_text(checker)
        self.assertIn("missing-directory", report.stdout)
        self.assertNotIn("atlas-missing=", report.stdout)
        self.assertFalse(app.parent.exists())
        app.parent.mkdir()
        app.write_bytes(original)
        alias = self.root / "samefile.exe"
        os.link(app, alias)
        report = self.shared_text(checker)
        self.assertIn("unsafe-link", report.stdout)
        self.assertNotIn("atlas-missing=", report.stdout)
        alias.unlink()
        tag(checker).write_bytes(b"[ZoneTransfer]\r\nZoneId=3\r\nZoneId=1\r\n")
        report = self.shared_text(checker)
        self.assertIn("atlas-source-unavailable", report.stdout)
        self.assertNotIn("atlas-missing=", report.stdout)
        self.assertFalse(entry.exists())

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_missing_atlas_launcher_message_points_to_the_shared_checker(self):
        outer = self.root / ATLAS_ENTRY
        (self.root / ATLAS_APP).parent.mkdir(parents=True)
        portable.compile_entry(outer, "ATLAS", self.root)
        proc = self.open_executable(outer)
        control(proc, "启动失败")
        try:
            visible = "\n".join(window_texts(proc.pid).values())
            self.assertIn(CHECKER, visible)
            self.assertIn("全收集图鉴", visible)
        finally:
            ctypes.windll.user32.PostMessageW(control(proc, "启动失败"), 0x0010, 0, 0)
            self.assertEqual(proc.wait(6), 1)

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_failed_entry_routes_to_original_report_in_both_directions(self):
        self.add_startup(atlas=True, stub=True)
        outer = self.root / ATLAS_ENTRY
        for path, symbol in ((outer, "ATLAS"), (self.entry, "FARM")):
            portable.finish_io(path.unlink)
            portable.compile_entry(path, symbol, self.root)
        checker = self.root / CHECKER
        portable.compile_entry(checker, "CHECK", self.root)
        tag(self.dlls[0]).write_bytes(ZONE)
        portable.finish_io((self.root / ATLAS_APP).unlink)
        report = self.open_entry()
        title = control(report, "检测到下载限制")
        control(report, "全收集图鉴 · 可修复")
        button(report, SOURCE)
        control(report, FIX)
        failed = self.open_executable(outer)
        self.assertEqual(failed.wait(10), 1)
        self.assertEqual(control(report, "图鉴缺少启动文件").value, title.value)
        self.assert_consent_is_clear(report, FIX)
        button(report, "查看原文")
        details = button(report, "返回明细", after_text="Windows 错误 2")
        self.assertIn("Windows 错误 2", details)
        again = self.open_entry("--recording")
        self.assertEqual(again.wait(7), 14)
        self.assertEqual(control(report, "检测到下载限制").value, title.value)
        self.assert_consent_is_clear(report, FIX)
        button(report, "取消")
        self.assertEqual(report.wait(6), 12)
        self.assertEqual(tag(self.dlls[0]).read_bytes(), ZONE)
        self.assertFalse((self.root / ATLAS_APP).exists())

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_atlas_recovery_reports_failed_child_without_recursion(self):
        self.add_startup(atlas=True)
        app = self.root / ATLAS_APP
        portable.finish_io(app.unlink)
        self.atlas_stub(25)
        checker = self.root / CHECKER
        portable.compile_entry(checker, "CHECK", self.root)
        portable.finish_io(app.unlink)
        proc = self.open_executable(checker)
        button(proc, SOURCE)
        button(proc, FIX)
        control(proc, "已修复，图鉴启动失败", wait=12)
        button(proc, "查看原文")
        self.assertIn("图鉴退出码 25", button(proc, "关闭", after_text="图鉴退出码 25"))
        self.assertEqual(proc.wait(6), 13)
        self.assertEqual((app.parent / "opened.txt").read_text(), "1")

    def atlas_test_entry(self):
        # A short-lived child lets us observe a genuine process exit without
        # needing a second real atlas instance or reading player data.
        outer = self.root / ATLAS_ENTRY
        app = self.root / ATLAS_APP
        app.parent.mkdir(parents=True)
        portable.compile_entry(outer, "ATLAS", self.root)
        source = self.root / "AtlasExit.cs"
        source.write_text('class Stub { static int Main() { '
                          'System.IO.File.AppendAllText("started.txt","1"); return 25; } }', "ascii")
        csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run([csc, "/nologo", "/target:winexe", "/platform:x64", "/out:" + str(app), source],
                       cwd=self.root, check=True)
        return outer, app

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_atlas_reports_the_child_exit_code_and_never_starts_it_twice(self):
        outer, app = self.atlas_test_entry()
        proc = self.open_executable(outer)
        title = control(proc, "启动失败")
        try:
            visible = "\n".join(window_texts(proc.pid).values())
            self.assertIn("图鉴退出码 25", visible)
            self.assertIn(CHECKER, visible)
            self.assertEqual((app.parent / "started.txt").read_text(), "1")
        finally:
            ctypes.windll.user32.PostMessageW(title, 0x0010, 0, 0)
            self.assertEqual(proc.wait(6), 1)

    @contextmanager
    def file_lock(self, app, *, wait=True):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        open_file = kernel.CreateFileW
        open_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                              wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        open_file.restype = wintypes.HANDLE
        def acquire():
            handle = open_file(str(app), 0x80000000, 0, None, 3, 0, None)
            if handle == wintypes.HANDLE(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            return handle
        lock = portable.finish_io(acquire) if wait else acquire()
        try:
            yield
        finally:
            kernel.CloseHandle(wintypes.HANDLE(lock))

    def briefly_lock(self, path, seconds):
        ready = threading.Event()
        def busy():
            with self.file_lock(path):
                ready.set()
                time.sleep(seconds)
        scanner = threading.Thread(target=busy)
        scanner.start()
        self.addCleanup(scanner.join)
        self.assertTrue(ready.wait(8))
        return scanner

    def test_shared_check_waits_for_a_brief_lock_on_either_tool(self):
        checker = self.shared_checker()
        for path in (self.dlls[0], self.root / ATLAS_APP):
            with self.subTest(component=path.name):
                scanner = self.briefly_lock(path, 1.25)
                report = self.shared_text(checker)
                scanner.join()
                self.assertEqual(report.returncode, 0, report.stdout[:350] + report.stdout[-460:])
                self.assertIn("全收集图鉴 · 正常", report.stdout)

    def test_missing_ctypes_dependency_only_blocks_sword(self):
        checker = self.shared_checker()
        portable.finish_io((self.program / "runtime/DLLs/libffi-8.dll").unlink)
        report = self.shared_text(checker)
        self.assertIn("libffi-8.dll missing", report.stdout)
        self.assertIn("全收集图鉴 · 正常", report.stdout)
        self.assertNotIn("repairable=", report.stdout)
        self.assertEqual(report.returncode, 1)

    def test_bootstrap_libraries_remain_readable_until_child_finishes(self):
        # Simulate contention after preflight but before the first ctypes import.
        self.child_fixture(
            "import os, time\n"
            "open('waiting', 'xb').close()\n"
            "for i in range(250):\n"
            "    if os.path.exists('proceed'): break\n"
            "    time.sleep(.04)\n"
            "import ctypes\n"
            "os._exit(23)\n")
        app = self.program / "apps/covenant"
        child = subprocess.Popen([self.entry, "--from-atlas"], cwd=self.root)
        paths = [self.program / "runtime/DLLs" / name for name in ("_ctypes.pyd", "libffi-8.dll")]
        try:
            deadline = time.monotonic() + 9
            while time.monotonic() < deadline and not (app / "waiting").exists() and child.poll() is None:
                time.sleep(.04)
            self.assertTrue((app / "waiting").is_file())
            for path in paths:
                with self.subTest(file=path.name):
                    with self.assertRaises(PermissionError) as conflict:
                        with self.file_lock(path, wait=False):
                            pass  # Only ask for exclusive reading.
                    self.assertIn(conflict.exception.winerror, (32, 33))
        finally:
            (app / "proceed").touch()
            child.wait(10)
        self.assertNotEqual(child.returncode, 0)
        self.assertIn("code=23", (app / "data/startup.log").read_text("utf8"))
        for path in paths:
            with self.file_lock(path):
                pass

    def test_busy_atlas_is_not_reported_as_missing_or_repairable(self):
        checker = self.shared_checker()
        with self.file_lock(self.root / ATLAS_APP):
            report = self.shared_text(checker)
            self.assertEqual(report.returncode, 1)
            self.assertIn("全收集图鉴.exe file-busy", report.stdout)
            self.assertNotIn("全收集图鉴 · 可修复", report.stdout)
        self.assertIn("全收集图鉴 · 正常", self.shared_text(checker).stdout)

    def test_checker_build_waits_for_the_release_files_to_be_readable(self):
        self.add_startup(atlas=True)
        self.briefly_lock(self.root / ATLAS_APP, .85)
        checker = self.root / CHECKER
        portable.compile_entry(checker, "CHECK", self.root)
        self.assertIn("全收集图鉴 · 正常", self.shared_text(checker).stdout)

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_atlas_waits_for_a_brief_file_lock_before_its_first_child(self):
        outer, app = self.atlas_test_entry()
        with self.file_lock(app):
            proc = self.open_executable(outer)
            time.sleep(1.25)
        title = control(proc, "启动失败")
        try:
            self.assertIn("图鉴退出码 25", "\n".join(window_texts(proc.pid).values()))
            self.assertEqual((app.parent / "started.txt").read_text(), "1")
        finally:
            ctypes.windll.user32.PostMessageW(title, 0x0010, 0, 0)
            self.assertEqual(proc.wait(6), 1)

    def test_marked_managed_components_are_all_reported_without_changes(self):
        for dll in self.dlls:
            tag(dll).write_bytes(ZONE)
        before = sorted(self.root.rglob("*"))
        result = self.check_text()
        self.assertNotEqual(result.returncode, 0)
        for dll in self.dlls:
            self.assertIn(dll.name + " zone=3 hr=0x80131515", result.stdout)
            self.assertEqual(tag(dll).read_bytes(), ZONE)
        self.assertEqual(before, sorted(self.root.rglob("*")))
        self.assertNotIn(str(self.root), result.stdout)

    def test_same_name_modified_dll_and_missing_file_are_not_repairable(self):
        self.dlls[1].write_bytes(b"wrong version")
        tag(self.dlls[1]).write_bytes(ZONE)
        self.dlls[2].unlink()
        result = self.check_text()
        self.assertIn("Core.dll hash-mismatch", result.stdout)
        self.assertIn("WinForms.dll missing", result.stdout)
        self.assertIn("Python.Runtime.dll zone=none OK", result.stdout)
        self.assertNotIn("repairable", result.stdout)
        self.assertNotEqual(result.returncode, 0)

    def test_hard_link_is_never_a_repair_target(self):
        alias = self.root / "elsewhere.bin"
        try:
            os.link(self.dlls[0], alias)
        except PermissionError:
            self.skipTest("Creating a hard link requires a normal NTFS test folder")
        tag(alias).write_bytes(ZONE)
        result = self.check_text()
        self.assertIn("Python.Runtime.dll unsafe-link", result.stdout)
        self.assertNotIn("repairable", result.stdout)
        self.assertEqual(tag(alias).read_bytes(), ZONE)

    def test_three_healthy_dlls_are_not_a_complete_portable_release(self):
        result = self.check_text()
        self.assertIn("pythonw.exe missing", result.stdout)
        self.assertIn("launcher.py missing", result.stdout)
        self.assertNotEqual(result.returncode, 0)

    def test_two_remaining_download_blocks_offer_one_exact_repair(self):
        self.add_startup()
        for dll in self.dlls[1:]:
            tag(dll).write_bytes(ZONE)
        result = self.check_text()
        self.assertIn("repairable=2", result.stdout)
        self.assertIn("Python.Runtime.dll zone=none OK", result.stdout)
        self.assertNotIn("pythonw.exe missing", result.stdout)
        self.assertIn("WebView2.Core.dll zone=3 hr=0x80131515", result.stdout)
        self.assertIn("WebView2.WinForms.dll zone=3 hr=0x80131515", result.stdout)
        self.assertFalse((self.program / "apps/covenant/data").exists())

    def test_incomplete_x64_bridge_blocks_even_an_otherwise_eligible_repair(self):
        self.add_startup()
        tag(self.dlls[0]).write_bytes(ZONE)
        (self.root / SITE / "webview/lib/runtimes/win-x64/native/WebView2Loader.dll").unlink()
        result = self.check_text()
        self.assertIn("WebView2Loader.dll missing", result.stdout)
        self.assertNotIn("repairable", result.stdout)

    def test_read_only_report_includes_os_prerequisites_and_real_runtime_version(self):
        self.add_startup()
        result = self.check_text()
        self.assertRegex(result.stdout, r"NET Framework Release=\d{6}")
        self.assertRegex(result.stdout, r"WebView2 Runtime=(?:\d+\.\d+\.\d+\.\d+|unavailable)")
        self.assertIn("v1.0.2", result.stdout)
        self.assertNotIn("repairable=", result.stdout)
        self.assertNotIn("startup.log", result.stdout)
        self.assertEqual(result.returncode, int("Runtime=unavailable" in result.stdout))

    def test_direct_entry_rejects_damaged_code_before_launching_python(self):
        # No Python runtime or desktop is available in this deliberately incomplete tree.
        (self.program / "apps/covenant").mkdir(parents=True)
        (self.program / "apps/covenant/launcher.py").write_text("pass")
        result = subprocess.run([self.entry, "--from-atlas"], cwd=self.root, timeout=12)
        self.assertEqual(result.returncode, 11)
        log = (self.program / "apps/covenant/data/startup.log").read_text("utf8")
        self.assertIn("stage=preflight", log)
        self.assertIn("launcher.py hash-mismatch", log)
        self.assertNotIn("attempt=2", log)
        self.assertNotIn(str(self.root), log)

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_check_window_is_read_only_and_copyable(self):
        self.add_startup()
        tag(self.dlls[0]).write_bytes(ZONE)
        proc = self.open_entry("--check")
        visible = button(proc, "查看原文")
        self.assertIn("只读", visible)
        self.assertIn("检测到下载限制", visible)
        self.assertIn("检查明细", visible)
        self.assertIn("复制诊断", visible)
        self.assertNotIn(FIX, visible)
        self.assertNotIn(SOURCE, visible)
        self.assertNotIn("确认来源并修复", visible)
        diagnostic = "Python.Runtime.dll zone=3 hr=0x80131515"
        original = button(proc, "返回明细", after_text=diagnostic)
        self.assertIn("诊断原文", original)
        self.assertIn(diagnostic, original)
        self.assertIn("检查明细", button(proc, "关闭", after_text="查看原文"))
        self.assertNotEqual(proc.wait(5), 0)
        self.assertEqual(tag(self.dlls[0]).read_bytes(), ZONE)

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_approval_stays_in_the_original_report_and_closing_never_writes(self):
        checker = self.shared_checker()
        for dll in self.dlls:
            tag(dll).write_bytes(ZONE)
        for entry, close, code in [(checker, "关闭", 1), (self.entry, "取消", 12)]:
            with self.subTest(entry=entry.name):
                proc = self.open_executable(entry)
                original = control(proc, "检测到下载限制")
                action = control(proc, FIX, enabled=False, wait=2)
                self.assert_consent_is_clear(proc, FIX)
                button(proc, SOURCE)
                self.assertEqual(control(proc, FIX).value, action.value)
                self.assertEqual(control(proc, "检测到下载限制").value, original.value)
                self.assertEqual([tag(f).read_bytes() for f in self.dlls], [ZONE]*3)
                button(proc, SOURCE)
                control(proc, FIX, enabled=False)
                button(proc, SOURCE)
                control(proc, FIX)
                button(proc, close)
                self.assertEqual(proc.wait(5), code)
                self.assertEqual([tag(f).read_bytes() for f in self.dlls], [ZONE]*3)
                self.assertFalse((self.root / portable.APP / "data").exists())

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_checker_offers_inline_consent_only_for_a_verified_repair(self):
        checker = self.shared_checker()
        tag(self.dlls[0]).write_bytes(ZONE)
        for args, show in [((), True), (("--check",), False)]:
            proc = self.open_executable(checker, *args)
            text = button(proc, "关闭", after_text="检测到下载限制")
            self.assertEqual(FIX in text, show)
            self.assertEqual(SOURCE in text, show)
            self.assertNotIn("确认来源并修复", text)
            self.assertEqual(proc.wait(6), 1)
            self.assertEqual(tag(self.dlls[0]).read_bytes(), ZONE)
        # The authorized entry can change between displaying the report
        # and submitting the action. Never trust the stale report.
        proc = self.open_executable(checker)
        button(proc, "查看原文", after_text="检测到下载限制")
        button(proc, SOURCE, after_text="诊断原文")
        control(proc, FIX)
        self.entry.write_bytes(b"replaced")
        button(proc, FIX)
        text = button(proc, "关闭", after_text="文件已变化，未执行修复")
        self.assertNotIn(FIX, text)
        self.assertIn(EXE + " hash-mismatch", text)
        self.assertEqual(proc.wait(6), 13)
        self.assertEqual(tag(self.dlls[0]).read_bytes(), ZONE)

    def test_stale_review_cannot_start_a_healthy_application(self):
        self.child_fixture("from pathlib import Path\nPath('unexpected').touch()\nraise SystemExit(12)\n")
        result = subprocess.run([self.entry, "--review-repair"], cwd=self.root, timeout=7)
        self.assertEqual(result.returncode, 11)
        self.assertFalse((self.root / portable.APP / "unexpected").exists())
        self.assertFalse((self.root / portable.APP / "data").exists())

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_open_report_refreshes_after_an_external_repair_without_being_reopened(self):
        checker = self.shared_checker()
        tag(checker).write_bytes(ZONE)
        tag(self.dlls[0]).write_bytes(ZONE)
        proc = self.open_executable(checker)
        button(proc, "查看原文", after_text="检测到下载限制")
        button(proc, "返回明细", after_text="Python.Runtime.dll zone=3 hr=0x80131515")
        # Reproduce the change made in the other window, in this fixture only.
        tag(self.dlls[0]).unlink()
        deadline = time.monotonic() + 6
        while "检测到下载限制" in window_texts(proc.pid).values() and time.monotonic() < deadline:
            time.sleep(.1)
        text = button(proc, "查看原文")
        original = button(proc, "关闭", after_text="Python.Runtime.dll zone=")
        self.assertIn("Python.Runtime.dll zone=none OK", original, original)
        self.assertIn("部分采集组件异常", text)
        self.assertNotIn(FIX, text)
        self.assertNotIn("repairable=", original)
        self.assertEqual(proc.wait(6), 0)
        self.assertEqual(tag(checker).read_bytes(), ZONE)
        self.assertFalse((self.root / portable.APP / "data").exists())

    def add_capture_files(self):
        # add_startup intentionally skips large media packages. Restore only
        # the pinned files that the checker inspects, without importing them.
        pins = portable.lock()
        with ZipFile(inputs) as release:
            for path in portable.CAPTURE_FILES:
                key = SITE + path
                if not (self.root / key).exists():
                    data = release.read(portable.NAME + "/" + key)
                    self.assertEqual(hashlib.sha256(data).hexdigest(), pins[key])
                    portable.write(self.root, key, data)

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_shared_green_summary_requires_both_tools_and_never_implies_a_trial_launch(self):
        checker = self.shared_checker()
        self.add_capture_files()
        proc = self.open_executable(checker)
        control(proc, "两款工具的启动组件均正常")
        (self.root / ATLAS_APP).unlink()
        button(proc, "重新检查")
        control(proc, "全收集图鉴 · 可修复")
        control(proc, "誓约胜利之剑启动组件正常")
        visible = button(proc, "关闭")
        self.assertNotIn("两款工具的启动组件均正常", visible)
        self.assertEqual(proc.wait(6), 1)

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_check_window_distinguishes_success_warning_and_blocking_errors(self):
        self.add_startup()
        self.add_capture_files()

        def check(title, status, count):
            proc = self.open_entry("--check")
            visible = button(proc, "关闭", after_text=title)
            self.assertIn(count, visible)
            self.assertNotIn("确认来源并修复", visible)
            self.assertEqual(proc.wait(5), status)

        check("启动组件正常", 0, "项通过")
        (self.root / portable.APP / "raw_input.py").unlink()
        check("部分采集组件异常", 0, "1 项需关注")
        tag(self.dlls[0]).write_bytes(ZONE)
        check("检测到下载限制", 1, "2 项需关注")
        (self.root / portable.APP / "web_launcher.py").unlink()
        check("启动检查未通过", 1, "3 项需关注")
        self.assertEqual(tag(self.dlls[0]).read_bytes(), ZONE)
        self.assertFalse((self.root / portable.APP / "data").exists())

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_cancel_atlas_repair_does_not_write_or_start_anything(self):
        self.add_startup()
        for dll in self.dlls:
            tag(dll).write_bytes(ZONE)
        before = sorted(self.root.rglob("*"))
        proc = self.open_entry("--from-atlas")
        visible = button(proc, "查看原文", wait=4)
        self.assertIn("检测到下载限制", visible)
        self.assertIn("检查明细", visible)
        self.assertIn("官方发布页", visible)
        self.assertIn("来源不明", visible)
        self.assertIn("3 个", visible)
        self.assertIn(FIX, visible)
        self.assertIn(SOURCE, visible)
        original = button(proc, "返回明细", after_text="Python.Runtime.dll zone=3 hr=0x80131515")
        self.assertIn(FIX, button(proc, "取消", after_text="查看原文"))
        for dll in self.dlls:
            self.assertIn(dll.name, original)
            self.assertEqual(tag(dll).read_bytes(), ZONE)
        self.assertEqual(proc.wait(6), 12)
        self.assertEqual(before, sorted(self.root.rglob("*")))

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_confirmed_old_release_only_changes_the_three_named_markers(self):
        old = self.old_tree()
        files = [old / SITE / k for k in MANAGED]
        others = [old / "my file.dll", old / portable.APP / "settings.json",
                  old / portable.APP / "data/farm_progress.json", old / "用户数据/图鉴/example.txt"]
        for file in others:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"private progress must stay")
        for file in files + others:
            tag(file).write_bytes(ZONE)
        before = {p: hashlib.sha256(p.read_bytes()).digest() for p in old.rglob("*") if p.is_file()}
        proc = self.open_entry("--repair-existing", old, "--from-atlas")
        self.assertIn("3 个", button(proc, "确认来源并修复"))
        self.assertIn("复查通过", button(proc, "关闭", wait=25))
        self.assertEqual(proc.wait(5), 0)
        self.assertFalse(any(tag(f).exists() for f in files))
        for file in others:
            self.assertEqual(tag(file).read_bytes(), ZONE)
        after = {p: hashlib.sha256(p.read_bytes()).digest() for p in old.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_release_adds_a_read_only_entry_and_still_accepts_verified_original(self):
        names = set(portable.portable_source(portable.read_source())) | set(portable.lock()) | portable.BINARY
        self.assertIn("启动检查（无法启动时使用）.exe", names)
        self.assertIn("使用指南/修复旧版启动.exe", names)
        output = self.root / "copy"
        key = "程序文件/runtime/pythonw.exe"
        portable.materialize(inputs, output, {key: portable.lock()[key]}, names)
        self.assertEqual([key], [p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()])

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_both_entry_points_share_the_same_visible_repair_in_either_order(self):
        checker = self.shared_checker()
        tag(self.dlls[0]).write_bytes(ZONE)
        for original, other, close, code in [(checker, self.entry, "关闭", 1), (self.entry, checker, "取消", 12)]:
            with self.subTest(first=original.name):
                first = self.open_executable(original)
                title = control(first, "检测到下载限制")
                for exe in (other, original):
                    another = self.open_executable(exe)
                    self.assertEqual(another.wait(4), 14)
                    self.assertEqual(control(first, "检测到下载限制").value, title.value)
                    control(first, FIX, enabled=False)
                button(first, close)
                self.assertEqual(first.wait(5), code)
                self.assertEqual(tag(self.dlls[0]).read_bytes(), ZONE)

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_inline_action_keeps_its_window_until_one_child_is_ready(self):
        self.child_fixture(
            "import ctypes, os, pathlib, time\n"
            "with open('started.txt','a') as f: f.write('1')\n"
            "name = os.environ['DS3_STARTUP_EVENT']\n"
            "k = ctypes.windll.kernel32\n"
            "event = k.OpenEventW(2, False, name)\n"
            "ack = k.OpenEventW(0x100000, False, name+'.accepted')\n"
            "for _ in range(140):\n"
            "    if pathlib.Path('continue').exists(): break\n"
            "    time.sleep(.1)\n"
            "assert event and ack and k.SetEvent(event)\n"
            "assert k.WaitForSingleObject(ack,5000)==0\n"
            "pathlib.Path('ack').touch()\n", include_checker=True)
        app = self.root / portable.APP
        for f in self.dlls:
            tag(f).write_bytes(ZONE)
        proc = self.open_executable(self.root / CHECKER)
        heading = control(proc, "检测到下载限制")
        button(proc, SOURCE)
        action = control(proc, FIX)
        # Two queued clicks must never submit two repairs.
        for _ in range(2):
            ctypes.windll.user32.PostMessageW(action, 0x00f5, 0, 0)
        opening = control(proc, "正在打开誓约胜利之剑…", wait=22)
        self.assertEqual(heading.value, opening.value)
        self.assertNotIn(SOURCE, window_texts(proc.pid).values())
        self.assertFalse(any(tag(f).exists() for f in self.dlls))
        (app / "continue").touch()
        self.assertEqual(proc.wait(9), 0)
        for _ in range(60):
            if (app / "ack").exists():
                break
            time.sleep(.05)
        self.assertTrue((app / "ack").exists())
        self.assertEqual((app / "started.txt").read_text(), "1")

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_failure_after_inline_repair_stays_in_the_report(self):
        self.child_fixture("raise SystemExit(23)\n", include_checker=True)
        tag(self.dlls[1]).write_bytes(ZONE)
        proc = self.open_executable(self.root / CHECKER)
        title = control(proc, "检测到下载限制")
        button(proc, SOURCE)
        control(proc, FIX)
        button(proc, FIX)
        failed = control(proc, "已修复，主界面启动失败", wait=23)
        self.assertEqual(failed.value, title.value)
        self.assertNotIn(SOURCE, window_texts(proc.pid).values())
        button(proc, "查看原文")
        self.assertIn("code=23", button(proc, "关闭", after_text="code=23"))
        self.assertEqual(proc.wait(7), 1)
        self.assertFalse(tag(self.dlls[1]).exists())

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_partial_inline_result_lists_only_remaining_target_and_resets_consent(self):
        checker = self.shared_checker()
        for file in self.dlls:
            tag(file).write_bytes(ZONE)
        with tag(self.dlls[1]).open("rb"):
            proc = self.open_executable(checker)
            button(proc, SOURCE)
            control(proc, FIX)
            button(proc, FIX)
            control(proc, "修复未全部完成", wait=23)
            self.assert_consent_is_clear(proc, FIX)
            fields = button(proc, "查看原文")
            self.assertIn("1 个受限组件", fields)
            detail = button(proc, "关闭", after_text="Core.dll · 未完成")
            self.assertIn("repairable=1", detail)
            self.assertEqual(proc.wait(5), 13)
        self.assertEqual([f for f in self.dlls if tag(f).exists()], [self.dlls[1]])
        self.assertFalse((self.root / portable.APP / "data").exists())

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_inline_cancel_while_waiting_never_accepts_or_retries_the_child(self):
        self.child_fixture(
            "import ctypes, os, pathlib, time\n"
            "with open('starts.txt', 'a') as f: f.write('1')\n"
            "k=ctypes.windll.kernel32\n"
            "name=os.environ['DS3_STARTUP_EVENT']\n"
            "event=k.OpenEventW(2,False,name)\n"
            "ack=k.OpenEventW(0x100000,False,name+'.accepted')\n"
            "time.sleep(6.5)\n"
            "if event: k.SetEvent(event)\n"
            "pathlib.Path('ended').write_text(str(bool(ack and k.WaitForSingleObject(ack,300)==0)))\n",
            include_checker=True)
        app = self.root / portable.APP
        tag(self.dlls[0]).write_bytes(ZONE)
        proc = self.open_executable(self.root / CHECKER)
        button(proc, SOURCE)
        control(proc, FIX)
        button(proc, FIX)
        button(proc, "取消启动", wait=19, after_text="5 秒")
        code = proc.wait(4)
        for _ in range(65):
            if (app / "ended").exists() and (app / "ended").stat().st_size:
                break
            time.sleep(.08)
        self.assertEqual(code, 12)
        self.assertEqual((app / "starts.txt").read_text(), "1")
        self.assertEqual((app / "ended").read_text(), "False")
        self.assertFalse(tag(self.dlls[0]).exists())

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_rechecking_resets_consent_and_keeps_same_report(self):
        checker = self.shared_checker()
        tag(self.dlls[0]).write_bytes(ZONE)
        proc = self.open_executable(checker)
        button(proc, SOURCE)
        control(proc, FIX)
        button(proc, "重新检查")
        self.assert_consent_is_clear(proc, FIX)
        self.assertIn("请先核对来源", button(proc, "关闭"))
        self.assertEqual(proc.wait(6), 1)
        self.assertEqual(tag(self.dlls[0]).read_bytes(), ZONE)

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_two_simultaneous_launches_show_a_single_repair(self):
        self.add_startup()
        tag(self.dlls[1]).write_bytes(ZONE)
        first = self.open_entry()
        control(first, SOURCE)
        duplicate = self.open_entry("--from-atlas")
        self.assertEqual(duplicate.wait(3), 14)
        # The checker and a second double-click should return to the open
        # confirmation, not pile up another dialog waiting for a response.
        for args in [("--review-repair",), ()]:
            duplicate = self.open_entry(*args)
            self.assertEqual(duplicate.wait(4), 14)
            self.assertIn(SOURCE, window_texts(first.pid).values())
        button(first, "取消")
        self.assertEqual(first.wait(5), 12)
        self.assertEqual(tag(self.dlls[1]).read_bytes(), ZONE)

    def test_the_parent_does_not_restart_a_deterministic_boot_failure(self):
        self.add_startup()
        # Omit a required Python module deliberately. No UI, devices or game are available.
        (self.program / "runtime/Lib/queue.py").unlink()
        proc = subprocess.run([self.entry, "--from-atlas"], timeout=18)
        self.assertNotEqual(proc.returncode, 0)
        log = (self.program / "apps/covenant/data/startup.log").read_text("utf8")
        self.assertNotIn("attempt=2", log)
        self.assertIn("ModuleNotFoundError", log)

    def test_successful_python_exit_without_a_ready_signal_is_not_a_ready_window(self):
        self.child_fixture("raise SystemExit(0)")
        result = subprocess.run([self.entry, "--from-atlas"], timeout=8)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("attempt=2", (self.program/"apps/covenant/data/startup.log").read_text("utf8"))

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_slow_failure_is_not_reported_as_success_at_ten_seconds(self):
        self.child_fixture("import time; time.sleep(11); raise SystemExit(23)")
        result = subprocess.run([self.entry, "--from-atlas"], timeout=20)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("code=23", (self.program/"apps/covenant/data/startup.log").read_text("utf8"))

    def test_portable_child_does_not_inherit_user_pythonnet_or_route_overrides(self):
        self.child_fixture(
            "import os, pathlib\n"
            "blocked = [k for k in os.environ if k.startswith(('PYTHONNET_', 'DS3_ROUTE_HOME'))]\n"
            "pathlib.Path('env-state.txt').write_text(','.join(blocked))\n"
            "raise SystemExit(12)\n")
        env = dict(os.environ, PYTHONNET_RUNTIME="invalid", PYTHONNET_NETFX_UNSUPPORTED_KEY="ignore",
                   DS3_ROUTE_HOME="wrong")
        subprocess.run([self.entry, "--from-atlas"], env=env, timeout=8)
        self.assertEqual((self.program / "apps/covenant/env-state.txt").read_text(), "")

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_cancel_while_waiting_for_first_page_cannot_trigger_a_retry(self):
        self.child_fixture(
            "import time, ctypes, os, pathlib\n"
            "f = pathlib.Path('attempts')\n"
            "with f.open('a') as a: a.write('1')\n"
            "k = ctypes.windll.kernel32\n"
            "for i in range(130):\n"
            "    h = k.OpenEventW(2, False, os.environ['DS3_STARTUP_EVENT'])\n"
            "    if not h: break\n"
            "    k.CloseHandle(h)\n"
            "    time.sleep(.08)\n"
            "pathlib.Path('done').touch()\n"
            "raise SystemExit(12)\n")
        proc = self.open_entry("--from-atlas")
        visible = button(proc, "取消启动", wait=8)
        self.assertIn("界面", visible)
        self.assertIn("继续等待", visible)
        self.assertIn("复制诊断", visible)
        self.assertIn("Python", visible)
        self.assertNotIn(str(self.root), visible)
        self.assertEqual(proc.wait(4), 12)
        app = self.program / "apps/covenant"
        for _ in range(30):
            if (app / "done").exists():
                break
            time.sleep(.1)
        self.assertTrue((app / "done").exists())
        self.assertEqual((app / "attempts").read_text(), "1")

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_diagnostic_log_never_writes_through_a_link_to_unrelated_data(self):
        data = self.program / "apps/covenant/data"
        data.mkdir(parents=True)
        private = self.root / "protected-data"
        private.write_bytes(b"prior progress")
        os.link(private, data / "startup.log")
        result = subprocess.run([self.entry, "--from-atlas"], timeout=9,
                                env=dict(os.environ, LOCALAPPDATA=str(self.root/"local")))
        self.assertEqual(result.returncode, 11)
        self.assertEqual(private.read_bytes(), b"prior progress")
        backup = self.root / "local/DS3_Covenant_Plan/logs/startup.log"
        self.assertTrue(backup.is_file())
        self.assertIn("stage=preflight", backup.read_text("utf-8"))
        self.assertNotIn(self.root.name, backup.read_text("utf-8"))

    def test_the_eight_marker_combinations_never_mutate_files_in_read_only_mode(self):
        self.add_startup()
        native = self.root / SITE / "webview/lib/runtimes/win-x64/native/WebView2Loader.dll"
        tag(self.entry).write_bytes(ZONE)
        tag(native).write_bytes(ZONE)
        for mask in range(8):
            with self.subTest(mask=mask):
                for i, dll in enumerate(self.dlls):
                    if mask & (1 << i):
                        tag(dll).write_bytes(ZONE)
                    else:
                        tag(dll).unlink(missing_ok=True)
                report = self.check_text()
                self.assertEqual(report.returncode, int(mask != 0), report.stdout)
                self.assertEqual(tag(self.entry).read_bytes(), ZONE)
                self.assertEqual(tag(native).read_bytes(), ZONE)
                if mask:
                    self.assertIn("repairable=" + str(mask.bit_count()), report.stdout)
                else:
                    self.assertNotIn("repairable=", report.stdout)
                for i, dll in enumerate(self.dlls):
                    if mask & (1 << i):
                        self.assertIn(dll.name+" zone=3 hr=0x80131515", report.stdout)
                        self.assertEqual(tag(dll).read_bytes(), ZONE)
                    else:
                        self.assertIn(dll.name+" zone=none OK", report.stdout)
                        self.assertFalse(tag(dll).exists())
                self.assertIn("path-max=", report.stdout)
                self.assertNotIn(str(self.root), report.stdout)
                self.assertFalse((self.program/"apps/covenant/data").exists())

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_changing_a_program_after_the_prompt_invalidates_the_whole_approval(self):
        self.add_startup()
        for dll in self.dlls:
            tag(dll).write_bytes(ZONE)
        proc = self.open_entry()
        title = control(proc, "检测到下载限制")
        button(proc, SOURCE)
        control(proc, FIX)
        (self.root / portable.APP / "launcher.py").write_bytes(b"changed during prompt")
        button(proc, FIX)
        stopped = control(proc, "文件已变化，未执行修复", wait=5)
        self.assertEqual(stopped.value, title.value)
        self.assertNotIn(FIX, window_texts(proc.pid).values())
        button(proc, "关闭")
        self.assertEqual(proc.wait(6), 13)
        self.assertEqual([tag(d).read_bytes() for d in self.dlls], [ZONE]*3)
        self.assertFalse((self.root / portable.APP / "data").exists())

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_the_same_late_start_can_continue_at_twelve_twenty_or_thirty_five_seconds(self):
        self.child_fixture(
            "import os, ctypes, mmap, pathlib, time\n"
            "name = os.environ['DS3_STARTUP_EVENT']\n"
            "with mmap.mmap(-1, 4, tagname=name+'.phase') as p: p[0] = 5\n"
            "time.sleep(int(pathlib.Path('delay.txt').read_text()))\n"
            "k = ctypes.windll.kernel32\n"
            "accept = k.OpenEventW(0x100000,False,name+'.accepted')\n"
            "event = k.OpenEventW(2,False,name)\n"
            "assert event and accept and k.SetEvent(event)\n"
            "assert k.WaitForSingleObject(accept,5000)==0\n"
            "pathlib.Path('ack.txt').write_text(name)\n")
        folder = self.program / "apps/covenant"
        ids = set()
        for delay in (12, 20, 35):
            with self.subTest(delay=delay):
                (folder / "delay.txt").write_text(str(delay))
                ack = folder / "ack.txt"
                ack.unlink(missing_ok=True)
                started = time.monotonic()
                proc = self.open_entry("--from-atlas")
                self.assertIn("首屏", button(proc, "继续等待", wait=10))
                self.assertIsNone(proc.poll())
                self.assertEqual(proc.wait(delay + 5), 0)
                self.assertGreaterEqual(time.monotonic() - started, delay)
                for _ in range(50):
                    if ack.is_file() and ack.stat().st_size:
                        break
                    time.sleep(.04)
                ids.add(ack.read_text())
        self.assertEqual(len(ids), 3)

    def test_unknown_zone_is_diagnostic_only_even_if_windows_rejects_the_load(self):
        self.add_startup()
        ambiguous = ZONE+b"ZoneId=2\r\n"
        tag(self.dlls[2]).write_bytes(ambiguous)
        result = self.check_text()
        self.assertIn("WinForms.dll zone=unknown", result.stdout)
        self.assertNotIn("repairable=", result.stdout)
        self.assertEqual(tag(self.dlls[2]).read_bytes(), ambiguous)
        self.assertIn("来源信息不明确", result.stdout)
        self.assertNotIn(str(self.root), result.stdout)

    def test_a_long_installation_gets_a_path_diagnosis_instead_of_an_unblock_offer(self):
        self.add_startup()
        # Keep the launcher itself short enough for CreateProcess. The nested CLR file exceeds 260.
        length = 266 - max(len(str(p)) for p in self.dlls) - 1
        self.assertGreater(length, 1)
        folder = self.root / ("长" * length)
        folder.mkdir()
        shutil.copyfile(self.entry, folder / EXE)
        shutil.copytree(self.program, folder / "程序文件")
        result = subprocess.run([folder/EXE, "--check", "--text"], cwd=folder,
                                capture_output=True, encoding="utf-8-sig", timeout=12)
        self.assertIn("path-max=", result.stdout)
        self.assertNotIn("repairable=", result.stdout)
        self.assertNotIn(str(folder), result.stdout)
        if result.returncode:
            self.assertIn("path-long", result.stdout)
            self.assertIn("较短", result.stdout)

    def test_optional_media_issues_are_distinct_from_failures_to_open_a_window(self):
        self.add_startup()
        (self.root / portable.APP / "raw_input.py").unlink()
        (self.root / SITE / "mss/__init__.py").unlink()
        result = self.check_text()
        self.assertEqual(result.returncode, 0)
        self.assertIn("可打开界面", result.stdout)
        for name in ["cv2.pyd", "_multiarray_umath", "mss/__init__.py", "raw_input.py"]:
            self.assertIn(name, result.stdout)
        self.assertNotIn("repairable=", result.stdout)
        self.assertFalse((self.root / portable.APP / "data").exists())

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_wrong_old_version_is_not_offered_a_repair(self):
        root = self.old_tree()
        (root / EXE).write_bytes(b"not from 1.0.0")
        files = [root / SITE / name for name in MANAGED]
        for dll in files:
            tag(dll).write_bytes(ZONE)
        before = sorted(root.rglob("*"))
        proc = self.open_entry("--repair-existing", root)
        visible = button(proc, "关闭")
        self.assertNotIn("确认来源并修复", visible)
        self.assertIn("hash-mismatch", visible)
        self.assertEqual(proc.wait(8), 11)
        self.assertEqual(before, sorted(root.rglob("*")))
        self.assertEqual([tag(dll).read_bytes() for dll in files], [ZONE]*3)

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_a_locked_zone_reports_partial_results_and_requires_a_new_approval(self):
        old = self.old_tree()
        files = [old / SITE / name for name in MANAGED]
        for file in files:
            tag(file).write_bytes(ZONE)
        before = [file.read_bytes() for file in files]
        with tag(files[1]).open("rb"):
            proc = self.open_entry("--repair-existing", old)
            self.assertIn("3 个", button(proc, "确认来源并修复"))
            detail = button(proc, "关闭", wait=25)
            self.assertIn("未能完成复查", detail)
            self.assertIn("Core.dll · 未完成", detail)
            self.assertEqual(proc.wait(8), 13)
        self.assertEqual([f.name for f in files if tag(f).exists()], [files[1].name])
        follow = self.open_entry("--repair-existing", old)
        self.assertIn("1 个", button(follow, "取消"))
        self.assertEqual(follow.wait(8), 12)
        self.assertEqual(tag(files[1]).read_bytes(), ZONE)
        self.assertEqual([file.read_bytes() for file in files], before)

    def test_check_identifies_other_missing_local_modules_without_starting_python(self):
        self.add_startup()
        for key in (portable.APP + "hotkeys.py", portable.APP + "farm_progress.py",
                    portable.RUNTIME + "Lib/encodings/__init__.py"):
            (self.root / key).unlink()
        tag(self.dlls[0]).write_bytes(ZONE)
        report = self.check_text()
        self.assertNotIn("repairable=", report.stdout)
        self.assertIn("hotkeys.py missing", report.stdout)
        self.assertIn("farm_progress.py missing", report.stdout)
        self.assertIn("encodings/__init__.py missing", report.stdout)
        self.assertEqual(tag(self.dlls[0]).read_bytes(), ZONE)
        self.assertFalse((self.program / "apps/covenant/data").exists())

    @unittest.skipUnless(WINDOWS, "Explicit Windows desktop test")
    def test_when_both_log_locations_fail_a_copyable_diagnosis_still_appears(self):
        data = self.program / "apps/covenant/data"
        data.parent.mkdir(parents=True)
        data.write_bytes(b"not a log folder")
        fallback = self.root / "other"
        fallback.write_bytes(b"not a log folder")
        from unittest.mock import patch
        with patch.dict(os.environ, LOCALAPPDATA=str(fallback)):
            proc = self.open_entry()
            page = button(proc, "查看原文", wait=4)
            self.assertIn("启动检查未通过", page)
            self.assertIn("检查明细", page)
            self.assertIn("无法保存日志", page)
            self.assertNotIn("确认来源并修复", page)
            self.assertNotIn(FIX, page)
            self.assertNotIn(SOURCE, page)
            detail = button(proc, "关闭", after_text="launcher.py missing")
        self.assertIn("无法保存日志", detail)
        self.assertIn("复制诊断", detail)
        self.assertIn("launcher.py missing", detail)
        self.assertNotIn(str(self.root), detail)
        self.assertNotIn("记录在", detail)
        self.assertEqual(proc.wait(8), 11)
        self.assertEqual(data.read_bytes(), b"not a log folder")
        self.assertEqual(fallback.read_bytes(), b"not a log folder")

    def test_a_child_that_exits_immediately_after_its_signal_is_not_ready(self):
        self.child_fixture(
            "import ctypes, os\n"
            "k = ctypes.windll.kernel32\n"
            "event = k.OpenEventW(2, False, os.environ['DS3_STARTUP_EVENT'])\n"
            "assert event and k.SetEvent(event)\n"
            "os._exit(23)\n")
        proc = subprocess.run([self.entry, "--from-atlas"], timeout=9)
        self.assertNotEqual(proc.returncode, 0)
        log = (self.program / "apps/covenant/data/startup.log").read_text("utf8")
        self.assertIn("code=23", log)
        self.assertNotIn("attempt=2", log)


if __name__ == "__main__":
    at = sys.argv.index("--inputs")
    inputs = Path(sys.argv[at + 1]).resolve()
    del sys.argv[at:at + 2]
    unittest.main(verbosity=2)
