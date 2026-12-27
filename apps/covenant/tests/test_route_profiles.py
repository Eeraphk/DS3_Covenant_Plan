"""Default, custom and unapproved routes must stay separate across restarts."""

import json
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from battle_recording import BATTLE_FRAMES
from capture import atomic_json
from launch_controller import LaunchController
from material_routes import ROUTE_MATERIALS
from route_profiles import PARTS, discover_defaults, profile_for, timeline_id
from web_launcher import WebBridge


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.data = self.base / "data"
        self.recorder = Mock(busy=False, control_queue=Queue())
        self.defaults = {k: {part: self.folder(k + "_" + part) for part in PARTS} for k in ROUTE_MATERIALS}
        for name, value in (("BASE", self.base), ("DATA", self.data),
                            ("Recorder", Mock(return_value=self.recorder)), ("latest_replay", lambda: None),
                            ("discover_defaults", Mock(return_value=self.defaults))):
            self.enterContext(patch("launch_controller." + name, value))
        self.c = LaunchController("test", True)
        self.key = "concord"
        self.own = self.folder("personal")
        self.attempt = self.data / "attempt"
        self.attempt.mkdir()
        (self.attempt / "run.jsonl").touch()

    def folder(self, name):
        path = self.data / ("route_" + name)
        path.mkdir(parents=True)
        for filename in ("route.avi", "meta.json", "inputs.jsonl", "frames.jsonl"):
            (path / filename).touch()
        return path.relative_to(self.base).as_posix()

    def restart(self):
        self.c = LaunchController("test", True)

    def edit(self, action, **options):
        WebBridge(self.c, None)._dispatch("route_edit", {"id": self.key, "action": action, **options})

    def row(self):
        return next(row for row in self.c.snapshot()["materialRoutes"] if row["id"] == self.key)

    def candidate(self, name=None):
        with patch("launch_controller.prepare_reference"):
            self.c.select_material_reference(self.base / (name or self.own))
        self.assertTrue(self.row()["draft"])
        self.assertTrue(self.row()["autoLoadout"])

    def trial(self, error=None, cancelled=False):
        ref = self.c.material_entry(self.key)["reference"]
        self.c.active_material_trial = self.key, self.base / ref
        self.c.path = self.attempt
        self.c.finish_material_trial(error, cancelled)

    def check_active(self, name, *, auto=True):
        self.assertEqual(self.c.material_entry(self.key, active_only=True)["reference"], name)
        demo = self.c._prepare_campaign((self.key,), verify=False, demo=True)
        self.assertEqual(demo.routes[0].battle, self.base / name)
        self.assertEqual(demo.routes[0].auto_loadout, auto)
        self.assertIn(self.key, self.c.snapshot()["demoSelection"])

    def test_trial_cancel_reject_and_discard_never_replace_a_usable_route(self):
        default = self.defaults[self.key]["battle"]
        self.check_active(default)
        self.candidate()
        self.edit("auto", enabled=False)
        self.trial(cancelled=True)
        self.restart()
        self.assertFalse(self.row()["autoLoadout"])
        self.assertTrue(self.row()["activeAuto"])
        self.assertEqual(self.row()["status"], "failed")
        self.check_active(default)
        self.trial(error="路线偏移")
        self.check_active(default)
        self.trial()
        self.assertEqual(self.row()["status"], "pending")
        self.c.confirm_material_trial(False)
        self.restart()
        self.check_active(default)
        self.edit("discard")
        self.assertFalse(self.row()["draft"])
        self.assertTrue((self.base / self.own / "route.avi").exists())
        self.assertEqual(self.row()["active"], "default")
        self.assertFalse(self.row()["hasCustom"])

    def test_review_is_independent_of_diagnostics_and_requires_battle_source(self):
        self.candidate()
        self.trial()
        self.assertNotIn("hasVideo", self.row())
        self.assertTrue(self.row()["hasAttempt"])
        (self.attempt / "run.jsonl").unlink()
        # Diagnostics can expire while the parent folder still exists.
        self.restart()
        self.assertFalse(self.row()["hasAttempt"])
        self.c.confirm_material_trial(True)
        self.check_active(self.own)

    def test_trial_log_and_draft_preserve_check_until_route_changes(self):
        report = self.c.environment_check = {"running": False, "rows": [], "selected": [self.key]}
        self.trial()
        self.assertIs(self.c.environment_check, report)
        self.candidate()
        self.trial()
        self.assertIs(self.c.environment_check, report)
        self.c.confirm_material_trial(True)
        self.assertIsNone(self.c.environment_check)

    def test_trial_on_another_material_does_not_invalidate_selected_report(self):
        report = self.c.environment_check = {"running": False, "rows": [], "selected": ["dregs"]}
        self.candidate()
        self.trial()
        self.c.confirm_material_trial(True)
        self.assertIs(self.c.environment_check, report)

    def test_failed_retest_links_latest_log_without_replacing_approved_route(self):
        default = self.defaults[self.key]["battle"]
        self.trial(error="起点偏离")
        self.check_active(default)
        self.assertEqual(self.row()["status"], "passed")
        self.assertTrue(self.row()["hasAttempt"])
        self.assertIn("起点偏离", self.row()["detail"])

    def test_missing_battle_does_not_replace_default(self):
        self.candidate()
        self.trial()
        (self.base / self.own / "route.avi").unlink()
        self.c.confirm_material_trial(True)
        self.assertEqual(self.c.snapshot()["tone"], "error")
        self.check_active(self.defaults[self.key]["battle"])

    def wrong_bonfire(self, approved=True):
        self.key = "tongue"
        self.c.select_material_route(self.key)
        self.enterContext(patch("launch_controller.recorded_bonfire", return_value="swordgrass"))
        self.candidate()
        self.trial()
        if approved:
            self.c.confirm_material_trial(True)
        self.restart()
        self.assertEqual(self.row()["mismatch"], "swordgrass")
        return {"action": "rebind", "id": "tongue", "target": "swordgrass",
                "reference": self.row()["reference"]}

    def test_confirmed_wrong_bonfire_moves_both_consumers_and_keeps_recording(self):
        command = self.wrong_bonfire()
        self.check_active(self.own)
        self.c.environment_check = {"selected": ["tongue"]}
        with patch("launch_controller.atomic_json", wraps=atomic_json) as save:
            WebBridge(self.c, None)._dispatch("route_edit", command)
            save.assert_called_once()
        self.assertIsNone(self.c.environment_check)
        self.restart()
        self.assertEqual(self.c.material_route, "swordgrass")
        self.assertTrue((self.base / self.own / "route.avi").exists())
        self.c.unlimited_single = True
        for k, expected in (("tongue", self.defaults["tongue"]["battle"]), ("swordgrass", self.own)):
            self.key = k
            samples = self.c.sample_path(k)
            samples.mkdir(parents=True, exist_ok=True)
            for name in ("icon.png", "name.png"):
                (samples / name).touch()
            self.check_active(expected)
            self.assertFalse(self.row()["mismatch"])
            self.assertEqual(self.c._prepare_campaign(k, verify=False).routes[0].battle, self.base / expected)
            self.assertEqual(self.c.settings["material_routes"][k]["reference"], expected)

    def test_rebinding_unapproved_draft_does_not_approve_or_replace_it(self):
        command = self.wrong_bonfire(approved=False)
        self.c.edit_route(command)
        self.key = "swordgrass"
        self.assertEqual(self.row()["status"], "pending")
        self.check_active(self.defaults[self.key]["battle"])
        self.c.confirm_material_trial(True)
        self.check_active(self.own)

    def test_rebind_ignores_stale_wrong_or_unverified_suggestions_and_write_failure(self):
        command = self.wrong_bonfire()
        before = self.c.settings_path.read_bytes()
        self.c.edit_route({**command, "target": "shackle"})
        self.c.edit_route({**command, "reference": "other"})
        with patch("launch_controller.recorded_bonfire", return_value=None):
            self.c.edit_route(command)
        with patch("launch_controller.atomic_json", side_effect=OSError("read-only")):
            self.c.edit_route(command)
        self.assertEqual(self.c.settings_path.read_bytes(), before)
        self.assertEqual(self.c.material_route, "tongue")
        self.check_active(self.own)

    def test_rebind_protects_destination_draft_and_confirmed_custom(self):
        command = self.wrong_bonfire()
        self.key = "swordgrass"
        self.c.select_material_route(self.key)
        previous = self.folder("earlier")
        self.candidate(previous)
        self.c.select_material_route("tongue")
        self.c.edit_route(command)
        self.assertEqual(self.c.material_entry("swordgrass")["reference"], previous)
        self.c.select_material_route("swordgrass")
        self.trial()
        self.c.confirm_material_trial(True)
        self.c.select_material_route("tongue")
        self.c.edit_route(command)
        self.assertEqual(self.row()["status"], "pending")
        self.check_active(previous)
        self.c.confirm_material_trial(True)
        self.check_active(self.own)

    def test_wrong_route_completion_cannot_approve_a_new_recording(self):
        self.candidate()
        self.trial()
        self.candidate(self.folder("new"))
        self.c.active_material_trial = self.key, self.base / self.own
        self.c.finish_material_trial(None, False)
        self.c.confirm_material_trial(True)
        self.assertEqual(self.row()["status"], "ready")
        self.check_active(self.defaults[self.key]["battle"])

    def test_rerunning_pending_trial_and_stopping_does_not_pass(self):
        self.candidate()
        self.trial()
        self.trial(cancelled=True)
        self.c.confirm_material_trial(True)
        self.assertEqual(self.row()["status"], "failed")
        self.check_active(self.defaults[self.key]["battle"])

    def test_legacy_pending_trial_can_be_approved_without_old_video(self):
        self.candidate()
        self.trial()
        entry = self.c.material_entry(self.key)
        self.c.save_material_entry(self.key, {**entry, "detail": "看试跑录像，满意就确认通过。"})
        self.restart()
        self.assertNotIn("看试跑录像", self.row()["detail"])
        self.c.confirm_material_trial(True)
        self.check_active(self.own)

    def test_confirmation_and_rollback_survive_restarts_and_preserve_the_approved_custom(self):
        default = self.defaults[self.key]["battle"]
        (self.base / default / "route.avi").unlink()
        (self.base / default / BATTLE_FRAMES).touch()
        self.candidate()
        self.edit("auto", enabled=False)
        self.trial()
        self.restart()
        self.check_active(default)
        self.c.confirm_material_trial(True)
        self.restart()
        self.check_active(self.own, auto=False)
        self.candidate(self.folder("second"))
        self.check_active(self.own, auto=False)
        self.edit("default")
        self.check_active(self.own, auto=False)
        self.edit("discard")
        self.edit("default")
        self.restart()
        self.check_active(default)
        self.assertTrue(self.row()["hasCustom"])
        self.edit("auto", enabled=False)
        self.assertTrue(self.row()["autoLoadout"])
        self.edit("custom")
        self.check_active(self.own, auto=False)
        self.edit("auto", enabled=True)
        self.check_active(self.own)
        self.assertTrue((self.base / default / BATTLE_FRAMES).is_file())

    def test_fixed_destinations_are_not_editable_by_profile(self):
        from travel_route import fixed_routes
        self.assertEqual(self.c.material_travel_folders(self.key), fixed_routes(self.key))
        self.assertEqual(set(self.c.defaults[self.key]), {"battle"})

    def test_missing_stock_after_upgrade_keeps_inactive_custom_and_unknown_config(self):
        self.c.settings.update(concord_receipts=["one"], opaque=123)
        self.candidate()
        self.trial()
        self.c.confirm_material_trial(True)
        self.edit("default")
        del self.defaults[self.key]
        self.restart()
        self.assertFalse(self.row()["hasDefault"])
        self.assertTrue(self.row()["hasCustom"])
        self.edit("custom")
        self.check_active(self.own)
        self.edit("default")
        self.check_active(self.own)
        self.assertEqual(self.c.settings["concord_receipts"], ["one"])
        self.assertEqual(self.c.settings["opaque"], 123)

    def test_write_failure_keeps_old_active_projection_and_draft(self):
        self.candidate()
        self.trial()
        original = self.c.settings_path.read_bytes()
        with patch("launch_controller.atomic_json", side_effect=OSError("disk full")):
            self.c.confirm_material_trial(True)
        self.assertEqual(self.c.settings_path.read_bytes(), original)
        self.assertTrue(self.row()["draft"])
        self.check_active(self.defaults[self.key]["battle"])

    def test_unrecognised_absolute_legacy_battle_and_legacy_concord_travel(self):
        ref = str(self.base / self.own)
        legs = {"to_firelink": str(self.base / self.folder("legacy-out")),
                "to_anor_londo": str(self.base / self.folder("legacy-in"))}
        original = {"material_routes": {self.key: {"reference": ref, "status": "passed", "detail": "ok"}},
                    "travel_reference": legs, "concord_receipts": ["one"]}
        self.c.settings_path.write_text(json.dumps(original), encoding="utf-8-sig")
        before = self.c.settings_path.read_bytes()
        self.restart()
        self.assertEqual(self.row()["active"], "custom")
        self.assertEqual(self.c.settings_path.read_bytes(), before)
        self.edit("default")
        self.restart()
        self.edit("custom")
        self.assertEqual(self.c.settings["material_routes"], original["material_routes"])
        self.assertEqual(self.c.settings["travel_reference"], legs)
        self.assertEqual(self.c.material_travel_folders(self.key)["inbound"].material, self.key)
        self.assertEqual(self.c.settings["concord_receipts"], ["one"])

    def test_legacy_unreviewed_candidate_remains_in_editor_but_not_in_campaign(self):
        legacy = {"material_routes": {self.key: {"reference": self.own, "status": "pending"}}}
        self.c.settings = legacy
        self.assertEqual(self.c.material_entry(self.key)["status"], "pending")
        self.check_active(self.defaults[self.key]["battle"])
        del self.defaults[self.key]
        self.assertFalse(self.c.material_entry(self.key, active_only=True))
        self.assertIsNone(self.c._prepare_campaign((self.key,), verify=False, demo=True))
        self.assertEqual(self.c.repairs[0]["area"], "battle_review")

    def test_one_click_skips_missing_route_files_but_does_not_guess_unconfirmed_stock(self):
        rows = [dict(id=key, remaining=1) for key in ROUTE_MATERIALS]
        self.c.farm_progress = Mock(error=None)
        self.c.farm_progress.snapshot.return_value = (rows, None)
        for key in ROUTE_MATERIALS:
            path = self.c.sample_path(key)
            path.mkdir(parents=True)
            # Missing a pickup sample still requires a repair. No exact soul
            # amounts are installed on any of these six routes.
            for name in ("name.png", "icon.png"):
                if key != "sunlight" or name != "icon.png":
                    (path / name).touch()
        del self.defaults["dregs"]
        job = self.c._prepare_campaign(None, verify=False)
        self.assertEqual([r.key for r in job.routes], ["concord", "shackle", "swordgrass", "tongue"])
        self.assertEqual([(i.material, i.area) for i in job.unavailable],
                         [("sunlight", "samples"), ("dregs", "battle_missing")])
        self.assertIsNone(self.c._prepare_campaign("sunlight", verify=False))
        rows[0]["remaining"] = None
        self.assertIsNone(self.c._prepare_campaign(None, verify=False))
        self.assertIn("counts", [i["area"] for i in self.c.repairs])
        for row in rows:
            row["remaining"] = int(row["id"] in ("sunlight", "dregs"))
        self.assertIsNone(self.c._prepare_campaign(None, verify=False))
        self.assertEqual(self.c.state, "准备不足")

    def test_manual_mixed_campaign_selection_and_environment_use_only_active_settings(self):
        for key in ROUTE_MATERIALS:
            path = self.c.sample_path(key)
            path.mkdir(parents=True)
            for name in ("name.png", "icon.png", "kill-0.png"):
                (path / name).touch()
        self.c.farm_progress = Mock(error=None)
        self.c.farm_progress.snapshot.return_value = ([dict(id=key, remaining=1) for key in ROUTE_MATERIALS], None)
        self.c.save_material_entry(self.key, {"reference": self.own, "status": "passed", "auto_loadout": False})
        self.candidate(self.folder("unapproved"))
        job = self.c._prepare_campaign(None, verify=False)
        self.assertEqual([r.key for r in job.routes if not r.auto_loadout], [self.key])
        self.assertEqual(len(job.routes), 6)
        self.assertTrue(job.rotate_on_drop)
        self.assertEqual(self.c._prepare_campaign(self.key, verify=False).routes[0].battle, self.base / self.own)
        for selection in ([self.key, "dregs"], [self.key], []):
            with self.subTest(selection=selection), patch("launch_controller.threading.Thread") as worker:
                self.c.start_environment_check(selection)
                if selection:
                    references, _, event, manual = worker.call_args.kwargs["args"]
                    self.assertEqual(set(references), set(selection) - {self.key})
                    self.assertEqual(manual, {self.key})
                    self.c.notify("environment_done", (event, []))
                    self.c.tick()
                    self.assertEqual(self.c.environment_check["selected"], selection)
                else:
                    worker.assert_not_called()
        report = self.c.environment_check
        self.edit("discard")
        self.assertIs(self.c.environment_check, report)
        self.edit("auto", enabled=True)
        self.assertIsNone(self.c.environment_check)

    def test_default_discovery_verifies_timeline_not_name_and_ignores_device_metadata(self):
        stock = self.base / self.defaults[self.key]["battle"]
        (stock / "inputs.jsonl").write_text('{"kind":"key_down","t_ns":5,"device":123,"scan":1}\n')
        identifier = timeline_id(stock)
        manifest = {self.key: {"battle": identifier}}
        with patch("route_profiles.Path.read_text", return_value=json.dumps(manifest)):
            def recognised():
                return discover_defaults(self.data, {}, ROUTE_MATERIALS).get(self.key, {}).get("battle")
            self.assertEqual(recognised(), self.defaults[self.key]["battle"])
            (stock / "inputs.jsonl").write_text('{"kind":"key_down","t_ns":5,"device":987,"scan":1}\n')
            self.assertTrue(recognised())
            (stock / "inputs.jsonl").write_text('{"kind":"key_down","t_ns":5,"scan":99}\n')
            self.assertIsNone(recognised())
        legacy = {"material_routes": {self.key: {"reference": str(stock), "status": "passed"}}}
        self.assertEqual(profile_for(legacy, {}, self.key, self.base)["active"], "custom")
