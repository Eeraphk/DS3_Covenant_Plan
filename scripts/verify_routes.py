"""Validate a NEW portable tree with its interpreter, no hooks, game or player saves."""
from importlib.metadata import version
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from zipfile import ZipFile
import json
import os
import sys

import cv2 as cv
import numpy as np

if not __debug__:
    raise RuntimeError("Offline checks require a normal interpreter")
program = Path(sys.executable).resolve().parents[1]
app = program / "apps/covenant"
os.environ.pop("DS3_ROUTE_HOME", None)
sys.path.insert(0, str(app))

import capture
import sample_defaults
from atlas_launch import _executable
from battle_recording import BATTLE_FRAMES, SOUL_PIXELS, timeline_hashes
from concord_route import load_calibrated_vision
from farm_evidence import FarmSamples
from farm_progress import FarmProgress
from launch_controller import LaunchController
from material_routes import (ROUTE_MATERIALS, MaterialTravelVision, prepare_material_farm,
                             prepare_reference, validate_material_travel)
from route_profiles import timeline_id
from web_launcher import _stock_icons, render_document

STAMP = (2000, 1, 1, 0, 0, 0)


def verify_leg(path, key, side, index):
    assert sha256(path.read_bytes()).hexdigest() == index[side + "_sha256"]
    with ZipFile(path) as z:
        assert z.testzip() is None and not z.comment
        assert all(i.date_time == STAMP and not i.comment and not i.extra for i in z.infolist())
        assert len(z.infolist()) == 5 and set(z.namelist()) == {
            "start.png", "finish.png", "target.png", "rest.png", "reference.json"}
        obj = json.loads(z.read("reference.json"))
        assert obj["key"] == key and obj["direction"] == side


def battle_check(folder, key, expected):
    assert timeline_id(folder) == expected, key
    metadata = json.loads((folder / "meta.json").read_bytes())
    assert metadata["client_window"] == {"width": 1920, "height": 1080, "dpi": 96}
    assert set(metadata["metadata"]) <= {"material", "material_route_id"}
    assert metadata["metadata"].get("material_route_id", key) == key
    fields = set("t_ns t_s kind scan vk key flags relative x y button_flags button_data raw_buttons index black_candidate".split())
    for timeline in ["inputs.jsonl", "frames.jsonl"]:
        last = -1
        for raw in (folder / timeline).read_bytes().splitlines():
            row = json.loads(raw)
            assert row.keys() <= fields and row["t_ns"] >= last
            assert row.get("key") in {None, "w", "a", "s", "d", "e", "q", "r", "f", "Key.shift", "Key.space", "Key.down"}
            last = row["t_ns"]
        assert last > 0
    with ZipFile(folder / BATTLE_FRAMES) as z:
        assert z.testzip() is None and not z.comment
        assert all(i.date_time == STAMP and not i.extra and not i.comment for i in z.infolist())
        conf = json.loads(z.read("manifest.json"))
        assert conf["timeline"] == timeline_hashes(folder)
        assert conf["frame_count"] == metadata["counts"]["frame"]
        assert SOUL_PIXELS in z.namelist() and sum(k.startswith("frames/") for k in z.namelist()) == 5


def verify():
    cv.setNumThreads(1)
    assert capture.APP_DIR == capture.BASE == app
    assert sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32
    pins = Path(__file__).with_name("portable.lock").read_text(encoding="utf-8-sig")
    for pair in pins.splitlines():
        package, requested = pair.split("==")
        assert version(package) == requested, package
    for name in ["windows_capture", "webview", "mss", "clr", "clr_loader", "proxy_tools", "bottle"]:
        __import__(name)
    with patch("launch_controller.Recorder", return_value=Mock(busy=False)):
        controller = LaunchController("test", True)
    assert controller.data_root == app / "data"
    assert controller.coin_reference.is_file()
    assert controller.farm_seconds == 0 and controller.settings == {}
    rows, pending = controller.farm_progress.snapshot()
    assert not pending and not controller.farm_progress.error and len(rows) == 6
    assert all(r["remaining"] is None and r["kills"] == r["drops"] == 0 for r in rows)
    ids = json.loads((app / "default_routes.json").read_bytes())
    nav = app / "navigation"
    index = json.loads((nav / "index.json").read_bytes())
    keys = set(ROUTE_MATERIALS)
    assert len(keys) == 6 and set(controller.defaults) == set(ids) == set(index) == keys
    html = render_document()
    assert _executable(app).is_file() and set(_stock_icons()) == keys
    assert "data:image/webp;base64," in html and "font/woff2" in html
    assert not (program.parent / "用户数据").exists()
    vision = load_calibrated_vision(cv, np, MaterialTravelVision)
    with TemporaryDirectory() as directory:
        sandbox = Path(directory)
        controller.farm_progress = FarmProgress(sandbox / "dummy.json")
        controller.farm_progress.edit({k: dict(bag=0, offered=0) for k in keys})
        campaign = controller._prepare_campaign(None, verify=False)
        demo = controller.prepare_demo()
        assert campaign.rotate_on_drop and demo.demo
        assert all(set(r.key for r in job.routes) == keys and job.coin.is_file() for job in (campaign, demo))
        for key in sorted(keys):
            folder = app / "data" / f"route_{key}_battle"
            ref = controller.route_profile(key)
            assert ref["active"] == "default" and not ref["custom"] and not ref["draft"]
            single = controller._prepare_campaign(key, verify=False)
            assert len(single.routes) == 1 and single.routes[0].key == key
            for job in (campaign, demo, single):
                route = next(r for r in job.routes if r.key == key)
                assert route.battle == folder and not route.approved_custom and route.auto_loadout
            controller.material_route = key
            controller.arm_material_trial()
            assert controller.material_arm[1] == folder
            controller.material_arm = None
            assert ids[key]["battle"] == index[key]["battle"]
            battle_check(folder, key, ids[key]["battle"])
            for side in ("outbound", "inbound"):
                verify_leg(nav / f"{key}-{side}.zip", key, side, index[key])
            with sample_defaults.restore(sandbox, app / "data", key, sample_defaults.SCOPES) as (coin, _):
                assert coin.read_bytes() == controller.coin_reference.read_bytes()
            for data in [sandbox, app / "data"]:
                FarmSamples(data / "farm_samples" / key, cv, np).load(material_id=key)
            plan, anchor, _ = prepare_reference(folder, key, cv, np)
            combat, _, _, _ = prepare_material_farm(key, folder, cv, np, vision)
            legs = controller.material_travel_folders(key)
            assert len(validate_material_travel(key, folder, legs, cv, np, vision=vision, anchor=anchor)) == 2
            print(key, "trial", len(plan.reports), "farming", len(combat.reports), "defaults and navigation OK")
    print("Blank state, six routes, all samples, 12 navigation references and linked tools passed.")


if __name__ == "__main__":
    verify()
