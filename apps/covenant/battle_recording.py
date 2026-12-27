"""Lossless reference data for bundled battle routes."""

from bisect import bisect_left
from hashlib import file_digest, sha256
import json
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from concord_route import GEOMETRY, Recording, RecordingTimeline, RouteStop
from farm_evidence import SOUL_BOX, crop
from soul_awards import WIDE_BOX, CompactAwards


BATTLE_FRAMES = "battle-frames-v1.zip"
TIMELINE_FILES = ("meta.json", "frames.jsonl", "inputs.jsonl")
SOUL_PIXELS = "soul-crops.bgr"
# Pre-context bundles kept only a narrow reward crop. This is the one isolated
# retrieval found by replaying the six original AVIs. Match the exact pixels,
# never a character, route name, reward amount or timestamp in a live round.
LEGACY_RETRIEVALS = {
    "b21d5574fd08312e5f2fa107538c051743477e211102791a9439e0ec4d3c73c3": (507,),
}


def validate_retrievals(values, count):
    if (not isinstance(values, list) or len(values) > count
            or any(type(x) is not int or not 0 <= x < count for x in values)
            or values != sorted(set(values))):
        raise ValueError("战斗资料的取回灵魂标记无效")
    return tuple(values)


def timeline_hashes(folder):
    return {name: sha256((folder / name).read_bytes()).hexdigest() for name in TIMELINE_FILES}


class CompactBattle(RecordingTimeline):
    def __init__(self, folder, cv, np):
        super().__init__(folder, cv)
        self.np = np
        self.archive = ZipFile(folder / BATTLE_FRAMES)
        try:
            self.manifest = json.loads(self.archive.read("manifest.json"))
            if (self.manifest["version"] != 1
                    or self.manifest["frame_count"] != len(self.indexes)
                    or self.manifest["timeline"] != timeline_hashes(folder)):
                raise ValueError("画面资料与录像时间轴不匹配")
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, BadZipFile, ZlibError):
            self.close()
            raise

    def close(self):
        self.archive.close()

    def frame_count(self):
        return self.manifest["frame_count"]

    def frame_at(self, index, seconds):
        try:
            encoded = self.np.frombuffer(self.archive.read(f"frames/{index}.png"), dtype=self.np.uint8)
            frame = self.cv.imdecode(encoded, self.cv.IMREAD_COLOR)
            if frame is None or frame.shape != (GEOMETRY[1], GEOMETRY[0], 3):
                raise ValueError("画面尺寸不正确")
        except (OSError, ValueError, KeyError, RuntimeError, BadZipFile, ZlibError, self.cv.error) as exc:
            raise RouteStop(f"精简战斗资料无法读取参考帧 {seconds:.2f} 秒。请恢复完整路线目录。") from exc
        return frame

    def kill_frames(self, start, end):
        """Supply only the soul-award pixels to the streaming kill calibrator."""
        first, last = bisect_left(self.times, start), bisect_left(self.times, end)
        canvas = self.np.zeros((GEOMETRY[1], GEOMETRY[0], 3), dtype=self.np.uint8)
        modern = "retrievals" in self.manifest
        target = crop(canvas, WIDE_BOX if modern else SOUL_BOX)
        try:
            if (self.manifest["soul_range"] != [first, last]
                    or self.archive.getinfo(SOUL_PIXELS).file_size != (last - first) * target.size):
                raise ValueError("击杀样本与战斗时段不匹配")
            if modern:
                retrievals = validate_retrievals(self.manifest["retrievals"], last - first)
            else:
                with self.archive.open(SOUL_PIXELS) as source:
                    digest = file_digest(source, "sha256").hexdigest()
                retrievals = LEGACY_RETRIEVALS.get(digest, ())
            growth = modern and self.manifest.get("soul_growth") is True
            return CompactAwards(self._crops(canvas, target, last - first), retrievals, growth)
        except (OSError, ValueError, KeyError, RuntimeError, BadZipFile, ZlibError) as exc:
            raise RouteStop("精简战斗资料无法读取入魂画面。请恢复完整路线目录。") from exc

    def _crops(self, canvas, target, count):
        try:
            with self.archive.open(SOUL_PIXELS) as source:
                for _ in range(count):
                    pixels = self.np.frombuffer(source.read(target.size), dtype=self.np.uint8)
                    target[:] = pixels.reshape(target.shape)
                    yield canvas
        except (OSError, ValueError, KeyError, RuntimeError, BadZipFile, ZlibError) as exc:
            raise RouteStop("精简战斗资料无法读取入魂画面。请恢复完整路线目录。") from exc


def open_battle_recording(folder, cv, np):
    if (folder / "route.avi").is_file() or not (folder / BATTLE_FRAMES).is_file():
        return Recording(folder, cv)
    try:
        return CompactBattle(folder, cv, np)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, BadZipFile, ZlibError) as exc:
        raise RouteStop("精简战斗资料无法读取或与时间轴不匹配。请恢复完整路线目录。") from exc


def battle_kill_frames(recording, start, end):
    if isinstance(recording, CompactBattle):
        return recording.kill_frames(start, end)
    return recording.frames_between(start, end)


class BattleFrameExport(Recording):
    def __init__(self, folder, cv, archive, saved):
        super().__init__(folder, cv)
        self.archive, self.saved = archive, saved

    def frame_at(self, index, seconds):
        frame = super().frame_at(index, seconds)
        if index not in self.saved:
            ok, encoded = self.cv.imencode(".png", frame, [self.cv.IMWRITE_PNG_COMPRESSION, 3])
            if not ok:
                raise RouteStop(f"无法导出战斗参考帧 {seconds:.2f} 秒。")
            self.archive.writestr(f"frames/{index}.png", encoded.tobytes())
            self.saved.add(index)
        return frame
