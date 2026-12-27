"""Local-only checks for inventory previews and editable farming goals."""

from io import BytesIO
import json
from pathlib import Path
from queue import Queue
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from atlas_launch import PREVIEW_LIMIT, REWARD_COUNTS, StockPreview, parse_preview
from concord_route import RecoverableRouteStop, RouteStop
from farm_campaign import ManagedRoute
from farm_evidence import RoundEvidence
from farm_progress import ACHIEVEMENT_GOALS, MAX_COUNT, FarmProgress
from launch_controller import LaunchController
from raw_input import FARM_ALL_EVENT, START_EVENT
from web_launcher import WebBridge


def report():
    players = [{"slot": n, "label": f"{n:02d}  测试 · Lv.50", "rows": {
        key: {"bag": 3 * n, "box": 2, "done": 0, "total": count, "needed": ACHIEVEMENT_GOALS[key]}
        for key, count in REWARD_COUNTS.items()
    }} for n in (1, 3)]
    players[0]["rows"]["sunlight"].update(done=1, needed=10)
    players[1]["rows"]["concord"].update(bag=None, box=None, needed=None)
    return {"version": 1, "saved": "2026-12-12 13:12:00", "players": players}


def encoded(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def rows():
    return {key: {"bag": 4, "box": 5, "offered": 1, "target": goal}
            for key, goal in ACHIEVEMENT_GOALS.items()}


class ReportTests(unittest.TestCase):
    def test_success_including_unknown_and_partial_tier(self):
        data = report()
        self.assertEqual(parse_preview(encoded(data)), data)

    def test_invalid_data_never_becomes_inventory(self):
        for raw in (b"", b"{}", b"[]", b"\xff", b"x" * (PREVIEW_LIMIT + 1),
                    b'{"version":1,' + encoded(report())[1:], encoded(report())[:-1]):
            with self.subTest(raw=raw[:24]), self.assertRaises(ValueError):
                parse_preview(raw)
        for field, val in (("version", True), ("players", []), ("saved", None), ("saved", "2026-02-30 01:01:01"),
                           ("path", "C:\\save.sl2"), ("players", [report()["players"][0]] * 11)):
            data = {**report(), field: val}
            with self.subTest(field=field), self.assertRaises(ValueError):
                parse_preview(encoded(data))
        for field, val in (("slot", 3), ("slot", True), ("slot", 0), ("label", "\n"), ("label", ""), ("rows", {})):
            data = report()
            data["players"][0][field] = val
            with self.subTest(field=field), self.assertRaises(ValueError):
                parse_preview(encoded(data))
        for field, val in (("bag", 0.5), ("bag", -1), ("bag", MAX_COUNT + 1), ("box", None), ("done", True),
                           ("total", 3), ("done", 7), ("needed", 9999), ("needed", 0), ("offered", 0)):
            data = report()
            data["players"][0]["rows"]["sunlight"][field] = val
            with self.subTest(field=field), self.assertRaises(ValueError):
                parse_preview(encoded(data))

    def test_pipe_scope_cancel_and_failure(self):
        for code, data, error in ((0, encoded(report()), False), (3, b"", False), (2, b"", True),
                                  (0, b"{", True), (0, b"x" * (PREVIEW_LIMIT + 1), True)):
            child = Mock(stdin=BytesIO(), stdout=BytesIO(data))
            child.wait.return_value = code
            with patch("atlas_launch._executable", return_value=Path("全收集图鉴.exe")), \
                    patch("atlas_launch.subprocess.Popen", return_value=child) as start:
                preview = StockPreview(Path("."))
                self.assertTrue(preview.finished.wait(2))
                preview.close()
                self.assertEqual(start.call_args.args[0], ["全收集图鉴.exe", "--supplies"])
                self.assertEqual(start.call_args.kwargs["stdin"], subprocess.PIPE)
                self.assertEqual(start.call_args.kwargs["stdout"], subprocess.PIPE)
                self.assertTrue(child.stdin.closed and child.stdout.closed)
                self.assertEqual(bool(preview.error), error)
                self.assertEqual(preview.report, report() if code == 0 and not error else None)


class GoalTests(unittest.TestCase):
    def setUp(self):
        self.file = Path(self.enterContext(TemporaryDirectory())) / "test-ledger.json"
        self.progress = FarmProgress(self.file)

    def test_custom_goal_above_thirty_and_zero_persist_without_losing_receipts(self):
        data = rows()
        data["concord"]["target"] = 120
        data["sunlight"]["target"] = 0
        self.progress.edit(data)
        self.progress.begin("concord", "pickup")
        self.assertEqual(self.progress.commit("pickup", units=2, kills=3, drops=1), 108)
        again = FarmProgress(self.file)
        saved = again.snapshot()[0]
        self.assertEqual((saved[0]["goal"], saved[0]["remaining"], saved[0]["preset"]), (120, 108, 30))
        self.assertEqual((saved[1]["goal"], saved[1]["remaining"]), (0, 0))
        data["concord"].update(bag=15, box=45, offered=10, target=MAX_COUNT)
        again.edit(data)
        self.assertEqual(again.commit("pickup", units=2, kills=3, drops=1), MAX_COUNT - 70)
        self.assertEqual(again.snapshot()[0][0]["kills"], 3)
        self.assertEqual(again.snapshot()[0][0]["drops"], 1)

    def test_old_file_defaults_do_not_mutate_until_user_edits(self):
        data = rows()
        for r in data.values():
            del r["box"], r["target"]
            r.update(goal=99, drops=2, kills=30)
        old = encoded(dict(version=1, materials=data, pending=None, receipts={}))
        self.file.write_bytes(old)
        p = FarmProgress(self.file)
        self.assertEqual(p.snapshot()[0][0]["remaining"], 25)
        self.assertEqual(self.file.read_bytes(), old)

    def test_invalid_fields_do_not_overwrite_good_counts(self):
        self.progress.edit(rows())
        before = self.file.read_bytes()
        for field in ("bag", "box", "offered", "target"):
            for invalid in (True, -1, MAX_COUNT + 1, "1", None, 1.2):
                data = rows()
                data["dregs"][field] = invalid
                with self.subTest(field=field, val=invalid), self.assertRaises(RouteStop):
                    self.progress.edit(data)
                self.assertEqual(self.file.read_bytes(), before)

    def test_unlimited_with_unknown_start_preserves_stats_and_keeps_targets_unconfirmed(self):
        with self.assertRaises(RouteStop):
            self.progress.begin("sunlight", "round1")
        self.progress.begin("sunlight", "round1", unlimited=True)
        self.assertIsNone(self.progress.commit("round1", units=5, kills=6, drops=5))
        reopened = FarmProgress(self.file)
        sunlight = reopened.snapshot()[0][1]
        self.assertEqual((sunlight["bag"], sunlight["offered"], sunlight["remaining"]), (None, None, None))
        self.assertEqual((sunlight["kills"], sunlight["drops"]), (6, 5))
        with self.assertRaises(RouteStop):
            reopened.begin("sunlight", "round2")
        reopened.edit(rows())
        self.assertEqual(reopened.snapshot()[0][1]["remaining"], 20)
        self.assertEqual(reopened.snapshot()[0][1]["kills"], 6)

    def test_unlimited_continues_past_target_but_keeps_zero_kill_guard(self):
        data = rows()
        data["sunlight"]["target"] = 10
        self.progress.edit(data)
        job = SimpleNamespace(unlimited=True, progress=self.progress)
        reader = Mock()
        reader.review.return_value = RoundEvidence(1, 1, 1, 1, False, ())
        handler = ManagedRoute("sunlight", Mock(), job, Mock(), Mock(), Mock(), reader)
        for n in range(2):
            path = self.file.parent / f"drop{n}"
            handler.begin(path)
            self.assertFalse(handler.finish(path, Mock(), True))
        self.assertEqual(handler.remaining, 0)
        job.unlimited = False
        path = self.file.parent / "normal"
        handler.begin(path)
        self.assertTrue(handler.finish(path, Mock(), True))
        job.unlimited = True
        reader.review.return_value = RoundEvidence(0, 0, 0, 0, False, ())
        for n in range(3):
            path = self.file.parent / f"empty{n}"
            handler.begin(path)
            if n != 2:
                self.assertFalse(handler.finish(path, Mock(), True))
            else:
                with self.assertRaises(RecoverableRouteStop):
                    handler.finish(path, Mock(), True)


class InventoryControllerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.recorder = Mock(busy=False, control_queue=Queue())
        with patch("launch_controller.Recorder", return_value=self.recorder), \
                patch("launch_controller.BASE", self.root), patch("launch_controller.DATA", self.root), \
                patch("launch_controller.latest_replay", return_value=None):
            self.c = LaunchController("test")
        self.bridge = WebBridge(self.c, None)
        self.start = self.enterContext(patch("launch_controller.StockPreview"))
        self.picker = self.start.return_value
        self.picker.finished.is_set.return_value = False
        self.picker.report = report()
        self.picker.error = None
        self.ledger = self.c.farm_progress.path

    def test_incoming_preview_is_draft_only_and_protects_current_task(self):
        data = report()
        data["players"] = data["players"][:1]
        for task in ("capture", "route", "environment"):
            self.c.task = task
            self.assertEqual(self.c.accept_atlas(data, "sunlight"), 3)
            self.assertEqual(self.c.task, task)
        self.c.task = None
        self.assertEqual(self.c.accept_atlas(None, ""), 2)
        self.assertIsNone(self.c.task)
        self.assertEqual(self.c.accept_atlas(data, "sunlight"), 2)
        draft = self.c.snapshot()["inventory"]
        self.assertEqual(draft["focus"], "sunlight")
        self.assertEqual(draft["preview"], data)
        self.assertEqual(self.c.accept_atlas(report(), "dregs"), 5)
        self.assertEqual(self.c.snapshot()["inventory"], draft)
        self.start.assert_not_called()
        self.assertFalse(self.ledger.exists())
        self.c.cancel_counts()
        self.assertTrue(self.c.idle)
        self.assertFalse(self.ledger.exists())

    def test_local_message_rejects_multiple_characters_commands_and_expired_request(self):
        from atlas_inbox import AtlasInbox, parse_handoff, SIZE
        import mmap
        import struct
        from uuid import uuid4
        data = report()
        one = {**data, "players": data["players"][1:]}
        for raw in (b"x\n" + encoded(one), b"show\0", b"run", b"\n" + encoded(data), b"sunlight\n{}"):
            with self.assertRaises(ValueError):
                parse_handoff(raw)
        name = "Local\\AtlasTest." + uuid4().hex
        inbox = AtlasInbox(name)
        self.addCleanup(inbox.close)
        key = uuid4().bytes
        inbox.box[8:24] = key
        inbox.box[4] = 1
        inbox.poll(self.c, Mock())
        self.assertTrue(self.c.idle)
        with mmap.mmap(-1, SIZE, tagname=name + "." + key.hex()) as packet:
            raw = b"tongue\n" + encoded(one)
            packet[8:8 + len(raw)] = raw
            struct.pack_into("<II", packet, 0, 1, len(raw))
            inbox.box[4] = 1
            with patch.object(inbox, "_raise_window") as raised:
                inbox.poll(self.c, Mock())
                raised.assert_called_once()
            self.assertEqual(self.c.inventory_preview, one)
            self.assertEqual(self.c.inventory_focus, "tongue")
            self.assertEqual(packet[0], 2)
            self.assertFalse(any(packet[8:]))
        self.assertFalse(self.ledger.exists())

    def open_preview(self):
        self.bridge._dispatch("counts_open", None)
        self.bridge._dispatch("inventory_preview", None)
        self.assertTrue(self.c.snapshot()["inventory"]["busy"])
        self.picker.finished.is_set.return_value = True
        self.c.tick()
        inventory = self.c.snapshot()["inventory"]
        self.assertFalse(inventory["busy"])
        return dict(rows=rows(), session=inventory["session"], revision=inventory["revision"], slot=1, confirm=True)

    def test_manual_only_no_launch_on_open_or_during_task(self):
        for task in ("capture", "route", "environment"):
            self.c.task = task
            self.bridge._dispatch("counts_open", None)
            self.assertEqual(self.c.task, task)
            self.bridge._dispatch("inventory_preview", None)
        self.c.task = None
        self.bridge._dispatch("inventory_preview", None)
        self.bridge._dispatch("counts_open", None)
        self.bridge._dispatch("inventory_preview", {"path": "bad"})
        self.start.assert_not_called()
        self.bridge._dispatch("inventory_preview", None)
        self.bridge._dispatch("inventory_preview", None)
        self.start.assert_called_once()
        with patch.object(self.c, "start_campaign") as start, \
                patch.object(self.c, "start_capture") as capture:
            for event in (START_EVENT, FARM_ALL_EVENT, "Key.f8"):
                self.recorder.control_queue.put(event)
            self.c.tick()
            start.assert_not_called()
            capture.assert_not_called()
        self.bridge._dispatch("farm_counts", dict(rows=rows(), session=1, revision=0))
        self.assertFalse(self.ledger.exists())
        self.bridge._dispatch("counts_cancel", None)
        self.picker.close.assert_called_once()
        self.assertTrue(self.c.idle)

    def test_discard_stale_or_unconfirmed_preview_then_keep_manual_overrides(self):
        payload = self.open_preview()
        self.assertFalse(self.ledger.exists())
        for bad in (dict(confirm=False), dict(slot=2), dict(slot=True), dict(session=0),
                    dict(session=True), dict(revision=True), dict(revision=0), dict(rows={})):
            self.bridge._dispatch("farm_counts", {**payload, **bad})
            self.assertFalse(self.ledger.exists())
            self.assertTrue(self.c.inventory_error)
        self.bridge._dispatch("inventory_preview", None)
        self.c.tick()
        self.bridge._dispatch("farm_counts", payload)
        self.assertFalse(self.ledger.exists())
        payload["revision"] = self.c.inventory_revision
        payload["rows"]["sunlight"].update(bag=7, box=16, offered=14, target=100)
        self.bridge._dispatch("farm_counts", payload)
        self.assertTrue(self.c.idle)
        self.assertIsNone(self.c.snapshot()["inventory"])
        self.assertEqual(FarmProgress(self.ledger).snapshot()[0][1]["remaining"], 63)
        before = self.ledger.read_bytes()
        self.assertNotIn("测试".encode(), before)
        self.assertNotIn(b"players", before)
        payload["rows"]["sunlight"].update(target=0)
        self.bridge._dispatch("farm_counts", payload)
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_cancel_discards_all_and_ignores_late_response(self):
        self.c.farm_progress.edit(rows())
        original = self.ledger.read_bytes()
        payload = self.open_preview()
        self.bridge._dispatch("counts_cancel", None)
        self.assertIsNone(self.c.snapshot()["inventory"])
        self.bridge._dispatch("counts_open", None)
        self.assertIsNone(self.c.inventory_preview)
        self.bridge._dispatch("farm_counts", payload)
        self.assertEqual(original, self.ledger.read_bytes())
        self.c.close()
        self.assertIsNone(self.c.inventory_preview)

    def test_pending_receipt_needs_explicit_reconciliation(self):
        self.c.farm_progress.edit(rows())
        self.c.farm_progress.begin("sunlight", "old/round1")
        before = self.ledger.read_bytes()
        payload = self.open_preview()
        self.bridge._dispatch("farm_counts", payload)
        self.assertEqual(before, self.ledger.read_bytes())
        self.assertIn("中断", self.c.inventory_error)
        self.bridge._dispatch("farm_counts", {**payload, "reconcile": True})
        progress = FarmProgress(self.ledger)
        self.assertIsNone(progress.snapshot()[1])
        self.assertTrue(progress.data["receipts"]["old/round1"]["reconciled"])

    def test_picker_error_cancel_and_disk_error_preserve_previous_state(self):
        self.c.farm_progress.edit(rows())
        before = self.ledger.read_bytes()
        self.picker.report = None
        self.picker.error = "读取失败"
        payload = self.open_preview()
        self.assertEqual(self.c.inventory_error, "读取失败")
        self.assertIsNone(self.c.inventory_preview)
        self.picker.report = report()
        self.picker.error = None
        self.c.request_inventory()
        self.c.tick()
        payload["revision"] = self.c.inventory_revision
        self.picker.report = None
        self.c.request_inventory()
        self.c.tick()
        self.assertIn("上次预览", self.c.inventory_error)
        self.assertIsNotNone(self.c.inventory_preview)
        with patch("farm_progress.atomic_json", side_effect=OSError("磁盘空间不足")):
            self.bridge._dispatch("farm_counts", payload)
        self.assertEqual(self.c.task, "counts")
        self.assertIn("空间不足", self.c.inventory_error)
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_missing_tool_still_allows_manual_entries(self):
        self.start.side_effect = FileNotFoundError("未安装")
        self.c.open_counts()
        self.c.request_inventory()
        inventory = self.c.snapshot()["inventory"]
        self.assertEqual(inventory["error"], "未安装")
        self.assertFalse(inventory["busy"])
        self.bridge._dispatch("farm_counts", dict(rows=rows(), session=inventory["session"],
                                                  revision=inventory["revision"]))
        self.assertEqual(self.c.farm_progress.snapshot()[0][0]["remaining"], 20)

    def test_mode_applies_to_single_farming_only_and_is_locked_while_busy(self):
        for key in ACHIEVEMENT_GOALS:
            sample = self.c.sample_path(key)
            sample.mkdir(parents=True)
            for name in ("name.png", "icon.png", "kill-0.png"):
                (sample / name).touch()
        self.enterContext(patch.object(self.c, "has_material_reference", return_value=True))
        self.enterContext(patch.object(self.c, "material_entry", return_value={"status": "passed"}))
        self.enterContext(patch.object(self.c, "material_path", return_value=self.root))
        self.enterContext(patch.object(self.c, "material_travel_folders",
                                      return_value={"outbound": self.root, "inbound": self.root}))
        self.bridge._dispatch("unlimited_single", "true")
        self.assertFalse(self.c.unlimited_single)
        self.assertIsNone(self.c._prepare_campaign("sunlight", verify=False))
        self.bridge._dispatch("unlimited_single", True)
        self.assertTrue(self.c._prepare_campaign("sunlight", verify=False).unlimited)
        self.assertIsNone(self.c._prepare_campaign(None, verify=False))
        data = rows()
        data["sunlight"].update(target=0)
        self.c.farm_progress.edit(data)
        job = self.c._prepare_campaign(None, verify=False)
        self.assertFalse(job.unlimited)
        self.assertNotIn("sunlight", [r.key for r in job.routes])
        self.assertFalse(self.c._prepare_campaign(("sunlight",), demo=True, verify=False).unlimited)
        self.assertIsNone(self.c._prepare_campaign("sunlight", verify=True))
        self.c.arm_campaign("sunlight")
        self.assertTrue(self.c.campaign_arm[0].unlimited)
        self.c.set_unlimited_single(False)
        self.assertTrue(self.c.unlimited_single)
        self.recorder.control_queue.put("Key.f10")
        self.c.tick()
        self.assertIsNone(self.c.campaign_arm)
        self.c.set_unlimited_single(False)
        self.assertIsNone(self.c._prepare_campaign("sunlight", verify=False))

    def test_unlimited_never_arms_shutdown_even_when_all_targets_met(self):
        self.c.settings["auto_shutdown"] = True
        data = rows()
        for row in data.values():
            row.update(target=0)
        self.c.farm_progress.edit(data)
        self.c.running_unlimited = True
        self.c.route_mode = "campaign"
        self.c.task = "route"
        self.recorder.route_stop = None
        self.c.finish_route(None)
        self.assertIsNone(self.c.shutdown_at)
        self.assertFalse(self.c.running_unlimited)
        self.assertIn("不限数量", self.c.step)
