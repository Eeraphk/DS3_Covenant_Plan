"""Request a one-use, read-only stock preview without opening the atlas window."""

from datetime import datetime
import json
import subprocess
import threading


def _executable(base):
    folder = base.parent / "atlas" / "bin" / "Release"
    for name in ("全收集图鉴.exe", "EmberAtlas.exe"):
        exe = folder / name
        if exe.is_file():
            return exe
    raise FileNotFoundError("找不到全收集图鉴，请先在项目的 apps/atlas 目录运行 build.ps1。")


REWARD_COUNTS = {"concord": 2, "sunlight": 2, "shackle": 1, "swordgrass": 1, "tongue": 1, "dregs": 1}
PREVIEW_LIMIT = 32768


def parse_preview(raw):
    """Reject partial or unrecognized reports. No paths or commands are accepted."""
    if not 0 < len(raw) <= PREVIEW_LIMIT:
        raise ValueError("invalid size")
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate key")
        return obj

    report = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    if (not isinstance(report, dict) or set(report) != {"version", "saved", "players"}
            or type(report["version"]) is not int or report["version"] != 1
            or not isinstance(report["players"], list) or not 1 <= len(report["players"]) <= 10):
        raise ValueError("invalid report")
    if not isinstance(report["saved"], str) or len(report["saved"]) != 19:
        raise ValueError("invalid timestamp")
    datetime.strptime(report["saved"], "%Y-%m-%d %H:%M:%S")
    slots = set()
    for player in report["players"]:
        if not isinstance(player, dict) or set(player) != {"slot", "label", "rows"}:
            raise ValueError("invalid character")
        slot, label, rows = player["slot"], player["label"], player["rows"]
        if (type(slot) is not int or not 1 <= slot <= 10 or slot in slots
                or not isinstance(label, str) or not 1 <= len(label) <= 96
                or not label.isprintable() or not isinstance(rows, dict) or rows.keys() != REWARD_COUNTS.keys()):
            raise ValueError("invalid slot")
        slots.add(slot)
        for key, row in rows.items():
            if (not isinstance(row, dict) or set(row) != {"bag", "box", "done", "total", "needed"}
                    or type(row["total"]) is not int or row["total"] != REWARD_COUNTS[key]
                    or type(row["done"]) is not int or not 0 <= row["done"] <= row["total"]
                    or (row["bag"] is None) != (row["box"] is None)
                    or any(n is not None and (type(n) is not int or not 0 <= n <= 999999)
                           for n in (row["bag"], row["box"]))):
                raise ValueError("invalid stock")
            needed = row["needed"]
            if needed is not None:
                choices = (10,) if key in ("tongue", "dregs") else (
                    (10, 30) if row["total"] == 2 and row["done"] == 1 else (30,))
                if type(needed) is not int or needed not in ((0,) if row["done"] == row["total"] else choices):
                    raise ValueError("invalid reward threshold")
    return report


class StockPreview:
    """Keep the controller responsive while the separate file picker is open."""

    def __init__(self, base):
        exe = _executable(base)
        self.report = self.error = None
        self.finished = threading.Event()
        self.process = subprocess.Popen([str(exe), "--supplies"], cwd=exe.parent, close_fds=True,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
        threading.Thread(target=self._receive, name="atlas-preview", daemon=True).start()

    def _receive(self):
        try:
            with self.process.stdout as pipe:
                data = pipe.read(PREVIEW_LIMIT + 1)
            code = self.process.wait()
            if code == 3:
                return
            if code:
                raise OSError("reader did not finish")
            self.report = parse_preview(data)
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            self.error = "未取得完整库存，请重新检测。"
        finally:
            self.finished.set()

    def close(self):
        # EOF asks the picker to close if the launcher exits during a preview.
        self.process.stdin.close()
