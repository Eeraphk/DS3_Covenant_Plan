"""Recover task durations from local journals."""

import json
from math import isfinite
import re


TIMED_MODES = frozenset(("campaign", "campaign_demo", "farm"))
TIMED_RUN = re.compile(r"(?:campaign(?:_demo)?|concord_farm)_\d{8}_\d{6}_\d+")


def journal_seconds(folder, *, strict=False):
    duration = 0.0
    if (folder / "duration.json").is_file():
        try:
            value = json.loads((folder / "duration.json").read_text("utf8"))["elapsed_s"]
            if type(value) in (int, float) and isfinite(value) and value >= 0:
                duration = value
        except (ValueError, KeyError, TypeError, OSError, OverflowError):
            pass
    try:
        with (folder / "run.jsonl").open(encoding="utf-8", errors="replace") as journal:
            for line in journal:
                try:
                    entry = json.loads(line)
                    elapsed = entry["elapsed_s"]
                    if type(elapsed) not in (int, float) or not isfinite(elapsed) or elapsed < 0:
                        continue
                    duration = max(duration, elapsed)
                    if entry.get("task_finished") is True:
                        break
                except (ValueError, TypeError, KeyError, OverflowError):
                    continue
    except OSError:
        if strict:
            raise
    return duration


def historical_farm_seconds(root):
    return sum((journal_seconds(folder) for folder in root.iterdir()
                if TIMED_RUN.fullmatch(folder.name)), 0.0) if root.is_dir() else 0.0
