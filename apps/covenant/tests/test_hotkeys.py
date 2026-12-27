"""Exercise real shortcut routing with synthetic Windows packets and temporary files."""

import json
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import Mock, patch

from capture import Recorder, SessionFiles, WindowInfo
from hotkeys import ACTIONS, DEFAULTS, ShortcutState, bindings, key_name, label
from launch_controller import LaunchController
from raw_input import Packet, decode
from web_launcher import WebBridge


def packet(vk, *, up=False, scan=0, extended=False):
    raw = Packet()
    raw.header.kind = 1
    raw.data.keyboard.vk = vk
    raw.data.keyboard.scan = scan
    raw.data.keyboard.flags = int(up) | (int(extended) << 1)
    return decode(raw, 10)


class ShortcutTests(unittest.TestCase):
    def test_chords_are_canonical_and_uniqueness_depends_on_action_scope(self):
        keys = bindings({"stop": "Alt+Ctrl+K", "trial": "Num3", "all": "Num3", "demo": "Num3"})
        self.assertEqual(keys["stop"], "Ctrl+Alt+K")
        self.assertEqual(label("Ctrl+Num6"), "Ctrl+小键盘 6")
        for bad in ({"stop": ""}, {"stop": "Ctrl"}, {"stop": "Alt+F4"}, {"trial": "Ctrl+Alt+Delete"},
                    {"stop": "Ctrl+Ctrl+K"}, {"stop": "Num3"}, {"trial": "F8"}, {"snapshot": "F8"},
                    {"record": ["F1"]}, {"other": "K"}, [], {"concord": "Num5"},
                    {"demo": "Shift+Ctrl+Space", "stop": "Ctrl+Shift+Space"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                bindings(bad)

    def test_all_actions_work_without_keypad_and_start_chords_wait_for_release(self):
        values = {name: "Ctrl+" + chr(65 + i) for i, name in enumerate(ACTIONS)}
        for action, (_, _, page) in ACTIONS.items():
            with self.subTest(action=action):
                state = ShortcutState(values)
                held = set()
                mode = "capture" if action == "snapshot" else "idle"
                def feed(vk, up=False):
                    return state.feed(*packet(vk, up=up), held, page, mode, lambda: True)
                key = ord(values[action][-1])
                self.assertFalse(feed(17).action)
                pressed = feed(key)
                self.assertTrue(pressed.consumed)
                self.assertFalse(feed(key).action)
                self.assertFalse(feed(key, True).action)
                released = feed(17, True)
                if action in ("stop", "snapshot"):
                    self.assertEqual(pressed.action, action)
                    self.assertFalse(released.action)
                else:
                    self.assertFalse(pressed.action)
                    self.assertEqual(released.action, action)
                self.assertFalse(held)

    def test_raw_numpad_enter_arrows_and_modifiers_are_distinct(self):
        self.assertEqual(key_name(packet(13, extended=True)[1]), "NumEnter")
        self.assertEqual(key_name(packet(13)[1]), "Enter")
        self.assertEqual(key_name(packet(40, scan=80, extended=True)[1]), "Down")
        self.assertEqual(key_name(packet(40, scan=80)[1]), "Num2")
        self.assertEqual(key_name(packet(50)[1]), "2")
        self.assertEqual(key_name(packet(98)[1]), "Num2")

    def test_background_change_of_page_and_windows_modifier_cancel_pending_starts(self):
        keys = ShortcutState({"trial": "Ctrl+K", "all": "K"})
        held = set()
        def send(vk, up=False, page="materials", front=True):
            return keys.feed(*packet(vk, up=up), held, page, "idle", lambda: front)
        for target in ({"front": False}, {"page": "home"}):
            send(17)
            self.assertTrue(send(ord("K")).consumed)
            send(17, True)
            self.assertFalse(send(ord("K"), True, **target).action)
        send(91, page="home")
        self.assertFalse(send(ord("K"), page="home").action)
        send(ord("K"), True, page="home")
        send(91, True, page="home")
        self.assertFalse(send(ord("K"), page="home", front=False).action)
        send(ord("K"), True, page="home")
        self.assertEqual(send(ord("K"), page="home").action, "all")

    def test_capture_and_travel_exclude_control_chords_but_preserve_timed_gameplay(self):
        for metadata in ({"material_route_id": "concord"}, {"travel_leg": "outbound"}, {"travel_leg": "inbound"}):
            with self.subTest(meta=metadata), TemporaryDirectory() as root, \
                    patch.object(Recorder, "start_listeners"), patch("capture.WindowsClient") as windows:
                recorder = Recorder(Mock(), "test")
                recorder.shortcuts = ShortcutState({"stop": "Ctrl+K", "snapshot": "Alt+P", "trial": "Shift+W"})
                recorder.thread = Mock(is_alive=lambda: True)
                recorder.target = WindowInfo(1, 2, 0, 0, 1920, 1080)
                recorder.input_start_tick = 10
                recorder.shortcut_page = "materials"
                windows.return_value.foreground_handle.return_value = 1
                session = SessionFiles(Path(root), "capture", recorder.target, metadata, 10)
                self.addCleanup(session.finish, "user_stop", 1, True)
                def key(stamp, vk, up=False):
                    kind, payload = packet(vk, up=up, scan=vk)
                    recorder.raw_event(kind, dict(payload, observed_ns=stamp))
                def move(stamp):
                    recorder.raw_event("mouse_packet", dict(observed_ns=stamp, x=2, y=-2, relative=True, button_flags=0))
                key(11, 16)
                move(12)
                key(13, ord("W"))
                key(14, ord("W"), True)
                key(15, 16, True)
                key(16, 18)
                key(17, ord("P"))
                key(18, ord("P"), True)
                key(19, 18, True)
                self.assertEqual(recorder.control_queue.get_nowait(), "snapshot")
                key(20, 121)  # Replaced F10 is now ordinary input.
                key(21, 121, True)
                self.assertFalse(recorder.stop_event.is_set())
                key(22, ord("W"))
                recorder.raw_event("mouse_packet", dict(observed_ns=23, x=0, y=0, relative=True, button_flags=1))
                key(24, 17)
                move(25)
                # Releasing the previous movement and attack does not turn Ctrl
                # into recorded gameplay while the stop chord is being entered.
                key(26, ord("W"), True)
                recorder.raw_event("mouse_packet", dict(observed_ns=27, x=0, y=0, relative=True, button_flags=2))
                recorder.drain_inputs(session)
                key(28, ord("K"))
                self.assertTrue(recorder.stop_event.is_set())
                recorder.drain_inputs(session, 28)
                session.key_filter.flush(session.append)
                session.finish(recorder.reason, 1, True)
                data = [json.loads(line) for line in (session.path / "inputs.jsonl").read_text().splitlines()]
                self.assertEqual([(row["t_ns"], row.get("vk")) for row in data],
                                 [(1, 16), (2, None), (3, 87), (4, 87), (5, 16), (10, 121), (11, 121),
                                  (12, 87), (13, None), (15, None), (16, 87), (17, None)])
                self.assertEqual(session.counts["key_down"], session.counts["key_up"])
                self.assertEqual(session.counts["mouse_down"], session.counts["mouse_up"])
                self.assertNotIn("shortcut", session.counts)

    def test_stop_is_immediate_even_with_modifiers_and_out_of_focus(self):
        for mode in ("route", "capture", "idle"):
            with self.subTest(mode=mode):
                state = ShortcutState({"stop": "Ctrl+K"})
                held = set()
                def feed(vk):
                    return state.feed(*packet(vk), held, "materials", mode, lambda: False)
                self.assertFalse(feed(121).action)
                feed(16)
                feed(17)
                self.assertEqual(feed(ord("K")).action, "stop")
                self.assertFalse(feed(ord("K")).action)


class ShortcutIntegrationTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.base = Path(root.name)
        self.settings = self.base / "settings.json"
        self.recorder = Mock(busy=False, route_stop=None, hotkeys_down=set(), control_queue=Queue())
        self.recorder.windows.current.return_value = object()
        for name, value in (("BASE", self.base), ("DATA", self.base / "data"),
                            ("Recorder", Mock(return_value=self.recorder)), ("latest_replay", lambda: None)):
            self.enterContext(patch("launch_controller." + name, value))
        self.controller = LaunchController("test")
        self.bridge = WebBridge(self.controller, None)

    def press(self, vk):
        Recorder.raw_event(self.recorder, *packet(vk))
        Recorder.raw_event(self.recorder, *packet(vk, up=True))
        self.controller.tick()

    def test_editor_suspends_launches_and_rollback_keeps_old_keys(self):
        controller = self.controller
        controller.add_repair("battle_missing", "concord")
        self.bridge._dispatch("hotkeys_open", None)
        with patch.object(controller, "start_campaign") as start:
            self.press(99)
            start.assert_not_called()
        self.bridge._dispatch("hotkeys_save", {"stop": "F2"})
        self.assertIn("未保存", controller.hotkey_error)
        self.bridge._dispatch("hotkeys_save", dict(DEFAULTS, stop="F8"))
        self.assertIn("重复", controller.hotkey_error)
        keys = dict(DEFAULTS, all="W", trial="F3", record="F4", stop="F2", demo="Alt+M")
        with patch("launch_controller.atomic_json", side_effect=OSError("只读")):
            self.bridge._dispatch("hotkeys_save", keys)
        self.assertEqual(controller.keys["stop"], "F10")
        self.assertIn("只读", controller.hotkey_error)
        self.assertFalse(self.settings.exists())
        controller.settings["concord_receipts"] = ["preserved"]
        self.bridge._dispatch("hotkeys_save", keys)
        self.assertTrue(controller.idle)
        self.assertIn("F4", controller.repairs[0]["instruction"])
        self.assertNotIn("F8", controller.repairs[0]["instruction"])
        self.assertEqual(controller.snapshot()["farmAllKey"], "W")
        self.assertEqual(LaunchController("test").snapshot()["bindings"], keys)
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8"))["concord_receipts"], ["preserved"])
        self.bridge._dispatch("hotkeys_open", None)
        self.bridge._dispatch("hotkeys_cancel", None)
        self.assertEqual(controller.keys["stop"], "F2")
        self.bridge._dispatch("hotkeys_open", None)
        self.bridge._dispatch("hotkeys_save", dict(DEFAULTS))
        self.assertEqual(LaunchController("test").keys["stop"], "F10")

    def test_corrupt_shortcuts_fall_back_without_rewriting_settings(self):
        original = '{"hotkeys":{"stop":"F8"},"remaining_target":17}'
        self.settings.write_text(original)
        retry = LaunchController("test")
        self.assertEqual(retry.keys["stop"], "F10")
        self.assertIn("回退", retry.state)
        self.assertEqual(self.settings.read_text(), original)

    def test_new_stop_key_interrupts_worker_and_last_second_shutdown_without_foreground(self):
        controller = self.controller
        controller.open_hotkeys()
        controller.save_hotkeys(dict(DEFAULTS, stop="F9", all="F10"))
        self.recorder.windows.current.return_value = None
        with patch("launch_controller.subprocess.run") as shutdown:
            for mode in ("material_trial", "campaign", "campaign_demo", "campaign_verify", "environment"):
                with self.subTest(mode=mode):
                    controller.task = "environment" if mode == "environment" else "route"
                    self.recorder.route_stop = Event()
                    self.press(121)
                    self.assertFalse(self.recorder.route_stop.is_set())
                    self.press(120)
                    self.assertTrue(self.recorder.route_stop.is_set())
            self.recorder.route_stop = None
            controller.task = None
            controller.material_arm = ("concord", self.base, time.monotonic() + 10)
            self.press(120)
            self.assertIsNone(controller.material_arm)
            controller.settings["auto_shutdown"] = True
            controller.schedule_shutdown("auto_shutdown")
            self.press(121)
            self.assertIsNotNone(controller.shutdown_at)
            controller.shutdown_at = time.monotonic() - .05
            self.press(120)
            self.assertIsNone(controller.shutdown_at)
            shutdown.assert_not_called()
