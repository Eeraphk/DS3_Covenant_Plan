"""Public desktop behavior in an isolated user folder. Never arm real physical devices."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from textwrap import dedent
import unittest


DESKTOP = """
import threading, types, time
from web_launcher import launch_web
class Hook(list):
    def __iadd__(self, handler):
        self.append(handler)
        return self
    def fire(self, *args):
        for handler in self:
            handler(*args)
ev = types.SimpleNamespace(closing=Hook(), shown=Hook(), before_show=Hook(), initialized=Hook(),
                           minimized=Hook(), restored=Hook(), maximized=Hook())
core = types.SimpleNamespace(ProcessFailed=Hook())
view = types.SimpleNamespace(CoreWebView2InitializationCompleted=Hook(), CoreWebView2=core)
closed, seen = threading.Event(), threading.Event()
window = types.SimpleNamespace(events=ev, native=types.SimpleNamespace(webview=view), destroy=closed.set)
def create(*args, **kwargs):
    window.api = kwargs["js_api"]
    return window
def start(run, **kwargs):
    ev.initialized.fire("edgechromium")
    ev.before_show.fire(window)
    ev.shown.fire()
    th = threading.Thread(target=run, daemon=True)
    th.start()
    try:
        scenario(window.api)
    finally:
        ev.closing.fire()
        th.join(4)
    assert not th.is_alive()
def connect(api):
    token = api.options()["startupId"]
    first = api.poll_state(-1)
    assert api.ready(token, first["revision"])
    assert seen.wait(4)
sys.modules["webview"] = types.SimpleNamespace(create_window=create, start=start,
                                               FileDialog=types.SimpleNamespace(FOLDER=0))
"""


class StartupSafety(unittest.TestCase):
    def exercise(self, program):
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "data").mkdir()
            result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c",
                                     "import sys, os\nfrom pathlib import Path\n"
                                     "home = Path(os.environ['DS3_ROUTE_HOME'])\n"
                                     "sys.modules['raw_input'] = None\n" + dedent(program)],
                                    cwd=Path(__file__).resolve().parents[1],
                                    env=dict(os.environ, DS3_ROUTE_HOME=tmp),
                                    capture_output=True, timeout=18, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_first_page_can_display_stock_before_loading_capture_devices(self):
        self.exercise("""
            sys.modules['cv2'] = sys.modules['numpy'] = None
            from launch_controller import LaunchController
            c = LaunchController("test", defer_devices=True)
            assert len(c.snapshot()["farmCounts"]) == 6
            assert c.snapshot()["canStop"] is False
            c.close()
            assert not c.tick()
        """)

    def test_only_a_rendered_snapshot_from_the_current_session_can_be_acknowledged(self):
        self.exercise("""
            from web_launcher import WebBridge
            from launch_controller import LaunchController
            c = LaunchController("test", defer_devices=True)
            one = WebBridge(c, None)
            two = WebBridge(c, None)
            token = one.options()["startupId"]
            assert not one.ready(token, 0)
            first = one.poll_state(-1)
            assert first["state"]["farmCounts"]
            assert not one.ready(two.options()["startupId"], first["revision"])
            assert not one.ready(token, first["revision"] + 1)
            assert one.ready(token, first["revision"])
        """)

    def test_unavailable_atlas_link_does_not_close_an_independent_window(self):
        self.exercise(DESKTOP + dedent("""
            sys.modules["atlas_inbox"] = None
            def scenario(api):
                connect(api)
                api.command("counts_open")
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline and not closed.wait(.05):
                    state = api.poll_state(-1)["state"]
                    if state["task"] == "counts":
                        assert len(state["farmCounts"]) == 6
                        api.command("counts_cancel")
                        return
                raise AssertionError("local quantities unavailable without atlas")
            launch_web("test", False, on_shown=seen.set)
        """))

    def test_first_visible_frame_is_not_ready_until_the_page_acknowledges(self):
        self.exercise("""
            import threading, types
            from web_launcher import launch_web
            class Hook(list):
                def __iadd__(self, handler):
                    self.append(handler)
                    return self
                def fire(self, *args):
                    for handler in self:
                        handler(*args)
            class Window:
                events = types.SimpleNamespace(closing=Hook(), shown=Hook(), before_show=Hook(), initialized=Hook())
                def destroy(self):
                    pass
            window = Window()
            def create(*args, **kwargs):
                window.api = kwargs["js_api"]
                return window
            seen = threading.Event()
            def start(run, **kwargs):
                window.events.initialized.fire("edgechromium")
                window.events.shown.fire()
                assert not seen.is_set(), "shown was treated as interactive"
                th = threading.Thread(target=run, daemon=True)
                th.start()
                try:
                    api = window.api
                    ticket = api.options()["startupId"]
                    first = api.poll_state(-1)
                    assert not seen.is_set()
                    assert api.ready(ticket, first["revision"])
                    assert seen.wait(4)
                    assert not api.ready("outdated",first["revision"])
                finally:
                    window.events.closing.fire()
                    th.join(4)
                assert not th.is_alive()
            sys.modules["webview"] = types.SimpleNamespace(create_window=create, start=start,
                                                           FileDialog=types.SimpleNamespace(FOLDER=0))
            launch_web("test", False, on_shown=seen.set)
        """)

    def test_unreadable_settings_are_preserved_and_writes_are_disabled(self):
        self.exercise("""
            from launch_controller import LaunchController
            path = home / "settings.json"
            path.write_bytes(b'{"invalid":')
            c = LaunchController("test", defer_devices=True)
            try:
                c.set_window_on_top(True)
            except (OSError, ValueError):
                pass
            assert path.read_bytes() == b'{"invalid":', "invalid settings were overwritten"
            assert "settings.json" in c.snapshot()["deviceIssue"]
            assert not c.snapshot()["idle"]
        """)

    def test_damaged_ledger_is_never_overwritten_or_used_to_start(self):
        self.exercise("""
            from launch_controller import LaunchController
            ledger = home / "data/farm_progress.json"
            ledger.write_bytes(b'not a valid ledger')
            c = LaunchController("test", defer_devices=True)
            c.activate_devices()
            assert c.snapshot()["readOnly"]
            assert "farm_progress.json" in c.snapshot()["deviceIssue"]
            c.arm_campaign()
            assert not c.snapshot()["task"]
            assert ledger.read_bytes() == b'not a valid ledger'
        """)

    def test_a_cancelled_portable_start_cannot_fall_back_to_a_new_unsupervised_launch(self):
        self.exercise("""
            import launcher
            from unittest.mock import patch
            os.environ["DS3_STARTUP_EVENT"] = r"Local\\DS3Covenant.Start.00000000000000000000000000000000"
            with patch.object(launcher, "open_window", side_effect=AssertionError("launched after cancel")), \
                 patch.object(launcher, "notify", side_effect=AssertionError("duplicate dialog")), \
                 patch.object(launcher, "restart_source", side_effect=AssertionError("relaunched")):
                assert launcher.main(False, []) == 12
        """)

    def test_a_silent_input_thread_exit_cancels_shutdown_and_blocks_later_input(self):
        self.exercise("""
            import types, threading
            class Device:
                def __init__(self, send, error):
                    self.ready = threading.Event()
                    self.error = None
                    self.send, self.fail = send, error
                    self.alive = False
                def start(self):
                    self.alive = True
                    self.ready.set()
                def close(self):
                    self.alive = False
                def is_alive(self):
                    return self.alive
            sys.modules['raw_input'] = types.SimpleNamespace(RawInput=Device)
            from launch_controller import LaunchController
            c = LaunchController("test", defer_devices=True)
            c.activate_devices()
            assert not c.snapshot()["deviceIssue"], c.snapshot()["deviceIssue"]
            from unittest.mock import patch
            c.set_auto_shutdown(True)
            c.schedule_shutdown("auto_shutdown")
            assert c.snapshot()["shutdownSeconds"] is not None
            c.recorder.input_listener.close()
            with patch("subprocess.run", side_effect=AssertionError("shutdown")):
                c.tick()
                result = c.snapshot()
                assert result["shutdownSeconds"] is None, "shutdown remained armed"
                assert "监听" in result["deviceIssue"]
                c.start_environment_check()
                assert not c.snapshot()["task"]
                c.close()
                assert not c.tick()
        """)

    def test_a_listener_timeout_cannot_arm_a_task_even_via_a_queued_hotkey(self):
        self.exercise("""
            from unittest.mock import Mock
            from types import SimpleNamespace
            listener = Mock(error=None)
            listener.ready.wait.return_value = False
            sys.modules["raw_input"] = SimpleNamespace(RawInput=lambda send, fail: listener)
            from launch_controller import LaunchController
            c = LaunchController("test", defer_devices=True)
            c.activate_devices()
            listener.close.assert_called()
            assert "键鼠监听" in c.snapshot()["deviceIssue"]
            c.recorder.control_queue.put("all")
            c.tick()
            c.start_environment_check()
            assert not c.snapshot()["task"]
            assert not c.snapshot()["armedKey"]
            c.open_counts()
            assert c.snapshot()["task"] == "counts"
            c.cancel_counts()
            c.close()
            assert not c.tick()
        """)

    def test_unreadable_history_directory_still_opens_a_read_only_dashboard(self):
        self.exercise("""
            from unittest.mock import patch
            from launch_controller import LaunchController
            from pathlib import Path
            read = Path.iterdir
            def guarded(folder):
                if folder == home / "data":
                    raise PermissionError("denied")
                return read(folder)
            with patch.object(Path, "iterdir", guarded):
                c = LaunchController("test", defer_devices=True)
                state = c.snapshot()
                assert state["readOnly"]
                assert "data" in state["deviceIssue"]
                assert len(state["farmCounts"]) == 6
                c.close()
                assert not c.tick()
        """)

    def test_a_failed_atomic_save_never_overwrites_an_existing_temporary_file(self):
        self.exercise("""
            from unittest.mock import patch
            from capture import atomic_json
            target = home / "settings.json"
            prior = home / "settings.json.tmp"
            target.write_bytes(b'{"valid":1}')
            prior.write_bytes(b'prior recovery copy')
            before = set(home.iterdir())
            with patch("os.replace", side_effect=PermissionError("busy")):
                try:
                    atomic_json(target, {"valid": 2})
                except PermissionError:
                    pass
                else:
                    raise AssertionError("replacement unexpectedly reported success")
            assert target.read_bytes() == b'{"valid":1}'
            assert prior.read_bytes() == b'prior recovery copy'
            assert set(home.iterdir()) == before
            atomic_json(target, {"valid": 2})
            assert prior.read_bytes() == b'prior recovery copy'
            assert set(home.iterdir()) == before
            import json
            assert json.loads(target.read_bytes()) == {"valid": 2}
        """)

    def test_out_of_range_settings_cannot_block_opening_or_be_resaved_silently(self):
        self.exercise("""
            from launch_controller import LaunchController
            settings = home / "settings.json"
            for raw in (b'{"concord_remaining":1e999}', b'{"ignored":NaN}'):
                settings.write_bytes(raw)
                c = LaunchController("test", defer_devices=True)
                assert c.snapshot()["readOnly"]
                assert "settings.json" in c.snapshot()["deviceIssue"]
                assert settings.read_bytes() == raw
                c.close()
                assert not c.tick()
        """)

    def test_a_stop_request_reaches_the_worker_even_when_the_interface_queue_is_busy(self):
        self.exercise("""
            import threading
            from web_launcher import WebBridge
            from launch_controller import LaunchController
            c = LaunchController("test", defer_devices=True)
            bridge = WebBridge(c, None)
            stopped = c.recorder.route_stop = threading.Event()
            bridge.command("window_on_top", True)
            bridge.command("stop")
            assert stopped.is_set(), "worker still running behind the normal command queue"
            assert not (home / 'settings.json').exists()
        """)

    def test_webview_renderer_exit_closes_the_session_without_automatic_restart(self):
        self.exercise(DESKTOP + dedent("""
            def scenario(api):
                connect(api)
                core.ProcessFailed.fire(None, types.SimpleNamespace(ProcessFailedKind="GpuProcessExited"))
                assert not closed.wait(.18)
                core.ProcessFailed.fire(None, types.SimpleNamespace(ProcessFailedKind="RenderProcessExited"))
                assert closed.wait(2), "page process exit not handled"
                assert not api.ready(api.options()["startupId"],0)
            try:
                launch_web("test", False, on_shown=seen.set)
            except RuntimeError as exc:
                assert "WebView2" in str(exc), str(exc)
            else:
                raise AssertionError("failure was not reported")
        """))

    def test_stalled_page_closes_without_mistaking_a_minimized_window_for_a_crash(self):
        self.exercise(DESKTOP + dedent("""
            from unittest.mock import patch
            clock = types.SimpleNamespace(monotonic=lambda: current, sleep=time.sleep)
            current = 1.
            def scenario(api):
                global current
                connect(api)
                ev.minimized.fire()
                current += 70.
                assert not closed.wait(.65), "minimized window was mistaken for a crash"
                api.poll_state(0)
                ev.restored.fire()
                current += 2.
                assert not closed.wait(.5), "brief delay was mistaken for a crash"
                current += 140.
                assert closed.wait(2), "stuck renderer was not stopped"
            with patch("web_launcher.time", clock):
                try:
                    launch_web("test", False, on_shown=seen.set)
                except RuntimeError as exc:
                    assert "WebView2" in str(exc), str(exc)
                else:
                    raise AssertionError("failure was not reported")
        """))

    def test_read_only_existing_settings_cannot_arm_tasks_or_reset_progress(self):
        self.exercise("""
            import stat
            from launch_controller import LaunchController
            settings = home / "settings.json"
            raw = b'{"window_on_top": true, "auto_shutdown":true}'
            settings.write_bytes(raw)
            settings.chmod(stat.S_IREAD)
            try:
                c = LaunchController("test", defer_devices=True)
                assert c.snapshot()["windowOnTop"] is True
                c.activate_devices()
                assert c.snapshot()["readOnly"], "read-only file was treated as writable"
                assert "settings.json" in c.snapshot()["deviceIssue"]
                assert len(c.snapshot()["farmCounts"]) == 6
                c.schedule_shutdown("auto_shutdown")
                assert c.snapshot()["shutdownSeconds"] is None
                assert settings.read_bytes() == raw
            finally:
                settings.chmod(stat.S_IWRITE)
        """)

    def test_a_failed_directory_write_test_preserves_existing_ledger_and_never_registers_devices(self):
        self.exercise("""
            from launch_controller import LaunchController
            from unittest.mock import patch
            settings = home / 'settings.json'
            settings.write_bytes(b'{"window_on_top":false}')
            before = set(home.rglob("*"))
            c = LaunchController("test", defer_devices=True)
            with patch('os.replace', side_effect=PermissionError(13, "private path cannot replace")):
                c.activate_devices()
            assert c.snapshot()["readOnly"], "write check was skipped"
            assert not c.snapshot()["idle"]
            assert c.recorder.input_listener is None
            assert "private path" not in c.snapshot()["deviceIssue"]
            assert set(home.rglob("*")) == before
            assert settings.read_bytes() == b'{"window_on_top":false}'
        """)

    def test_higher_or_unknown_game_integrity_never_sends_a_new_action(self):
        self.exercise("""
            from concord_route import Game, RouteStop
            from capture import WindowInfo
            from threading import Event
            from unittest.mock import Mock
            import numpy as np
            for allowed in (False, None, True):
                info = WindowInfo(1, 987, 0, 0, 1920, 1080, 96)
                windows = Mock()
                windows.current.return_value = info
                windows.can_send_to.return_value = allowed
                windows.u.SendInput.return_value = 1
                listener = Mock()
                listener.is_alive.return_value = True
                game = Game(None, windows, info, np, Event(), listener)
                try:
                    game.key("w", True)
                except RouteStop as exc:
                    assert "权限" in str(exc)
                    assert allowed is not True
                if allowed:
                    assert windows.u.SendInput.call_count == 1
                    game.stopped.set()
                    game.release()
                    assert windows.u.SendInput.call_count == 2 and not game.held
                else:
                    assert not windows.u.SendInput.called, "input sent to higher or unknown integrity level"
        """)

    def test_stale_game_frames_prevent_actions_and_still_allow_cleanup(self):
        self.exercise("""
            import numpy as np
            from unittest.mock import Mock, patch
            from threading import Event
            from capture import WindowInfo
            from concord_route import Game, RouteStop
            from game_frames import WindowFrameSource
            info = WindowInfo(1, 987, 0, 0, 16, 8, 96)
            windows = Mock()
            windows.current.return_value = info
            windows.u.SendInput.return_value = 1
            listener = Mock()
            listener.is_alive.return_value = True
            with patch('game_frames.window_capture_bounds',return_value=[]):
                screen = WindowFrameSource(info)
            game = Game(screen, windows, info, np, Event(), listener)
            frame = Mock(width=16,height=8,frame_buffer=np.full((8,16,4),64,dtype=np.uint8))
            frame.timespan = 1
            with patch("time.perf_counter_ns", return_value=100):
                screen.on_frame_arrived(frame, None)
                game.key("w",True)
                assert windows.u.SendInput.call_count == 1
            with patch("time.perf_counter_ns",return_value=2_000_000_000):
                try:
                    game.move_camera(2)
                except RouteStop:
                    pass
                assert windows.u.SendInput.call_count == 1, "moved after the capture stalled"
                game.release()
                assert windows.u.SendInput.call_count == 2 and not game.held
        """)

    def test_a_fresh_black_frame_cannot_be_used_for_a_new_game_action(self):
        self.exercise("""
            import numpy as np
            from unittest.mock import Mock, patch
            from threading import Event
            from capture import WindowInfo
            from concord_route import Game, RouteStop
            from game_frames import WindowFrameSource
            info = WindowInfo(1, 987, 0, 0, 64, 48, 96)
            windows = Mock()
            windows.current.return_value = info
            windows.u.SendInput.return_value = 1
            with patch('game_frames.window_capture_bounds',return_value=[]):
                screen = WindowFrameSource(info)
            pixels = np.zeros((48,64,4),dtype=np.uint8)
            pixels[:,:,3] = 255
            screen.on_frame_arrived(Mock(width=64,height=48,frame_buffer=pixels), None)
            game = Game(screen, windows, info, np, Event(), Mock())
            assert game.frame().shape == (48,64,3)
            try:
                game.key("w",True)
            except RouteStop:
                pass
            assert not windows.u.SendInput.called, "input while loading or black"
        """)

    def test_missing_image_library_blocks_sample_edits_but_keeps_counts_available(self):
        self.exercise("""
            sys.modules["cv2"] = None
            from launch_controller import LaunchController
            c = LaunchController("test", defer_devices=True)
            c.activate_devices()
            assert "OpenCV" in c.snapshot()["deviceIssue"]
            c.open_counts()
            assert c.snapshot()["task"]=="counts"
            c.cancel_counts()
            c.select_page("materials")
            c.save_farm_sample("pickup",home / "missing.png")
            c.select_material_reference(str(home / "unused"))
            assert c.snapshot()["imagesAvailable"] is False
            assert not (home/"settings.json").exists()
            assert not c.snapshot()["task"]
        """)

    def test_damaged_receipts_and_deeply_nested_ledgers_open_without_writing(self):
        self.exercise("""
            import json
            from launch_controller import LaunchController
            ledger = home / "data/farm_progress.json"
            row = {"bag": 1, "offered": 2, "kills": 3, "drops": 1}
            bad = {"version": 1, "materials": {"concord": row}, "pending": None,
                   "receipts": {"already": {"material": "concord", "units": "unknown"}}}
            for content in [json.dumps(bad), "[" * 2048 + "]" * 2048]:
                ledger.write_text(content, encoding="utf-8")
                c = LaunchController("test", defer_devices=True)
                state = c.snapshot()
                assert "farm_progress.json" in state["deviceIssue"]
                assert not state["idle"]
                assert ledger.read_text("utf8") == content
                c.close()
                assert not c.tick()
        """)

    def test_missing_optional_capture_library_keeps_progress_but_blocks_all_starts(self):
        self.exercise("""
            sys.modules['mss'] = sys.modules['mss.exception'] = None
            from launch_controller import LaunchController
            c = LaunchController("test", defer_devices=True)
            c.activate_devices()
            assert "mss" in c.snapshot()["deviceIssue"]
            assert len(c.snapshot()["farmCounts"]) == 6
            c.start_environment_check()
            c.arm_campaign()
            c.start_campaign()
            c.select_page("materials")
            c.start_capture()
            c.arm_material_trial()
            c.start_material_trial()
            assert c.snapshot()["task"] is None
            assert not c.snapshot()["canStop"]
            assert not c.snapshot()["armedKey"]
            assert not c.snapshot()["materialArmed"]
            c.close()
            assert not c.tick()
        """)
