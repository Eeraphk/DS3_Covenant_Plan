"""Restore selected HUD templates from the separate, versioned preset library."""
from contextlib import contextmanager, suppress
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from material_routes import ROUTE_MATERIALS
from recording_storage import plain

LIBRARY = "recognition_defaults_v1"
COIN = "coin_reference.png"
SCOPES = ("pickup", "kill", "coin")
PICKUP = ("name.png", "icon.png", *(f"digit-{i}.png" for i in range(10)))
KILLS = tuple(f"kill-{i}.png" for i in range(20))
BAD_PRESET = "默认样本缺失或损坏。请从同版本的干净素材包补回 data/recognition_defaults_v1。"


def _require(condition):
    if not condition:
        raise ValueError(BAD_PRESET)


def make_library(clean_data, destination):
    """Packaging only. Never initialize defaults from a player's active files."""
    import cv2
    import numpy as np
    from farm_evidence import FarmSamples, load_png
    from recovery_loop import Recovery

    destination.mkdir()
    index = {}

    def include(relative, data=None):
        if data is None:
            data = (clean_data / relative).read_bytes()
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        index[relative] = sha256(data).hexdigest()

    coin = load_png(clean_data / COIN, cv2, np)
    _require(coin is not None and coin.shape[:2] == (1080, 1920) and Recovery.coin_quantity(coin).sum() >= 12)
    include(COIN)
    for key in ROUTE_MATERIALS:
        samples = FarmSamples(clean_data / "farm_samples" / key, cv2, np)
        meta = samples.metadata()
        _require(meta.get("pickup") is True and meta.get("kill_samples", 0) > 0)
        digit = load_png(samples.path / "digit-1.png", cv2, np)
        _require(digit is not None and digit.shape[:2] == (24, 16))
        for name in ("name.png", "icon.png", "digit-1.png", *KILLS[:meta["kill_samples"]]):
            include(f"farm_samples/{key}/{name}")
        # The stock set contains one quantity digit. Do not copy per-player metadata.
        target = destination / "farm_samples" / key
        approved = {"pickup": True, "kill_samples": meta["kill_samples"]}
        include(f"farm_samples/{key}/samples.json", json.dumps(approved).encode("utf-8"))
        FarmSamples(target, cv2, np).load(material_id=key)
    (destination / "index.json").write_text(json.dumps(index, indent=2), encoding="utf-8")


def _defaults(library, key, scopes):
    """Check presets for corruption without using paths supplied by the index."""
    try:
        _require(plain(library, True) and plain(library / "index.json"))
        index = json.loads((library / "index.json").read_text(encoding="utf-8"))
        _require(isinstance(index, dict))
        prefix = f"farm_samples/{key}/"
        files = {}

        def checked(relative):
            path = library / relative
            _require(plain(path))
            data = path.read_bytes()
            _require(sha256(data).hexdigest() == index.get(relative))
            return data

        if "coin" in scopes:
            checked(COIN)
        if "pickup" in scopes or "kill" in scopes:
            _require(plain(library / "farm_samples", True) and plain(library / prefix, True))
            if "pickup" in scopes:
                for name in ("name.png", "icon.png", "digit-1.png"):
                    files[name] = checked(prefix + name)
            if "kill" in scopes:
                meta = json.loads(checked(prefix + "samples.json"))
                _require(isinstance(meta, dict) and type(meta.get("kill_samples")) is int
                         and 1 <= meta["kill_samples"] <= len(KILLS))
                for name in KILLS[:meta["kill_samples"]]:
                    files[name] = checked(prefix + name)
        return files
    except (OSError, ValueError) as exc:
        raise ValueError(BAD_PRESET) from exc


def _updates(folder, defaults, scopes):
    """Only owned filenames are touched. Keep extra files and unrelated metadata in place."""
    managed = set()
    if "pickup" in scopes:
        managed.update(PICKUP)
    if "kill" in scopes:
        managed.update(KILLS)
    managed.add("samples.json")
    current = {}
    for name in managed:
        path = folder / name
        if path.exists() or path.is_symlink():
            if not plain(path):
                raise ValueError("样本目录中存在异常文件或链接，未替换。")
            current[name] = path.read_bytes()

    try:
        meta = json.loads(current.get("samples.json", b"{}").decode("utf-8"))
        if not isinstance(meta, dict):
            raise ValueError()
    except ValueError:
        meta = {}
    updated = dict(meta)
    if "pickup" in scopes:
        updated["pickup"] = True
    if "kill" in scopes:
        updated["kill_samples"] = sum(name in defaults for name in KILLS)
    elif type(meta.get("kill_samples")) is not int or not 0 <= meta["kill_samples"] <= len(KILLS):
        # Recover the existing contiguous kill list if only the pickup is being reset.
        updated["kill_samples"] = next((i for i, name in enumerate(KILLS) if not plain(folder / name)), len(KILLS))
    # Preserve unrelated fields and original formatting when there is nothing to repair.
    if updated != meta or any(type(meta.get(k)) is not type(v) for k, v in updated.items()):
        defaults["samples.json"] = json.dumps(updated, ensure_ascii=False, indent=2).encode("utf-8")
    else:
        defaults["samples.json"] = current["samples.json"]
    return {name: defaults.get(name) for name in sorted(managed) if defaults.get(name) != current.get(name)}


@contextmanager
def restore(data, program_data, key, scopes):
    """Apply one selection. A failed settings write inside the context also rolls back images."""
    if key not in ROUTE_MATERIALS or not scopes or not all(item in SCOPES for item in scopes):
        raise ValueError("请重新选择要恢复的识别样本。")
    if not plain(data, True):
        raise ValueError("当前资料目录不可用。")
    library = data / LIBRARY
    if not library.exists():
        library = program_data / LIBRARY
    defaults = _defaults(library, key, scopes)
    coin = library / COIN if "coin" in scopes else None
    if not defaults:
        yield coin, None
        return
    folder = data / "farm_samples" / key
    for path in (folder.parent, folder):
        path.mkdir(exist_ok=True)
        if not plain(path, True) or not path.resolve().is_relative_to(data.resolve()):
            raise ValueError("当前样本目录不可用，未替换。")
    changes = _updates(folder, defaults, scopes)
    if not changes:
        yield coin, None
        return

    # Never place backups under farm_samples: the reader shares digits across its subfolders.
    backups = data / "sample_backups"
    backups.mkdir(exist_ok=True)
    if not plain(backups, True) or backups.resolve().parent != data.resolve():
        raise ValueError("样本备份目录不可用，未替换。")
    backup = backups / (datetime.now().strftime("%Y%m%d_%H%M%S_%f_") + key)
    with TemporaryDirectory(dir=data, prefix=".restore-") as tmp:
        stage = Path(tmp)
        for name, content in changes.items():
            if content is not None:
                (stage / name).write_bytes(content)
        backup.mkdir()
        moved, installed = [], []
        try:
            for name, content in changes.items():
                target = folder / name
                if target.exists():
                    target.rename(backup / name)
                    moved.append(name)
                if content is not None:
                    (stage / name).rename(target)
                    installed.append(name)
            yield coin, backup if moved else None
        except Exception:
            try:
                for name in reversed(installed):
                    (folder / name).rename(stage / name)
                for name in reversed(moved):
                    (backup / name).rename(folder / name)
            except OSError as exc:
                raise OSError(f"无法回退全部样本，请保留并检查备份 {backup}") from exc
            raise
        finally:
            with suppress(OSError):
                backup.rmdir()
