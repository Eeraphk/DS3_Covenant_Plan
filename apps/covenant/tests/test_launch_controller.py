"""Launcher lifecycle tests without a game window or real input hooks."""

import json
import queue
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from battle_recording import BATTLE_FRAMES
from capture import Recorder
from concord_route import RouteRepairError, RouteStop
from farm_campaign import FarmJob, FarmRoute, FarmStalled, IncompleteCampaign
from farm_progress import ACHIEVEMENT_GOALS
from launch_controller import CONCORD_MATERIAL, LaunchController
from material_routes import ROUTE_MATERIALS
from raw_input import FARM_ALL_EVENT, Packet, SNAPSHOT_EVENT, START_EVENT, decode
from travel_route import fixed_routes
from web_launcher import WebBridge


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.root = TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.path = Path(self.root.name)
        self.listener = SimpleNamespace(is_alive=lambda: True)
        self.recorder = Mock(busy=False, input_listener=self.listener, control_queue=queue.Queue())
        self.controller = self.make_controller()

    def make_controller(self, recording_tab=False):
        with patch("launch_controller.Recorder", return_value=self.recorder), \
             patch("launch_controller.BASE", self.path), patch("launch_controller.DATA", self.path), \
             patch("launch_controller.latest_replay", return_value=None):
            return LaunchController("test", recording_tab)

    def material_recording(self, name):
        folder = self.path / name
        folder.mkdir()
        for item in ("meta.json", "route.avi", "frames.jsonl", "inputs.jsonl"):
            (folder / item).touch()
        return folder

    def test_window_on_top_updates_window_and_persists_only_successful_changes(self):
        controller = self.controller
        bridge = WebBridge(controller, None)
        self.assertFalse(controller.snapshot()["windowOnTop"])
        with patch.object(bridge, "_apply_window_on_top") as apply:
            bridge._dispatch("window_on_top", "true")
            apply.assert_not_called()
            bridge._dispatch("window_on_top", True)
            apply.assert_called_once_with(True)
            self.assertTrue(self.make_controller().snapshot()["windowOnTop"])

            with patch("launch_controller.atomic_json", side_effect=OSError("写入失败")):
                with self.assertRaises(OSError):
                    bridge._dispatch("window_on_top", False)
            self.assertEqual([call.args[0] for call in apply.call_args_list], [True, False, True])
            self.assertTrue(controller.snapshot()["windowOnTop"])

            bridge._dispatch("window_on_top", False)
            self.assertFalse(self.make_controller().snapshot()["windowOnTop"])

    def test_environment_check_excludes_other_input_tasks_until_cleanup_and_never_gates_later_start(self):
        controller = self.controller
        warning = {"name": "游戏窗口", "tone": "warning", "detail": "未在前台"}
        with patch("launch_controller.threading.Thread") as thread:
            controller.start_environment_check()
            first = controller.environment_stop
            self.assertTrue(controller.snapshot()["environmentCheck"]["running"])
            self.assertFalse(controller.idle)
            self.assertIs(first, self.recorder.route_stop)
            self.assertEqual(tuple(thread.call_args.kwargs["args"][0]), tuple(ROUTE_MATERIALS))
            thread.return_value.start.assert_called_once()
            controller.stop()
            self.assertTrue(first.is_set())
            self.assertFalse(controller.idle)
            controller.notify("environment_done", (first, [warning]))
            controller.tick()
            self.assertEqual(controller.snapshot()["environmentCheck"]["rows"], [warning])
            self.assertTrue(controller.idle)
            self.assertIsNone(self.recorder.route_stop)

            controller.start_environment_check()
            second = controller.environment_stop
            controller.notify("environment_done", (first, [warning]))
            controller.tick()
            self.assertIs(controller.environment_stop, second)
            self.assertEqual(controller.task, "environment")

    def test_farm_deadline_starts_with_job_and_stops_both_farm_modes_without_shutdown(self):
        controller = self.controller
        self.assertEqual(controller.snapshot()["farmStopMinutes"], 0)
        controller.set_farm_stop_minutes(2)
        controller.set_farm_stop_minutes(True)
        controller.set_farm_stop_minutes(-1)
        self.assertEqual(self.make_controller().snapshot()["farmStopMinutes"], 2)
        controller.set_auto_shutdown(True)
        controller.save_farm_counts({"rows": {
            key: {"bag": goal, "offered": 0} for key, goal in ACHIEVEMENT_GOALS.items()
        }})

        for selected in (None, "sunlight"):
            with self.subTest(selected=selected):
                job = SimpleNamespace(demo=False, verify_only=False, rotate_on_drop=selected is None,
                                      routes=[SimpleNamespace(key="sunlight")])
                with (
                    patch.object(controller, "_prepare_campaign", return_value=job),
                    patch("launch_controller.RouteWindows"),
                    patch.object(controller, "start_route_worker"),
                    patch("launch_controller.time.monotonic", return_value=100) as clock,
                ):
                    controller.arm_campaign(selected)
                    self.assertIsNone(controller.snapshot()["farmStopSeconds"])
                    clock.return_value = 105
                    controller.start_campaign(selected=selected)
                    stop_event = self.recorder.route_stop
                    self.assertEqual(controller.snapshot()["farmStopSeconds"], 120)
                    controller.set_farm_stop_minutes(1)
                    clock.return_value = 224.2
                    controller.tick()
                    self.assertEqual(controller.snapshot()["farmStopSeconds"], 1)
                    self.assertFalse(stop_event.is_set())
                    clock.return_value = 225
                    controller.tick()
                    self.assertTrue(stop_event.is_set())
                    self.assertEqual(controller.snapshot()["state"], "定时停止中")

                    # The worker can report completion if it finished as the deadline fired.
                    controller.notify("route_cancelled" if selected is None else "route_done", None)
                    controller.tick()
                    state = controller.snapshot()
                    self.assertTrue(state["idle"])
                    self.assertIsNone(state["farmStopSeconds"])
                    self.assertIsNone(state["shutdownSeconds"])
                    self.assertEqual(state["state"], "刷取已定时停止")
        self.assertEqual(controller.snapshot()["farmStopMinutes"], 2)

    def test_farm_deadline_clears_after_stop_or_early_completion_and_zero_is_unlimited(self):
        controller = self.controller
        controller.set_farm_stop_minutes(1)
        with patch("launch_controller.time.monotonic", return_value=100) as clock:
            for event in ("route_cancelled", "route_done"):
                controller.route_mode = "campaign"
                self.recorder.route_stop = Event()
                controller.begin("route", "核对起点")
                self.assertEqual(controller.snapshot()["farmStopSeconds"], 60)
                if event == "route_cancelled":
                    self.recorder.control_queue.put("Key.f10")
                    controller.tick()
                    self.assertTrue(self.recorder.route_stop.is_set())
                    self.assertIsNone(controller.snapshot()["farmStopSeconds"])
                controller.notify(event, None)
                controller.tick()
                self.assertIsNone(controller.snapshot()["farmStopSeconds"])
                self.assertNotEqual(controller.snapshot()["state"], "刷取已定时停止")

            controller.set_farm_stop_minutes(0)
            controller.route_mode = "campaign"
            self.recorder.route_stop = Event()
            controller.begin("route", "核对起点")
            clock.return_value = 10_000
            controller.tick()
            self.assertIsNone(controller.snapshot()["farmStopSeconds"])
            self.assertFalse(self.recorder.route_stop.is_set())

    def start_mock_farm(self, controller, *, single=False):
        job = FarmJob((FarmRoute("shackle", None, {}, None),), None, Mock(), rotate_on_drop=not single)
        with patch.object(controller, "_prepare_campaign", return_value=job), \
             patch("launch_controller.RouteWindows"), patch.object(controller, "start_route_worker") as start:
            controller.start_campaign(selected="shackle" if single else None)
            start.assert_called_once()
        self.assertIs(controller.farm_watch, job.watch)
        self.assertIsNone(controller.snapshot()["farmNoKillSeconds"])
        job.watch.reset()
        return job.watch

    def test_stall_minutes_default_and_changed_deadlines_for_both_farm_modes(self):
        with patch("launch_controller.subprocess.run") as shutdown, \
             patch("launch_controller.time.monotonic", return_value=100) as clock:
            for minutes, single in ((5, False), (1, True), (17, False)):
                with self.subTest(minutes=minutes):
                    c = self.make_controller()
                    if minutes == 5:
                        self.assertFalse(c.snapshot()["autoShutdownOnStall"])
                    else:
                        WebBridge(c, None)._dispatch("farm_stall_minutes", minutes)
                        c = self.make_controller()
                    self.assertEqual(c.snapshot()["farmStallMinutes"], minutes)
                    c.set_auto_shutdown(True, on_stall=True)
                    clock.return_value = 100
                    watch = self.start_mock_farm(c, single=single)
                    c.set_farm_stall_minutes(9)
                    self.assertEqual(c.snapshot()["farmStallMinutes"], minutes)
                    clock.return_value += minutes * 60 - 1
                    watch.check_stall()
                    watch.reset()
                    clock.return_value += minutes * 60 - 1
                    watch.check_stall()
                    clock.return_value += 1
                    with self.assertRaisesRegex(FarmStalled, f"连续 {minutes} 分钟") as caught:
                        watch.check_stall()
                    c.finish_route(caught.exception)
                    self.assertEqual(c.snapshot()["shutdownSeconds"], 60)
                    c.set_farm_stall_minutes(11)
                    self.assertEqual(c.snapshot()["farmStallMinutes"], minutes)
                    c.stop()
                    self.assertIn(f"连续 {minutes} 分钟", c.step)
                    self.assertIsNone(c.shutdown_at)
                    shutdown.assert_not_called()

    def test_stall_minutes_reject_invalid_updates_and_keep_previous_on_failed_save(self):
        c = self.controller
        bridge = WebBridge(c, None)
        c.set_farm_stop_minutes(21)
        bridge._dispatch("farm_stall_minutes", 12)
        for invalid in (True, False, 0, -1, 1.4, "5", None, 100000):
            with self.subTest(value=invalid):
                bridge._dispatch("farm_stall_minutes", invalid)
                self.assertEqual(c.snapshot()["farmStallMinutes"], 12)
                with patch.dict(c.settings, farm_stall_minutes=invalid):
                    self.assertEqual(c.snapshot()["farmStallMinutes"], 5)
        with patch("launch_controller.atomic_json", side_effect=OSError("只读")):
            bridge._dispatch("farm_stall_minutes", 8)
        for current in (c, self.make_controller()):
            self.assertEqual(current.snapshot()["farmStallMinutes"], 12)
            self.assertEqual(current.snapshot()["farmStopMinutes"], 21)
            self.assertFalse(current.snapshot()["autoShutdownOnStall"])

    def test_stall_shutdown_requires_separate_opt_in_and_only_its_own_checkbox_cancels(self):
        controller = self.controller
        bridge = WebBridge(controller, None)
        bridge._dispatch("farm_stall_minutes", 30)
        with patch("launch_controller.subprocess.run") as shutdown, \
             patch("launch_controller.time.monotonic", return_value=100) as clock:
            controller.set_auto_shutdown(True)
            self.assertFalse(self.make_controller().snapshot()["autoShutdownOnStall"])
            watch = self.start_mock_farm(controller, single=True)
            clock.return_value = 1900
            watch.check_stall()
            self.assertIsNone(controller.shutdown_at)
            bridge._dispatch("auto_shutdown_on_stall", True)
            self.assertTrue(self.make_controller().snapshot()["autoShutdownOnStall"])
            self.assertTrue(watch.shutdown_enabled)
            watch.reset()  # A kill resets both timers, even just before the deadline.
            clock.return_value = 3699
            watch.check_stall()
            self.assertEqual(controller.snapshot()["farmNoKillSeconds"], 1799)
            clock.return_value = 3700
            with self.assertRaises(FarmStalled) as caught:
                watch.check_stall()
            controller.notify("route_done", caught.exception)
            controller.tick()
            state = controller.snapshot()
            self.assertEqual((state["shutdownReason"], state["shutdownSeconds"]), ("auto_shutdown_on_stall", 60))
            self.assertFalse(state["farmTiming"])
            self.assertTrue(state["canStop"])
            controller.set_auto_shutdown(False)
            self.assertEqual(controller.shutdown_at, 3760)
            clock.return_value = 3759.9
            controller.tick()
            shutdown.assert_not_called()
            bridge._dispatch("auto_shutdown_on_stall", False)
            self.assertIsNone(controller.shutdown_at)
            self.assertFalse(self.make_controller().snapshot()["autoShutdownOnStall"])
            self.assertNotIn("目标已达成", controller.state)
            clock.return_value = 3760
            controller.tick()
            shutdown.assert_not_called()

    def test_stall_shutdown_after_worker_cleanup_honors_user_stop_close_timer_and_last_second_f10(self):
        with patch("launch_controller.subprocess.run") as shutdown, \
             patch("launch_controller.time.monotonic", return_value=100) as clock:
            for reason in ("manual", "timed", "close", "disabled", "F10", "normal"):
                with self.subTest(reason=reason):
                    clock.return_value = 100
                    c = self.make_controller()
                    c.set_farm_stall_minutes(30)
                    c.set_farm_stop_minutes(30 if reason == "timed" else 0)
                    c.set_auto_shutdown(True, on_stall=True)
                    watch = self.start_mock_farm(c)
                    clock.return_value = 1900
                    with self.assertRaises(FarmStalled) as caught:
                        watch.check_stall()
                    if reason == "manual":
                        c.recorder.route_stop.set()
                    elif reason == "disabled":
                        c.set_auto_shutdown(False, on_stall=True)
                    c.notify("route_done", caught.exception)
                    c.tick()
                    if reason in ("manual", "timed", "disabled"):
                        self.assertIsNone(c.shutdown_at)
                    else:
                        self.assertEqual(c.shutdown_at, 1960)
                    if reason == "F10":
                        c.recorder.control_queue.put("Key.f10")
                    elif reason == "close":
                        c.close()
                    clock.return_value = 1960
                    c.tick()
                    c.tick()
                    self.assertIsNone(c.shutdown_at)
                    if reason == "normal":
                        shutdown.assert_called_once()
                        self.assertEqual(shutdown.call_args.args[0][1:], ["/s", "/t", "0"])
                    else:
                        shutdown.assert_not_called()

    def test_unexpected_worker_exit_waits_for_full_inactivity_period_without_blocking_restart(self):
        with patch("launch_controller.subprocess.run") as shutdown, \
             patch("launch_controller.time.monotonic", return_value=100) as clock:
            for reason in ("restart", "F10", "off", "timed", "deadline"):
                with self.subTest(reason=reason):
                    clock.return_value = 100
                    c = self.make_controller()
                    c.set_farm_stall_minutes(30)
                    c.set_farm_stop_minutes(15 if reason == "timed" else 0)
                    c.set_auto_shutdown(True, on_stall=True)
                    watch = self.start_mock_farm(c)
                    clock.return_value = 200
                    watch.reset()
                    clock.return_value = 500
                    c.finish_route(RouteStop("运行中断"))
                    self.assertTrue(c.idle)
                    if reason == "timed":
                        self.assertIsNone(c.stall_wait_until)
                        continue
                    self.assertEqual(c.snapshot()["stallWaitSeconds"], 1500)
                    c.set_farm_stall_minutes(1)
                    self.assertEqual(c.snapshot()["farmStallMinutes"], 30)
                    self.assertTrue(c.snapshot()["canStop"])
                    self.assertIsNone(c.shutdown_at)
                    if reason == "restart":
                        self.start_mock_farm(c)
                    elif reason == "F10":
                        self.recorder.control_queue.put("Key.f10")
                    elif reason == "off":
                        c.set_auto_shutdown(False, on_stall=True)
                    else:
                        c.select_page("materials")
                    clock.return_value = 2000
                    c.tick()
                    self.assertIsNone(c.stall_wait_until)
                    if reason == "deadline":
                        self.assertEqual(c.snapshot()["shutdownSeconds"], 60)
                        c.stop()
                    self.assertIsNone(c.shutdown_at)
                    shutdown.assert_not_called()

    def test_bad_settings_and_failed_save_never_enable_or_rearm_shutdown(self):
        c = self.controller
        bridge = WebBridge(c, None)
        for value in (1, "false", None):
            bridge._dispatch("auto_shutdown_on_stall", value)
            self.assertFalse(c.snapshot()["autoShutdownOnStall"])
        with patch("launch_controller.atomic_json", side_effect=OSError("写入失败")):
            with self.assertRaises(OSError):
                c.set_auto_shutdown(True, on_stall=True)
            self.assertFalse(c.snapshot()["autoShutdownOnStall"])
        c.set_auto_shutdown(True, on_stall=True)
        c.schedule_shutdown("auto_shutdown_on_stall")
        with patch("launch_controller.atomic_json", side_effect=OSError("写入失败")):
            with self.assertRaises(OSError):
                c.set_auto_shutdown(False, on_stall=True)
        self.assertIsNone(c.shutdown_at)
        self.assertFalse(c.snapshot()["autoShutdownOnStall"])

    def test_stall_shutdown_excludes_bad_setup_demos_and_ordinary_success(self):
        c = self.controller
        c.set_auto_shutdown(True, on_stall=True)
        with patch("launch_controller.subprocess.run") as shutdown:
            for mode, error in (("campaign", RouteStop("样本无法读取")), ("campaign", None),
                                ("campaign_demo", None), ("campaign_verify", None), ("replay", None)):
                c.route_mode = mode
                c.recorder.route_stop = Event()
                c.finish_route(error)
                self.assertIsNone(c.shutdown_at)
            shutdown.assert_not_called()

    def test_shutdown_requires_opt_in_and_all_goals_after_success(self):
        controller = self.controller
        recorder = self.recorder
        rows = {key: {"bag": goal, "offered": 0} for key, goal in ACHIEVEMENT_GOALS.items()}
        controller.save_farm_counts({"rows": rows})

        def finish(mode="campaign", error=None, cancelled=False, stopping=False):
            recorder.route_stop = Event()
            if stopping:
                recorder.route_stop.set()
            controller.route_mode = mode
            controller.finish_route(error, cancelled=cancelled)

        with patch("launch_controller.subprocess.run") as shutdown, \
             patch("launch_controller.time.monotonic", return_value=100) as timer:
            finish()
            self.assertIsNone(controller.shutdown_at)
            controller.set_auto_shutdown(True)
            self.assertTrue(self.make_controller().snapshot()["autoShutdown"])
            finish("campaign_verify")
            self.assertIsNone(controller.shutdown_at)
            finish(error="未确认回火")
            self.assertIsNone(controller.shutdown_at)
            finish(cancelled=True)
            self.assertIsNone(controller.shutdown_at)
            finish(stopping=True)
            self.assertIsNone(controller.shutdown_at)

            rows["tongue"]["bag"] = 0
            controller.save_farm_counts({"rows": rows})
            finish()
            self.assertIsNone(controller.shutdown_at)
            rows["tongue"]["bag"] = ACHIEVEMENT_GOALS["tongue"]
            controller.save_farm_counts({"rows": rows})
            finish()
            self.assertTrue(controller.snapshot()["canStop"])
            self.assertEqual(controller.shutdown_at, 160)
            controller.set_auto_shutdown(False, on_stall=True)
            self.assertEqual(controller.shutdown_at, 160)
            self.assertEqual(controller.snapshot()["shutdownReason"], "auto_shutdown")
            controller.tick()
            shutdown.assert_not_called()
            self.recorder.control_queue.put("Key.f10")
            timer.return_value = 160
            controller.tick()
            shutdown.assert_not_called()
            self.assertIsNone(controller.shutdown_at)

            finish()
            controller.set_auto_shutdown(False)
            self.assertIsNone(controller.shutdown_at)
            controller.set_auto_shutdown(True)
            finish()
            timer.return_value = 220
            controller.tick()
            controller.tick()
            shutdown.assert_called_once()
            self.assertEqual(shutdown.call_args.args[0][1:], ["/s", "/t", "0"])

    def test_farm_all_lists_unavailable_routes_but_single_uses_only_selected_route(self):
        controller = self.controller
        rows = {key: {"bag": 0, "offered": 0} for key in ROUTE_MATERIALS}
        rows["concord"]["bag"] = 30
        controller.save_farm_counts({"rows": rows})
        battle = self.material_recording("solar")
        back = self.material_recording("back")
        out = self.material_recording("out")
        controller.save_material_entry("sunlight", {"reference": str(battle), "status": "passed"})
        sunshine = controller.sample_path("sunlight")
        sunshine.mkdir(parents=True)
        for name in ("name.png", "icon.png", "kill-0.png"):
            (sunshine / name).touch()
        with patch.object(controller, "material_travel_folders", return_value={"outbound": out, "inbound": back}):
            for verify, demo in ((False, True), (False, False)):
                job = controller._prepare_campaign(("sunlight",) if demo else "sunlight", verify=verify, demo=demo)
                self.assertEqual(job.hub_reference, back)
            controller.arm_campaign()
            job = controller.campaign_arm[0]
            self.assertTrue(job.rotate_on_drop)
            self.assertEqual(job.hub_reference, back)
            self.assertEqual([r.key for r in job.routes], ["sunlight"])
            self.assertEqual([i.material for i in job.unavailable], ["shackle", "swordgrass", "tongue", "dregs"])
            self.assertIn("枷锁脊椎骨", controller.snapshot()["step"])
            controller.stop()
            self.assertIsNone(controller.campaign_arm)
            controller.farm_progress.begin("sunlight", "older/sunlight/round_000001")
            controller.arm_campaign("sunlight")
            self.assertEqual([route.key for route in controller.campaign_arm[0].routes], ["sunlight"])
            self.assertEqual(controller.campaign_arm[0].hub_reference, back)
            controller.stop()
            self.assertIsNone(controller.campaign_arm)

    def test_numpad_selects_farming_route_and_keeps_top_row_digits_for_game(self):
        controller = self.controller
        self.recorder.hotkeys_down = set()
        self.recorder.route_stop = None
        packet = Packet()
        packet.header.kind = 1
        keys = (None, *ROUTE_MATERIALS)
        for number, selected in enumerate(keys, start=3):
            with self.subTest(number=number):
                with patch.object(controller, "_prepare_campaign") as prepare, \
                     patch("launch_controller.RouteWindows") as windows, \
                     patch.object(controller, "start_route_worker") as worker:
                    windows.return_value.current.return_value = None
                    packet.data.keyboard.vk = 0x60 + number
                    Recorder.raw_event(self.recorder, *decode(packet, 100))
                    controller.tick()
                    prepare.assert_not_called()

                    windows.return_value.current.return_value = object()
                    packet.data.keyboard.vk = ord(str(number))
                    Recorder.raw_event(self.recorder, *decode(packet, 101))
                    controller.tick()
                    prepare.assert_not_called()
                    self.recorder.enqueue.assert_called_with("key_down", **decode(packet, 101)[1])

                    self.recorder.hotkeys_down.clear()
                    packet.data.keyboard.vk = 0x60 + number
                    Recorder.raw_event(self.recorder, *decode(packet, 102))
                    controller.tick()
                    prepare.assert_called_once_with(selected, verify=False)
                    worker.assert_called_once()
                    controller.finish_route(None)
        snapshot = controller.snapshot()
        self.assertEqual(snapshot["farmAllKey"], "小键盘 3")
        self.assertEqual([row["shortcut"] for row in snapshot["farmCounts"]],
                         [f"小键盘 {number}" for number in range(4, 10)])

    def test_demo_arms_without_counts_or_samples_and_times_the_full_job(self):
        controller = self.controller
        controller.select_page("demo")
        controller.set_auto_shutdown(True)
        controller.set_farm_stop_minutes(1)
        controller.coin_reference = self.path / "coin_reference.png"
        battle = self.material_recording("demo-battle")
        back = self.material_recording("demo-return")
        out = self.material_recording("demo-out")
        controller.save_material_entry("sunlight", {"reference": str(battle), "status": "passed"})
        controller.farm_seconds = 20

        with patch.object(controller, "material_travel_folders", return_value={"outbound": out, "inbound": back}), \
             patch("launch_controller.RouteWindows") as windows, \
             patch.object(controller, "start_route_worker") as worker, \
             patch("launch_controller.time.monotonic", return_value=100) as clock:
            controller.arm_demo()
            job = controller.campaign_arm[0]
            self.assertEqual([route.key for route in job.routes], ["sunlight"])
            self.assertTrue(job.demo)
            self.assertIsNone(job.progress)
            self.assertEqual(job.coin, controller.coin_reference)
            self.assertTrue(controller.snapshot()["demoArmed"])
            self.assertEqual(controller.snapshot()["farmSeconds"], 20)

            clock.return_value = 104
            controller.start_campaign(selected="sunlight")
            worker.assert_not_called()
            controller.start_campaign()
            worker.assert_called_once_with(windows.return_value, windows.return_value.current.return_value,
                                           "campaign_demo", job)
            clock.return_value = 111
            self.assertTrue(controller.snapshot()["farmTiming"])
            self.assertIsNone(controller.snapshot()["farmStopSeconds"])
            self.assertEqual(controller.snapshot()["farmSeconds"], 27)
            controller.notify("route_step", {"step": "等待传送落地", "elapsed_s": 7, "frame": None})
            controller.tick()
            clock.return_value = 119
            self.assertEqual(controller.snapshot()["farmSeconds"], 35)
            controller.notify("route_duration", 15)
            controller.notify("route_demo_done", ())
            controller.tick()
            clock.return_value = 140
            state = controller.snapshot()
            self.assertEqual(state["farmSeconds"], 35)
            self.assertFalse(state["farmTiming"])
            self.assertEqual(state["state"], "演示完成")
            self.assertIsNone(controller.shutdown_at)

    def test_demo_results_distinguish_retries_and_expire_after_loadout_change_or_restart(self):
        controller = self.controller
        controller.select_page("demo")
        entry = {"reference": str(self.material_recording("demo-a")), "status": "passed"}
        controller.save_material_entry("tongue", entry)

        def result(status, *, retrying=False):
            controller.notify("route_step", {"step": status, "elapsed_s": 1, "frame": None,
                                            "demo_result": {"material": "tongue", "status": status,
                                                            "retrying": retrying}})
            controller.tick()

        with patch("launch_controller.RouteWindows"), patch.object(controller, "start_route_worker"):
            controller.start_campaign()
            self.assertIsNone(controller.snapshot()["demoRetry"])
            result("首次未完成", retrying=True)
            self.assertEqual(controller.snapshot()["demoResults"], {"tongue": "首次未完成"})
            controller.notify("route_step", {"step": "等待传送落地画面稳定", "elapsed_s": 2, "frame": None})
            controller.tick()
            self.assertEqual(controller.snapshot()["demoRetry"], "tongue")
            result("重试完成")
            self.assertIsNone(controller.snapshot()["demoRetry"])
            controller.notify("route_demo_done", ())
            controller.tick()
            self.assertEqual(controller.snapshot()["demoResults"], {"tongue": "重试完成"})
            self.assertIn("发青舌头重试后完成", controller.step)
            controller.start_campaign()
            self.assertEqual(controller.snapshot()["demoResults"], {})
            result("首次完成")
            controller.notify("route_demo_done", ())
            controller.tick()
            controller.save_material_entry("tongue", {**entry, "auto_loadout": False})
            self.assertEqual(controller.snapshot()["demoResults"], {})

    def test_retry_notice_cannot_outlive_stop_or_reappear_from_queued_events(self):
        controller = self.controller
        controller.select_page("demo")
        controller.save_material_entry("tongue", {"reference": str(self.material_recording("demo-cancel")),
                                                  "status": "passed"})
        step = {"step": "准备重试", "elapsed_s": 1, "frame": None,
                "demo_result": {"material": "tongue", "status": "首次未完成", "retrying": True}}
        with patch("launch_controller.RouteWindows"), patch.object(controller, "start_route_worker"):
            controller.start_campaign()
            controller.notify("route_step", step)
            controller.tick()
            self.assertEqual(controller.snapshot()["demoRetry"], "tongue")
            controller.stop()
            self.assertIsNone(controller.snapshot()["demoRetry"])
            controller.notify("route_step", step)
            controller.tick()
            self.assertIsNone(controller.snapshot()["demoRetry"])
            controller.notify("route_cancelled", None)
            controller.tick()
            self.assertIsNone(controller.snapshot()["demoRetry"])

    def test_direct_demo_shortcut_uses_checked_routes_and_obeys_stop(self):
        controller = self.controller
        controller.select_page("demo")
        for key in ("sunlight", "dregs"):
            battle = self.material_recording(key)
            controller.save_material_entry(key, {"reference": str(battle), "status": "passed"})
        out = self.material_recording("out")
        back = self.material_recording("back")
        with (
            patch.object(controller, "material_travel_folders", return_value={"outbound": out, "inbound": back}),
            patch("launch_controller.RouteWindows") as windows,
            patch.object(controller, "start_route_worker") as worker,
        ):
            self.assertEqual(controller.snapshot()["demoSelection"], ["sunlight", "dregs"])
            controller.select_demo_route({"id": "sunlight", "selected": False})
            controller.select_demo_route({"id": "dregs", "selected": False})
            self.recorder.control_queue.put(FARM_ALL_EVENT)
            controller.tick()
            worker.assert_not_called()
            self.assertEqual(controller.snapshot()["state"], "演示未开始")
            controller.select_demo_route({"id": "dregs", "selected": True})
            self.recorder.control_queue.put("Key.f10")
            self.recorder.control_queue.put(FARM_ALL_EVENT)
            controller.tick()
            worker.assert_not_called()
            windows.return_value.current.return_value = None
            self.recorder.control_queue.put(FARM_ALL_EVENT)
            controller.tick()
            worker.assert_not_called()
            windows.return_value.current.return_value = Mock()
            self.recorder.control_queue.put(FARM_ALL_EVENT)
            controller.tick()
        job = worker.call_args.args[3]
        self.assertEqual(worker.call_args.args[2], "campaign_demo")
        self.assertEqual([route.key for route in job.routes], ["dregs"])

    def test_route_error_explains_how_to_repair_and_opens_the_material(self):
        controller = self.controller
        controller.begin("route", "正在核对")
        controller.route_mode = "campaign_demo"
        reason = "战斗录像的画面日志或视频帧数不完整"
        controller.notify("route_step", {"step": f"停止：{reason}", "elapsed_s": 2, "frame": None})
        controller.notify("route_done", RouteRepairError(reason, "battle", "sunlight"))
        controller.tick()
        state = controller.snapshot()
        self.assertEqual(state["state"], "演示已停止")
        self.assertIn(reason, state["step"])
        hint, = state["repairs"]
        self.assertEqual((hint["area"], hint["material"], hint["action"]), ("battle", "sunlight", "materials"))
        self.assertIn("F8", hint["instruction"])
        self.assertIn("F6", hint["instruction"])
        controller.open_repair_material(hint["material"])
        self.assertEqual((controller.page, controller.material_route), ("materials", "sunlight"))
        controller.begin("route", "正在试跑")
        self.assertEqual(controller.snapshot()["repairs"], [])

    def test_incomplete_campaign_names_every_repair_and_never_schedules_success_shutdown(self):
        controller = self.controller
        controller.settings["auto_shutdown"] = True
        controller.begin("route", "正在核对")
        controller.route_mode = "campaign"
        error = IncompleteCampaign((RouteRepairError("营火未确认", "travel", "tongue"),
                                    RouteRepairError("武器未确认", "trial", "dregs")))
        controller.notify("route_done", error)
        controller.tick()
        state = controller.snapshot()
        self.assertIn("未全部完成", state["state"])
        self.assertIn("发青舌头", state["step"])
        self.assertIn("人心沉淀物", state["step"])
        self.assertEqual([(r["material"], r["detail"]) for r in state["repairs"]],
                         [("tongue", "营火未确认"), ("dregs", "武器未确认")])
        self.assertIsNone(controller.shutdown_at)
        self.assertIsNone(controller.stall_wait_until)

    def test_live_kill_clears_only_the_obsolete_no_kill_warning(self):
        c = self.controller
        c.route_mode = "campaign"
        for code in ("coin_empty", "no_kills", "storage_full"):
            c.notify("route_step", {"step": code, "elapsed_s": 1, "frame": None, "notice": code})
        c.tick()
        self.assertIn("no_kills", c.route_notices)
        c.notify("route_step", {"step": "魂量增长，至少击杀 1 次", "elapsed_s": 2,
                                "frame": None, "notice": "kill_confirmed"})
        c.tick()
        self.assertEqual(set(c.route_notices), {"coin_empty", "storage_full"})

    def test_route_notices_are_aggregated_and_kept_until_the_next_task(self):
        controller = self.controller
        controller.route_mode = "campaign"
        controller.begin("route", "准备刷取")
        self.recorder.route_stop = Event()
        controller.message("刷取中", "已确认魂3在前台。", "active")
        for elapsed, note, detail in (
                (1, "coin_empty", "硬币数量为零"),
                (2, "storage_full", "已确认持有与收纳上限"),
                (3, "coin_empty", "本次到访跳过硬币"),
                (4, None, "开始回放"),
        ):
            controller.notify("route_step", {"step": detail, "elapsed_s": elapsed, "frame": None, "notice": note})
        controller.tick()
        state = controller.snapshot()
        self.assertEqual((state["state"], state["tone"], state["step"]), ("刷取中", "active", "开始回放"))
        self.assertFalse(self.recorder.route_stop.is_set())
        self.assertEqual(state["routeNotices"], [
            {"label": "生锈硬币已用完", "count": 2, "detail": "本次到访跳过硬币"},
            {"label": "道具持有与收纳已满", "count": 1, "detail": "已确认持有与收纳上限"},
        ])
        controller.finish_route(None, cancelled=True)
        self.assertEqual(controller.snapshot()["routeNotices"], state["routeNotices"])
        controller.begin("capture", "准备录像")
        self.assertEqual(controller.snapshot()["routeNotices"], [])

    def test_six_material_recordings_are_tagged_and_remembered_independently(self):
        controller = self.controller
        controller.select_page("materials")
        with patch("launch_controller.prepare_reference"):
            for key, (_, recording_label, _) in ROUTE_MATERIALS.items():
                controller.select_material_route(key)
                controller.start_capture()
                purpose, metadata = self.recorder.launch.call_args.args
                self.assertEqual((purpose, metadata["material_route_id"], metadata["material"]),
                                 ("capture", key, recording_label))
                folder = self.material_recording(key)
                controller.notify("done", {"path": folder, "purpose": "capture", "error": None,
                                           "meta": {"status": "complete", "metadata": metadata}})
                controller.tick()
        self.assertIsNone(controller.replay_folder)
        restored = self.make_controller().snapshot()
        self.assertEqual(restored["materialRoute"], "dregs")
        self.assertEqual({row["reference"]: row["status"] for row in restored["materialRoutes"]},
                         dict.fromkeys(ROUTE_MATERIALS, "ready"))
        self.assertEqual(restored["concordRemaining"], 30)

    def test_capture_with_advice_is_ready_for_f6_then_requires_player_review(self):
        controller = self.controller
        controller.select_page("materials")
        controller.select_material_route("sunlight")
        folder = self.material_recording("fast-finish")
        controller.start_capture()
        purpose, metadata = self.recorder.launch.call_args.args

        def warn(*args, hints):
            hints.append("收尾停留较短")

        with patch("launch_controller.prepare_reference", side_effect=warn):
            controller.notify("done", {"path": folder, "purpose": purpose, "error": None,
                                       "meta": {"status": "complete", "metadata": metadata}})
            controller.tick()
        state = controller.snapshot()
        self.assertEqual(state["state"], "材料录像已保存")
        self.assertIn("F6", state["step"])
        self.assertEqual(state["repairs"], [])
        restored = self.make_controller(recording_tab=True)
        row = next(r for r in restored.snapshot()["materialRoutes"] if r["id"] == "sunlight")
        self.assertEqual((row["status"], row["available"]), ("ready", True))
        self.assertIn("收尾停留较短", row["detail"])
        restored.confirm_material_trial(True)
        self.assertEqual(restored.material_entry("sunlight")["status"], "ready")
        with patch("launch_controller.RouteWindows") as windows, patch.object(restored, "start_route_worker") as worker:
            windows.return_value.current.return_value = SimpleNamespace(width=1920, height=1080, dpi=96)
            restored.start_material_trial()
            worker.assert_called_once()
        evidence = self.path / "review"
        evidence.mkdir()
        (evidence / "run.jsonl").touch()
        restored.notify("route_path", evidence)
        restored.notify("route_done", None)
        restored.tick()
        self.assertEqual(restored.material_entry("sunlight")["status"], "pending")
        restored.confirm_material_trial(True)
        self.assertEqual(restored.material_entry("sunlight")["status"], "passed")
        with patch("launch_controller.prepare_reference", side_effect=RouteStop("录像文件不完整")):
            restored.select_material_reference(self.material_recording("broken"))
        self.assertEqual(restored.material_entry("sunlight")["reference"], folder.name)
        self.assertEqual(restored.material_entry("sunlight")["status"], "passed")

    def test_new_full_recording_replaces_builtin_battle_and_keeps_travel(self):
        controller = self.controller
        controller.select_page("materials")
        builtin = self.material_recording("builtin")
        (builtin / "route.avi").unlink()
        (builtin / BATTLE_FRAMES).touch()
        outbound = self.material_recording("outbound")
        inbound = self.material_recording("inbound")
        controller.save_material_entry("concord", {"reference": builtin.name, "status": "passed"})
        controller.save_material_settings(material_travel={
            "concord": {"legs": {"outbound": outbound.name, "inbound": inbound.name}},
        })
        demo = controller._prepare_campaign(("concord",), verify=False, demo=True)
        self.assertEqual(demo.routes[0].battle, builtin)
        controller.arm_material_trial()
        self.assertTrue(controller.snapshot()["materialArmed"])
        controller.stop()

        controller.start_capture()
        purpose, metadata = self.recorder.launch.call_args.args
        own = self.material_recording("own")
        with patch("launch_controller.prepare_reference") as prepare:
            controller.notify("done", {"path": own, "purpose": purpose, "error": None,
                                       "meta": {"status": "complete", "metadata": metadata}})
            controller.tick()
            prepare.assert_called_once()
        self.assertEqual(controller.material_entry("concord"), {"reference": own.name, "status": "ready"})
        self.assertEqual(controller.material_travel_folders("concord"), fixed_routes("concord"))
        self.assertTrue((builtin / BATTLE_FRAMES).is_file())
        self.assertTrue((own / "route.avi").is_file())

    def test_material_trial_checks_foreground_and_allows_review_without_loot(self):
        controller = self.controller
        controller.select_page("materials")
        folder = self.material_recording("recording")
        other = self.material_recording("replacement")
        with patch("launch_controller.prepare_reference"):
            controller.select_material_reference(folder)
            controller.arm_material_trial()
            with patch("launch_controller.RouteWindows") as windows, \
                 patch.object(controller, "start_route_worker") as worker:
                windows.return_value.current.return_value = None
                controller.start_material_trial()
                worker.assert_not_called()
                self.assertTrue(controller.snapshot()["materialArmed"])
                info = SimpleNamespace(width=1920, height=1080, dpi=96)
                windows.return_value.current.return_value = info
                controller.start_material_trial()
                worker.assert_called_once_with(windows.return_value, info, "material_trial", ("concord", folder))
            attempt = self.path / "attempt"
            attempt.mkdir()
            (attempt / "run.jsonl").touch()
            controller.notify("route_path", attempt)
            controller.notify("route_done", None)
            controller.tick()
            (attempt / "run.jsonl").unlink()  # Diagnostic rotation must not invalidate a completed trial.
            restored = self.make_controller()
            restored.select_page("materials")
            restored.confirm_material_trial(True)
            self.assertEqual(restored.material_entry("concord")["status"], "passed")
            self.assertEqual(restored.concord_remaining, 30)
            self.assertEqual(restored.proof_count, 0)
            restored.select_material_reference(other)
            self.assertEqual(restored.material_entry("concord"), {"reference": "replacement", "status": "ready"})
            self.assertTrue(attempt.is_dir())

    def test_rerunning_approved_route_starts_only_one_trial(self):
        controller = self.controller
        controller.select_page("materials")
        folder = self.material_recording("approved_recording")
        entry = {"reference": folder.name, "status": "passed", "attempt": "reviewed_attempt"}
        controller.save_material_entry("concord", entry)
        controller.arm_material_trial()
        self.assertTrue(controller.snapshot()["materialArmed"])
        with patch("launch_controller.RouteWindows") as windows, \
             patch.object(controller, "start_route_worker") as worker:
            info = SimpleNamespace(width=1920, height=1080, dpi=96)
            windows.return_value.current.return_value = info
            controller.start_material_trial()
            worker.assert_called_once_with(windows.return_value, info, "material_trial", ("concord", folder))
        latest = self.path / "next_trial"
        latest.mkdir()
        (latest / "run.jsonl").touch()
        controller.notify("route_path", latest)
        controller.notify("route_cancelled", None)
        controller.tick()
        saved = controller.material_entry("concord")
        self.assertEqual(saved["status"], "passed")
        self.assertEqual(saved["attempt"], "reviewed_attempt")
        self.assertNotIn("last_trial", saved)
        self.assertEqual(self.make_controller(recording_tab=True).material_entry("concord"), saved)


    def test_replacing_battle_reference_keeps_travel_and_updates_new_campaign(self):
        controller = self.controller
        controller.select_page("materials")
        controller.select_material_route("sunlight")
        old, new, outbound, inbound = (
            self.material_recording(name) for name in ("old_battle", "new_battle", "outbound", "inbound"))
        controller.save_material_entry("sunlight", {"reference": old.name, "status": "passed"})
        controller.save_material_settings(material_travel={
            "sunlight": {"reference": old.name, "legs": {"outbound": str(outbound), "inbound": inbound.name}},
        })
        with patch("launch_controller.prepare_reference"):
            controller.select_material_reference(new)
        controller = self.make_controller(recording_tab=True)
        paths = {"outbound": outbound, "inbound": inbound}
        self.assertEqual(controller.material_travel_folders("sunlight"), fixed_routes("sunlight"))
        self.assertIsNone(controller._prepare_campaign("sunlight", verify=True))

        attempt = self.path / "new_attempt"
        attempt.mkdir()
        (attempt / "run.jsonl").touch()
        controller.save_material_entry("sunlight", {"reference": new.name, "status": "pending",
                                                     "attempt": attempt.name})
        controller.confirm_material_trial(True)
        controller.save_farm_counts({"rows": {key: {"bag": 0, "offered": 0} for key in ROUTE_MATERIALS}})
        samples = controller.sample_path("sunlight")
        samples.mkdir(parents=True)
        for filename in ("name.png", "icon.png", "kill-0.png"):
            (samples / filename).touch()
        controller.select_page("home")
        controller.arm_campaign("sunlight")
        job, _ = controller.campaign_arm
        self.assertEqual((job.routes[0].battle, job.routes[0].travel), (new, fixed_routes("sunlight")))

    def test_navigation_ignores_stale_legacy_paths(self):
        self.controller.settings["material_travel"] = {"sunlight": {"legs": {"inbound": "deleted"}}}
        self.assertEqual(self.controller.material_travel_folders("sunlight"), fixed_routes("sunlight"))
        self.assertFalse(hasattr(self.controller, "save_material_travel"))

    def test_armed_trial_can_be_cancelled(self):
        controller = self.controller
        controller.select_page("materials")
        folder = self.material_recording("recording")
        with patch("launch_controller.prepare_reference"):
            controller.select_material_reference(folder)
        with patch.object(controller, "start_route") as legacy, \
             patch("launch_controller.RouteWindows") as windows:
            controller.arm_material_trial()
            self.recorder.control_queue.put("Key.f10")
            controller.tick()
            self.assertFalse(controller.snapshot()["materialArmed"])
            legacy.assert_not_called()
            windows.assert_not_called()

    def test_raw_f6_starts_selected_material_from_game_without_arming(self):
        controller = self.controller
        controller.select_page("materials")
        controller.select_material_route("sunlight")
        folder = self.material_recording("sunlight")
        with patch("launch_controller.prepare_reference"):
            controller.select_material_reference(folder)
        self.recorder.hotkeys_down = set()
        self.recorder.route_stop = None
        key = Packet()
        key.header.kind = 1
        key.data.keyboard.vk = 0x75
        event, payload = decode(key, 10)
        self.assertEqual(payload["key"], START_EVENT)
        info = SimpleNamespace(width=1920, height=1080, dpi=96)
        with patch("launch_controller.RouteWindows") as windows, \
             patch.object(controller, "start_route_worker") as worker:
            windows.return_value.current.return_value = None
            self.recorder.control_queue.put(START_EVENT)
            controller.tick()
            worker.assert_not_called()
            windows.return_value.current.return_value = info
            controller.select_page("home")
            controller.start_material_trial()
            worker.assert_not_called()
            controller.select_page("materials")
            Recorder.raw_event(self.recorder, event, payload)
            Recorder.raw_event(self.recorder, event, payload)
            self.assertEqual(self.recorder.control_queue.qsize(), 1)
            controller.tick()
            worker.assert_called_once_with(windows.return_value, info, "material_trial", ("sunlight", folder))
            self.recorder.enqueue.assert_not_called()

    def test_reference_selection_keeps_previous_on_error(self):
        controller = self.controller
        controller.select_mode("replay")
        valid = self.path / "valid"
        invalid = self.path / "invalid"
        with patch("launch_controller.replay_metadata", side_effect=[{}, ValueError("bad reference")]):
            controller.select_reference(valid)
            controller.select_reference(invalid)
        state = controller.snapshot()
        self.assertEqual(state["reference"], "valid")
        self.assertEqual(state["tone"], "error")
        self.assertEqual(state["startKey"], "F6")

    def test_capture_starts_directly_and_waits_for_worker_on_close(self):
        controller = self.make_controller(recording_tab=True)
        self.assertEqual(controller.snapshot()["page"], "materials")
        self.recorder.control_queue.put("Key.f8")
        self.assertTrue(controller.tick())
        self.recorder.launch.assert_called_once()
        self.assertEqual(self.recorder.launch.call_args.args[0], "capture")
        controller.start_capture()
        self.recorder.launch.assert_called_once()
        self.assertEqual(controller.snapshot()["task"], "capture")

        self.recorder.busy = True
        controller.close()
        self.recorder.stop.assert_called_once_with("user_stop")
        self.assertTrue(controller.tick())
        self.recorder.shutdown.assert_not_called()
        self.recorder.busy = False
        controller.notify("done", {"path": None, "meta": None, "error": None, "purpose": "capture"})
        self.assertFalse(controller.tick())
        self.recorder.shutdown.assert_called_once()

    def test_stuck_cleanup_keeps_instance_busy_and_reports_the_wait_until_safe(self):
        with patch("launch_controller.time.monotonic") as now:
            now.return_value = 10
            self.recorder.busy = True
            self.controller.close()
            self.assertTrue(self.controller.tick())
            now.return_value = 40
            self.assertTrue(self.controller.tick())
            waiting = self.controller.snapshot()
            self.assertIn("退出", waiting["state"])
            self.assertIn("不要", waiting["step"])
            self.assertFalse(waiting["idle"])
            self.recorder.shutdown.assert_not_called()
            self.recorder.busy = False
            self.assertFalse(self.controller.tick())
            self.recorder.shutdown.assert_called_once()

    def test_stop_wins_over_earlier_and_later_keys_in_the_same_input_batch(self):
        self.controller.select_page("materials")
        for key in ("record", "Key.f10", "record"):
            self.recorder.control_queue.put(key)
        self.controller.tick()
        self.assertIsNone(self.controller.snapshot()["task"])
        self.assertFalse(self.controller.snapshot()["canStop"])
        self.recorder.launch.assert_not_called()

    def test_material_recording_hotkeys_use_selected_route(self):
        controller = self.controller
        controller.select_page("materials")
        self.recorder.hotkeys_down = set()
        self.recorder.route_stop = None
        for material in ("concord", "sunlight"):
            with self.subTest(material=material):
                controller.select_material_route(material)
                Recorder.raw_event(self.recorder, "key_down", {"key": "Key.f8"})
                Recorder.raw_event(self.recorder, "key_up", {"key": "Key.f8"})
                controller.tick()
                purpose, metadata = self.recorder.launch.call_args.args
                self.assertEqual(purpose, "capture")
                self.assertEqual(metadata["material_route_id"], material)
                self.recorder.busy = True
                self.recorder.snapshot_requested.reset_mock()
                self.recorder.stop.reset_mock()
                Recorder.raw_event(self.recorder, "key_down", {"key": SNAPSHOT_EVENT})
                Recorder.raw_event(self.recorder, "key_up", {"key": SNAPSHOT_EVENT})
                controller.tick()
                self.recorder.snapshot_requested.set.assert_called_once_with()
                Recorder.raw_event(self.recorder, "key_down", {"key": "Key.f10"})
                Recorder.raw_event(self.recorder, "key_up", {"key": "Key.f10"})
                self.recorder.stop.assert_called_once_with("user_stop")
                self.recorder.busy = False
                controller.notify("done", {"path": None, "meta": None, "error": None, "purpose": "capture"})
                controller.tick()

    def test_waiting_for_foreground_stop_and_switch_page(self):
        controller = self.controller
        controller.select_mode("return")
        windows = Mock()
        windows.current.return_value = None
        windows.find_game.return_value = (100, 200, False)
        windows.game_pid.return_value = 200
        with patch("launch_controller.RouteWindows", return_value=windows):
            controller.start_route()
        waiting = controller.snapshot()
        self.assertTrue(waiting["canFocus"] and waiting["canStop"])
        self.assertEqual(waiting["tone"], "warning")
        controller.select_page("materials")
        controller.select_mode("double")
        self.assertEqual(controller.snapshot()["mode"], "return")
        self.assertEqual(controller.snapshot()["log"], waiting["log"])
        controller.stop()
        self.assertTrue(self.recorder.route_stop.is_set())
        self.assertTrue(controller.tick())
        stopped = controller.snapshot()
        self.assertFalse(stopped["canStop"])
        self.assertTrue(stopped["idle"])
        self.assertEqual(stopped["tone"], "error")

    def test_route_journal_and_completion(self):
        controller = self.controller
        controller.select_mode("loop")
        controller.begin("route", "准备试跑")
        controller.notify("route_path", self.path)
        controller.notify("route_step", {"step": "已确认起点", "elapsed_s": 2, "frame": "2.000.png"})
        controller.notify("route_done", None)
        controller.tick()
        state = controller.snapshot()
        self.assertEqual(state["tone"], "success")
        self.assertTrue(state["hasImage"])
        self.assertEqual(state["path"], str(self.path))
        self.assertEqual(state["log"][-1][1:], ("+2.00s", "已确认起点"))

    def test_ten_rounds_uses_named_reference_even_when_another_clip_is_selected(self):
        pinned = self.path / "route_approved"
        pinned.mkdir()
        name = "亚诺尔隆德双背刺 · 三轮全通过"
        settings = self.path / "settings.json"
        reference = {"folder": pinned.name, "name": name}
        settings.write_text(json.dumps({"endurance_reference": reference}), encoding="utf-8")
        controller = self.make_controller()
        newer = self.path / "route_newer"
        with patch("launch_controller.replay_metadata"):
            controller.select_mode("replay")
            controller.select_reference(newer)
            controller.select_mode("loop10")
            controller.select_reference(self.path / "route_other")
        state = controller.snapshot()
        self.assertEqual(state["reference"], name)
        self.assertEqual(state["referenceId"], pinned.name)
        self.assertTrue(state["referenceLocked"])

        plan = SimpleNamespace(folder=pinned)
        windows = Mock()
        info = windows.current.return_value
        with patch("launch_controller.ReplayPlan.load", return_value=plan) as load, \
             patch("launch_controller.RouteWindows", return_value=windows), \
             patch.object(controller, "start_route_worker") as worker:
            controller.start_route()
        load.assert_called_once_with(pinned)
        worker.assert_called_once_with(windows, info, "loop10", plan)
        with patch("launch_controller.run_journaled") as run:
            controller.run_route(windows, info, "loop10", plan)
        self.assertEqual(run.call_args.args[4:6], ("loop10", 10))
        self.assertEqual(run.call_args.kwargs["reference_name"], name)

        controller.tick()
        controller.select_mode("loop")
        self.assertEqual(controller.snapshot()["reference"], newer.name)
        controller.select_page("materials")
        controller.start_capture()
        self.assertEqual(self.recorder.launch.call_args.args[0], "capture")
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8"))["endurance_reference"], reference)

    def test_ten_rounds_stops_when_the_pinned_reference_is_missing(self):
        (self.path / "settings.json").write_text(
            json.dumps({"endurance_reference": {"folder": "route_missing", "name": "通过录像"}}),
            encoding="utf-8",
        )
        controller = self.make_controller()
        controller.replay_folder = self.path / "route_newer"
        controller.select_mode("loop10")
        with patch("launch_controller.ReplayPlan.load") as load:
            controller.start_route()
        load.assert_not_called()
        self.assertEqual(controller.snapshot()["tone"], "error")
        self.assertIn("route_missing", controller.snapshot()["step"])

    def test_formal_run_counts_saved_screenshots_and_keeps_latest_after_stop(self):
        controller = self.controller
        self.assertEqual(controller.mode, "farm")
        self.assertTrue(controller.snapshot()["referenceLocked"])
        controller.begin("route", "准备长期刷取")
        latest = self.path / "proof_round_000002_pickup_1.png"
        latest.touch()
        controller.notify("route_proof", (self.path / "proof_round_000001_pickup_1.png", False))
        controller.notify("route_proof", (latest, True))
        controller.notify("route_cancelled", None)
        controller.tick()
        state = controller.snapshot()
        self.assertEqual(state["proofCount"], 2)
        self.assertTrue(state["hasProof"])
        self.assertEqual(state["state"], "长期刷取已停止")
        with patch("launch_controller.os.startfile") as open_image:
            controller.open_record("proof")
        open_image.assert_called_once_with(str(latest))
        controller.start_route()
        self.assertEqual(controller.snapshot()["proofCount"], 0)
        self.assertFalse(controller.snapshot()["hasProof"])

    def test_replay_and_trial_start_a_new_proof_count(self):
        screenshot = self.path / "proof_round_000001_pickup_1.png"
        for mode in ("replay", "loop"):
            with self.subTest(mode=mode):
                controller = self.make_controller()
                controller.select_mode(mode)
                controller.notify("route_proof", (screenshot, False))
                controller.tick()
                self.assertEqual(controller.snapshot()["proofCount"], 1)
                controller.start_route()
                self.assertEqual(controller.snapshot()["proofCount"], 0)
                self.assertFalse(controller.snapshot()["hasProof"])

    def test_confirmed_pickup_updates_remaining_once_across_restarts(self):
        settings_path = self.path / "settings.json"
        settings_path.write_text(json.dumps({"material": CONCORD_MATERIAL, "remaining_target": 26}),
                                 encoding="utf-8")
        controller = self.make_controller()
        screenshot = self.path / "proof.png"
        screenshot.touch()
        for confirmed in (False, True, True):
            controller.notify("route_proof", (screenshot, confirmed))
        controller.tick()
        state = controller.snapshot()
        self.assertEqual((state["proofCount"], state["confirmedProofCount"], state["concordRemaining"]), (1, 1, 25))
        self.assertEqual(state["target"], "25")
        updated = self.make_controller()
        updated.record_proof(screenshot, True)
        self.assertEqual(updated.snapshot()["concordRemaining"], 25)
        self.assertEqual(json.loads(settings_path.read_text(encoding="utf-8"))["remaining_target"], 25)

    def test_other_material_target_is_independent_of_concord_progress(self):
        controller = self.controller
        controller.set_target("1")
        controller.select_material("太阳徽章")
        controller.set_target("10")
        for name in ("one.png", "two.png"):
            screenshot = self.path / name
            screenshot.touch()
            controller.record_proof(screenshot, True)
        reloaded = self.make_controller()
        self.assertEqual(reloaded.snapshot()["target"], "10")
        reloaded.select_material(CONCORD_MATERIAL)
        self.assertEqual(reloaded.snapshot()["target"], "0")

    def test_sample_repair_selects_the_affected_material(self):
        controller = self.controller
        controller.add_repair("samples", "dregs")
        repair = controller.snapshot()["repairs"][0]
        self.assertIn("高级设置", repair["instruction"])
        self.assertIn("人心沉淀物", repair["title"])
        WebBridge(controller, None)._dispatch("repair_material", repair["material"])
        self.assertEqual(controller.page, "materials")
        self.assertEqual(controller.material_route, "dregs")

    def test_coin_image_across_restarts(self):
        controller = self.controller
        screenshot = self.path / "snapshot_coin.png"
        screenshot.touch()
        controller.select_coin_reference(screenshot)
        saved = json.loads((self.path / "settings.json").read_text(encoding="utf-8"))
        self.assertNotIn("travel_reference", saved)
        self.assertEqual(saved["coin_reference"], screenshot.name)
        reloaded = self.make_controller().snapshot()
        self.assertNotIn("travel", reloaded)
        self.assertEqual(reloaded["coinReference"], screenshot.name)

    def test_legacy_absolute_reference_paths_still_load(self):
        travel = self.path / "route_out"
        coin = self.path / "coin.png"
        settings = {"travel_reference": {"to_firelink": str(travel)}, "coin_reference": str(coin)}
        (self.path / "settings.json").write_text(json.dumps(settings), encoding="utf-8")

        reloaded = self.make_controller()
        self.assertEqual(reloaded.settings["travel_reference"]["to_firelink"], str(travel))
        self.assertEqual(reloaded.coin_reference, coin)

    def test_retired_shortcuts_do_not_arm_or_capture(self):
        controller = self.controller
        controller.select_page("materials")
        with patch.object(controller, "start_campaign") as start, patch.object(controller, "start_capture") as capture:
            for token in ("Key.f5", "Key.num1", "Key.num2", "verify", "outbound", "inbound"):
                self.recorder.control_queue.put(token)
                controller.tick()
            start.assert_not_called()
            capture.assert_not_called()
        self.assertTrue(controller.idle)


if __name__ == "__main__":
    unittest.main()
