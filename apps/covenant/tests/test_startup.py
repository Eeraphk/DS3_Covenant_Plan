"""The startup boundary uses no real mutex, windows, game hooks or child processes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import launcher


class StartupTests(TestCase):
    def setUp(self):
        self.logs = Path(self.enterContext(TemporaryDirectory())) / "data" / "startup.log"
        self.enterContext(patch.object(launcher, "log_path", return_value=self.logs))
        self.notify = self.enterContext(patch.object(launcher, "notify"))
        self.launch = self.enterContext(patch.object(launcher, "open_window"))
        self.retry = self.enterContext(patch.object(launcher, "restart_source"))
        self.gate = self.enterContext(patch.object(launcher, "supervisor", return_value=True))
        self.lock = self.enterContext(patch.object(launcher, "acquire", return_value=(1, False)))
        self.close = self.enterContext(patch.object(launcher, "release"))

    def test_parent_retries_first_failure_only_and_keeps_log_private(self):
        self.launch.side_effect = PermissionError(13, "private-token", r"C:\Sample\private-name\data")
        self.assertEqual(launcher.main(False, ["--from-atlas"]), 75)
        self.notify.assert_not_called()
        self.retry.assert_not_called()
        self.assertNotEqual(launcher.main(False, ["--from-atlas", "--startup-retry"]), 0)
        self.notify.assert_not_called()
        self.assertEqual(self.close.call_count, 2)
        log = self.logs.read_text("utf8")
        self.assertIn("PermissionError", log)
        self.assertIn("atlas", log)
        self.assertIn("attempt=2", log)
        self.assertNotIn("private", log)
        self.assertNotIn("Users", log)

    def test_no_restart_after_shown_or_normal_close_or_duplicate(self):
        def running(tab, shown):
            shown()
            raise RuntimeError("after ready")
        self.launch.side_effect = running
        self.assertNotEqual(launcher.main(False, []), 75)
        self.launch.side_effect = None
        self.assertEqual(launcher.main(False, []), 0)
        self.lock.return_value = (2, True)
        self.assertEqual(launcher.main(False, ["--from-atlas"]), 0)
        self.assertEqual(self.launch.call_count, 2)
        self.notify.assert_called_once()
        self.retry.assert_not_called()

    def test_unsupervised_retry_releases_singleton_first_and_preserves_flags(self):
        self.gate.return_value = False
        self.launch.side_effect = RuntimeError("transient")
        self.retry.side_effect = lambda *a: self.close.assert_called_once_with(1)
        flags = ["--from-atlas", "--recording"]
        self.assertEqual(launcher.main(True, flags), 0)
        self.retry.assert_called_once()
        self.assertTrue(self.retry.call_args.args[0])
        self.assertTrue(self.retry.call_args.args[1])
        self.assertNotEqual(launcher.main(True, flags + ["--startup-retry"]), 0)
        self.retry.assert_called_once()
        self.notify.assert_called_once()

    def test_no_mutex_or_log_directory_still_gives_one_actionable_error(self):
        self.logs.parent.write_bytes(b"file")
        self.lock.side_effect = OSError(5, "denied")
        self.assertNotEqual(launcher.main(False, ["--startup-retry"]), 0)
        self.notify.assert_called_once()
        self.assertNotIn("startup.log", self.notify.call_args.args[0])
        self.launch.assert_not_called()

    def test_oversize_log_rotates_and_never_writes_raw_exception(self):
        self.logs.parent.mkdir()
        self.logs.write_bytes(b"x" * 65536)
        self.launch.side_effect = RuntimeError("personal notes")
        launcher.main(False, [])
        self.assertLess(self.logs.stat().st_size, 2048)
        self.assertNotIn("personal", self.logs.read_text("utf8"))
