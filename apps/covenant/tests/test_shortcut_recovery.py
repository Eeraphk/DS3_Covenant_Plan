"""Only synthetic keyboard packets and mocked key states. No system-wide hooks."""

from unittest import TestCase
from unittest.mock import Mock, patch

from capture import Recorder, WindowsClient
from hotkeys import ShortcutState
from tests.test_hotkeys import packet


class ShortcutRecoveryTests(TestCase):
    def setUp(self):
        self.reader = Mock(return_value=set())
        self.state = ShortcutState()
        self.held = set()

    def send(self, vk, ms=1000, *, up=False, scan=0, extended=False, front=True,
             mode="idle", page="demo", age=0):
        kind, fields = packet(vk, up=up, scan=scan, extended=extended)
        fields.update(observed_ns=ms * 1_000_000, queue_age_ms=age)
        return self.state.feed(kind, fields, self.held, page, mode, lambda: front,
                               read_modifiers=self.reader)

    def test_idle_recovery_is_scoped_to_physical_key_and_current_page(self):
        for modifier in (16, 17, 18, 91, 92):
            for page, vk, action in (("demo", 99, "demo"), ("home", 99, "all"),
                                     ("home", 105, "dregs"), ("materials", 117, "trial"),
                                     ("materials", 119, "record"), ("demo", 34, "demo")):
                with self.subTest(modifier=modifier, page=page, vk=vk):
                    self.send(modifier, 5, mode="route", front=False)
                    hit = self.send(vk, page=page, scan=81)
                    self.assertEqual(hit.action, action)
                    self.assertTrue(hit.notice)
                    self.assertFalse(self.send(vk, page=page, scan=81).action)
                    self.send(vk, up=True, page=page, scan=81)
                    self.assertFalse(self.state.modifiers)
                    self.assertFalse(self.held)

    def test_no_reconciliation_in_background_during_work_or_for_unbound_keys(self):
        self.send(17, 0)
        for vk, options in ((99, {"front": False}), (99, {"page": "materials"}),
                            (99, {"mode": "capture"}), (99, {"mode": "route"}),
                            (51, {}), (34, {"extended": True, "scan": 81})):
            self.assertFalse(self.send(vk, **options).action)
            self.send(vk, up=True, **options)
        self.assertEqual(self.send(121, mode="route", front=False).action, "stop")
        self.reader.assert_not_called()

    def test_live_modifiers_never_silently_turn_into_unmodified_start(self):
        self.send(17, 0)
        for value in ({"Ctrl"}, None, {"Win"}, {"Ctrl", "Alt"}):
            self.reader.return_value = value
            self.assertFalse(self.send(99).action)
            self.send(99, up=True)
            self.send(17, 0)

    def test_quick_combo_or_backlogged_packet_cannot_trigger_plain_key(self):
        self.send(17, 950)
        self.assertFalse(self.send(99).action)
        self.send(99, up=True)
        self.assertFalse(self.send(99, 2000, age=55).action)
        self.send(99, up=True)
        self.assertEqual(self.send(99, 3000).action, "demo")

    def test_true_combo_waits_for_release_and_stale_combo_cannot_start_another_job(self):
        self.state = ShortcutState({"concord": "Ctrl+Num3"})
        self.send(17, 0)
        self.reader.return_value = {"Ctrl"}
        self.assertFalse(self.send(99, page="home").action)
        self.assertFalse(self.send(99, up=True, page="home").action)
        self.assertEqual(self.send(17, up=True, page="home").action, "concord")
        self.send(17, 0)
        self.reader.return_value = set()
        self.assertFalse(self.send(99, page="home").action)
        self.assertFalse(self.send(99, up=True, page="home").action)
        self.assertFalse(self.send(17, up=True, page="home").action)
        self.assertEqual(self.send(99, page="home").action, "all")

    def test_fast_release_or_inaccessible_desktop_does_not_confirm_snapshot(self):
        client = WindowsClient.__new__(WindowsClient)
        client.u = Mock()
        for pressed in (set(), {17}, {99}, {99, 16, 17, 18, 92}):
            client.u.GetAsyncKeyState.side_effect = lambda code: -32768 if code in pressed else 1
            expected = None if 99 not in pressed else set() if len(pressed) == 1 else {"Ctrl","Shift","Alt","Win"}
            self.assertEqual(client.shortcut_modifiers(99), expected)
        client.u.GetAsyncKeyState.side_effect = [-32768, 0, 0, 0, 0, 0, 0]
        self.assertIsNone(client.shortcut_modifiers(99))

    def test_lost_win_and_ctrl_releases_still_protect_a_registered_chord(self):
        self.state = ShortcutState({"concord": "Ctrl+Num3"})
        self.send(91, 0)
        self.send(17, 20)
        hit = self.send(99, page="home")
        self.assertTrue(hit.notice)
        self.assertFalse(hit.action)
        self.assertFalse(self.send(99, page="home").action)
        self.send(99, up=True, page="home")
        self.assertEqual(self.send(99, page="home").action, "all")

    def test_ctrl_lost_on_focus_change_uses_the_existing_demo_queue_once(self):
        with patch.object(Recorder, "start_listeners"), patch("capture.WindowsClient") as windows:
            notice = Mock()
            recorder = Recorder(notice, "test")
            recorder.shortcut_page = "demo"
            windows.return_value.shortcut_modifiers.return_value = set()
            for vk, scan, time in ((17, 29, 0), (99, 81, 1), (99, 81, 2)):
                kind, fields = packet(vk, scan=scan)
                recorder.raw_event(kind, dict(fields, observed_ns=time * 10**9))
            self.assertEqual(recorder.control_queue.get_nowait(), "demo")
            self.assertTrue(recorder.control_queue.empty())
            self.assertTrue(recorder.input_queue.empty())
            self.assertIn("Ctrl", notice.call_args.args[1])
            windows.return_value.shortcut_modifiers.assert_called_once_with(99)
