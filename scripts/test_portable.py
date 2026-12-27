"""Negative controls for the release gates. Standard library only, no GUI or game."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import Mock, patch
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import portable as package


class ReleaseGuards(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.folder = self.base / "factory"
        self.out = self.base / "out"
        self.keys = [
            package.APP + "data/route_swordgrass_battle/inputs.jsonl",
            package.APP + "navigation/tongue-outbound.zip",
            package.APP + "ui/ds3-poster.webp",
            package.ART + "40000174.png",
            package.APP + "data/recognition_defaults_v1/coin_reference.png",
            package.APP + "data/vision_calibration_v1/frame_000010.png",
        ]
        self.expected = {k: package.sha(k.encode()) for k in self.keys}

    def seed(self, skip=None):
        for key in self.keys:
            if key != skip:
                package.write(self.folder, key, key.encode())

    def import_tree(self):
        package.materialize(self.folder, self.out, self.expected, set(self.expected))

    def test_only_pinned_input_is_accepted(self):
        self.seed()
        self.import_tree()
        package.check_tree(self.out, self.expected)

    def test_each_asset_group_is_mandatory(self):
        for key in self.keys:
            with self.subTest(missing=key):
                self.folder = self.base / ("group" + str(self.keys.index(key)))
                self.seed(skip=key)
                with self.assertRaisesRegex(ValueError, "缺少"):
                    self.import_tree()

    def test_different_recording_under_correct_name(self):
        self.seed()
        (self.folder / self.keys[0]).write_bytes(b"test route")
        with self.assertRaisesRegex(ValueError, "不一致"):
            self.import_tree()

    def test_settings_saves_history_and_unlisted_files(self):
        for i, extra in enumerate(("settings.json", "farm_progress.json", "slot.sl2", "run.jsonl",
                                   "route.avi", "my.png", "startup.log", "route_test/inputs.jsonl")):
            with self.subTest(extra=extra):
                self.folder = self.base / f"extras{i}"
                self.seed()
                package.write(self.folder, package.APP + "data/" + extra, b"test")
                with self.assertRaises(ValueError):
                    self.import_tree()

    def test_archive_must_have_exact_members(self):
        for i, extra in enumerate(("../outside", "/absolute", "a\\b", "C:/x", "unknown.png", "data/hero.sl2")):
            path = self.base / f"bad{i}.zip"
            with ZipFile(path, "x") as z:
                z.writestr(ZipInfo(package.NAME + "/" + extra), b"test")
            with self.assertRaises(ValueError):
                package.materialize(path, self.out, self.expected, set(self.expected))
        self.assertFalse(self.out.exists())

    def test_zip_input_does_not_reuse_program_binaries(self):
        original = self.base / "base.zip"
        exe = "启动誓约胜利之剑.exe"
        with ZipFile(original, "x") as z:
            for key in self.keys + [exe]:
                z.writestr(ZipInfo(package.NAME + "/" + key), key.encode())
        package.materialize(original, self.out, self.expected, set(self.expected) | {exe})
        self.assertFalse((self.out / exe).exists())
        package.check_tree(self.out, self.expected)

    def test_sensitive_content_is_identified(self):
        for content in ["C:" + "/Users/" + "example/profile", "route_" + "20000101_000001_000002",
                        "ghp_" + "x" * 40, "7656" + "1190000000000"]:
            self.assertTrue(package.PRIVATE.search(content.encode()))

    def test_after_verification_extra_files_fail(self):
        self.seed()
        self.import_tree()
        package.write(self.out, "用户数据/图鉴/preferences", b"test")
        with self.assertRaises(ValueError):
            package.check_tree(self.out, self.expected)

    def test_complete_inventory_and_instructions(self):
        self.assertEqual(len(package.lock()), 3141)
        files = package.read_source()
        self.assertIn("docs/build.md", files)
        self.assertEqual(len({p for p in files if p.startswith("apps/covenant/") and
                              p.count("/") == 2 and p.endswith(".py")}), 26)
        self.assertFalse(any("用户数据" in p or ".git" in Path(p).parts for p in files))

    @patch("portable.time.sleep")
    def test_finish_retries_only_windows_locks(self, wait):
        for code in (5, 32, 33):
            with self.subTest(winerror=code):
                error = PermissionError("in use")
                error.winerror = code
                action = Mock(side_effect=[error, self.out])
                self.assertEqual(package.finish_io(action, self.out), self.out)
                self.assertEqual(action.call_count, 2)
                action.assert_called_with(self.out)
        self.assertEqual(wait.call_count, 3)

    @patch("portable.time.sleep")
    def test_finish_does_not_hide_permanent_or_other_errors(self, wait):
        locked = PermissionError("still in use")
        locked.winerror = 32
        with self.assertRaises(PermissionError):
            package.finish_io(Mock(side_effect=locked))
        self.assertEqual(wait.call_count, 6)
        for exc in (FileExistsError(), ValueError(), PermissionError()):
            action = Mock(side_effect=exc)
            with self.assertRaises(type(exc)):
                package.finish_io(action)
            action.assert_called_once()

    def test_refuse_directory_link(self):
        self.seed()
        try:
            (self.folder / "unknown").symlink_to(self.base, target_is_directory=True)
        except OSError:
            self.skipTest("No local permission to create a directory symlink")
        with self.assertRaises(ValueError):
            self.import_tree()


if __name__ == "__main__":
    main(verbosity=2)
