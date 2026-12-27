"""Maintenance for generated output. Never recurse into recordings or follow links."""
import json
import re
import stat
from contextlib import suppress

from farm_time import TIMED_RUN, journal_seconds

LIMIT = 100_000_000
STAMP = r"\d{8}_\d{6}_\d{6}"
KEY = r"(concord|sunlight|shackle|swordgrass|tongue|dregs)"
SESSION = re.compile(r"campaign(_demo)?_" + STAMP)
TRIAL = re.compile("material_trial_" + KEY + "_" + STAMP)
ROUND = re.compile(r"campaign(_demo)?_" + STAMP + "/" + KEY + r"/(?:visit_\d{6}/)?round_\d{6}")
OUTPUT = ("replay.avi", "frames.jsonl", "timing.jsonl")
EXTRA = ("return_pickup.json", "return_pickup_1.png", "return_pickup_2.png")


def plain(path, directory=False):
    try:
        info = path.lstat()
        return not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT) and (
            stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
    except OSError:
        return False


def remove_outputs(folder, extra=()):
    if any((folder / marker).exists() for marker in ("inputs.jsonl", "meta.json", "route.avi")):
        return
    for name in OUTPUT + extra:
        path = folder / name
        if plain(path):
            with suppress(OSError):
                path.unlink()
    with suppress(OSError):
        folder.rmdir()


def clean_settled(progress, folder):
    """Require the exact durable receipt, even on a restart or user reconciliation."""
    try:
        root = progress.path.parent
        relative = folder.relative_to(root)
        identity = relative.as_posix()
        match = ROUND.fullmatch(identity)
        if not match or match[1] or not plain(root, True):
            return
        if not all(plain(root.joinpath(*relative.parts[:i]), True) for i in range(1, len(relative.parts)+1)):
            return
        receipt = progress.data["receipts"].get(identity)
        if (receipt and receipt.get("material") == match[2]
                and (progress.data.get("pending") or {}).get("id") != identity):
            remove_outputs(folder, EXTRA)
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return


def finished(log):
    if not plain(log):
        return False
    try:
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 4096))
            return json.loads(stream.read().splitlines()[-1]).get("task_finished") is True
    except (ValueError, IndexError, AttributeError, OSError):
        return False


def maintenance(root, progress, protect=()):
    if not plain(root, True) or progress.error:
        return
    with suppress(OSError):
        for folder in root.iterdir():
            match = SESSION.fullmatch(folder.name)
            if not match or not plain(folder, True):
                continue
            if match[1] and not finished(folder / "run.jsonl"):
                continue
            for route in folder.iterdir():
                if not re.fullmatch(KEY, route.name) or not plain(route, True):
                    continue
                for parent in [route] + [p for p in route.glob("visit_*")
                                        if re.fullmatch(r"visit_\d{6}", p.name) and plain(p, True)]:
                    for item in parent.glob("round_*"):
                        if not re.fullmatch(r"round_\d{6}", item.name) or not plain(item, True):
                            continue
                        if match[1]:
                            if plain(item / "frames.jsonl") and plain(item / "replay.avi"):
                                remove_outputs(item, EXTRA)
                        else:
                            clean_settled(progress, item)
        trim(root, protect=protect)


def trim(root, *, protect=(), active=None, limit=LIMIT):
    """Account for diagnostics across jobs. Keep ledger evidence and originals outside this budget."""
    if not plain(root, True):
        return
    files = []
    total = 0
    protected = set(protect)
    for folder in root.iterdir():
        if not (SESSION.fullmatch(folder.name) or TRIAL.fullmatch(folder.name)
                or re.fullmatch("concord_farm_" + STAMP, folder.name)) or not plain(folder, True):
            continue
        for path in folder.iterdir():
            log = path.name == "run.jsonl"
            if not (log or re.fullmatch(r"\d+\.\d{3}\.png", path.name)) or not plain(path):
                continue
            info = path.stat()
            total += info.st_size
            if log and (folder == active or folder in protected):
                continue
            files.append((info.st_mtime_ns, path, info.st_size, log))
    for _, path, size, log in sorted(files):
        if total <= limit:
            break
        with suppress(OSError):
            if log and TIMED_RUN.fullmatch(path.parent.name):
                from capture import atomic_json
                # Refuse pruning if the old log is unreadable.
                duration = journal_seconds(path.parent, strict=True)
                target = path.parent / "duration.json"
                if target.with_suffix(".json.tmp").exists() or (target.exists() and not plain(target)):
                    continue
                atomic_json(target, {"elapsed_s": duration})
            path.unlink()
            total -= size
