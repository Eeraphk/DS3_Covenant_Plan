"""Resolve the shipped recordings without relying on user paths or capture metadata."""

from hashlib import sha256
import json
from pathlib import Path

from battle_recording import BATTLE_FRAMES


PARTS = {"battle": "战斗"}
LEGS = ("outbound", "inbound")


def timeline_id(folder):
    """The full and portable copies share these fields, not device IDs or wall clocks."""
    digest = sha256()
    for name, fields in (
        ("inputs.jsonl", ("t_ns", "kind", "scan", "flags", "relative", "x", "y", "button_flags", "button_data")),
        ("frames.jsonl", ("t_ns", "index", "black_candidate")),
    ):
        digest.update(name.encode())
        with (folder / name).open(encoding="utf-8-sig") as source:
            for line in source:
                row = json.loads(line)
                values = [row.get(field) for field in fields]
                digest.update(json.dumps(values, separators=(",", ":")).encode() + b"\n")
    return digest.hexdigest()


def mapping(value):
    return value if isinstance(value, dict) else {}


def legacy_legs(settings, key):
    entry = mapping(mapping(settings.get("material_travel")).get(key))
    if isinstance(entry.get("legs"), dict):
        return entry["legs"]
    if key == "concord":
        travel = mapping(settings.get("travel_reference"))
        return {"outbound": travel.get("to_firelink"), "inbound": travel.get("to_anor_londo")}
    return {}


def discover_defaults(data, settings, materials):
    """Read once at launch. A directory name alone never confers approval."""
    try:
        manifest = json.loads(Path(__file__).with_name("default_routes.json").read_text(encoding="utf-8"))
        folders = [p for p in data.glob("route_*") if p.is_dir()]
    except (OSError, ValueError):
        return {}
    found = {}
    for key, (name, _, _) in materials.items():
        names = {name, name.replace("枷锁脊椎骨", "枷锁椎骨")}
        ids = mapping(mapping(manifest).get(key))
        old = mapping(mapping(settings.get("material_routes")).get(key))
        saved = mapping(mapping(settings.get("route_profiles")).get(key))
        refs = {**legacy_legs(settings, key), "battle": old.get("reference")}
        parts = {}
        for part, suffix in PARTS.items():
            if part not in ids:
                continue
            candidates = [data / f"route_{key}_{part}"]
            prior = (mapping(saved.get("default")).get("reference") if part == "battle"
                     else mapping(saved.get("default_legs")).get(part))
            if isinstance(prior, str) and prior:
                candidates.append(data.parent / prior)
            if isinstance(refs.get(part), str) and refs[part]:
                candidates.append(data.parent / refs[part])
            candidates.extend(p for p in folders if any(p.name.endswith(f"_{n}_{suffix}") for n in names))
            for path in dict.fromkeys(candidates):
                try:
                    if not (path / "meta.json").is_file():
                        continue
                    if not ((path / "route.avi").is_file() or
                            (part == "battle" and (path / BATTLE_FRAMES).is_file())):
                        continue
                    if timeline_id(path) == ids[part]:
                        parts[part] = (path.relative_to(data.parent).as_posix()
                                       if path.is_relative_to(data.parent) else str(path))
                        break
                except (OSError, ValueError, AttributeError, RecursionError):
                    continue
        if parts:
            found[key] = parts
    return found


def same_path(base, left, right):
    return (isinstance(left, str) and isinstance(right, str)
            and bool(left and right) and base / left == base / right)


def profile_for(settings, defaults, key, base):
    """Read v1 in place. Persist a profile only when the player changes it.

    material_routes / material_travel remain the active projection for older
    launchers. A trial candidate is separate from both selectable profiles.
    """
    stock = defaults.get(key, {})
    entry = mapping(mapping(settings.get("material_routes")).get(key))
    saved = mapping(mapping(settings.get("route_profiles")).get(key))
    legs = legacy_legs(settings, key)
    same = same_path(base, entry.get("reference"), stock.get("battle"))
    is_stock = same and entry.get("auto_loadout") is not False
    default = {"reference": stock["battle"], "status": "passed"} if stock.get("battle") else {}
    if default and same_path(base, mapping(saved.get("default")).get("reference"), default["reference"]):
        default.update(saved["default"])
    custom = mapping(saved.get("custom"))
    draft = mapping(saved.get("draft"))
    custom_legs = mapping(saved.get("custom_legs"))
    active = "default" if default else ""
    if saved.get("active") == "default":
        # Never turn a broken/missing stock projection into a replacement for a
        # working, inactive user route. The user can still choose the latter.
        active = "default" if default else ""
    elif entry.get("status") == "passed" and entry.get("reference"):
        if is_stock and saved.get("active") != "custom":
            default = entry
            active = "default"
        else:
            # An unrecognised old reference is never discarded or promoted to stock.
            custom = entry
            active = "custom"
            custom_legs = legs
    elif entry.get("reference") and not draft:
        draft = entry
        custom_legs = legs
    elif not saved and not is_stock:
        custom_legs = legs
    # Keep previously absolute paths verbatim when they refer to the same files.
    old_legs = mapping(saved.get("default_legs")) or legs
    default_legs = {k: old_legs[k] if same_path(base, old_legs.get(k), stock[k]) else stock[k]
                    for k in LEGS if stock.get(k)}
    return {"active": active, "default": default, "default_legs": default_legs, "custom": custom,
            "custom_legs": custom_legs, "draft": draft}


def selected_legs(profile):
    legs = dict(profile["default_legs"])
    if profile["active"] != "default":
        legs.update({k: v for k, v in profile["custom_legs"].items() if k in LEGS and v})
    return legs
