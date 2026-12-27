import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from capture import APP_DIR, route_home


class RouteHomeTests(unittest.TestCase):
    def test_default_and_invalid_home(self):
        self.assertEqual(route_home(None), APP_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            for value in ("", ".", tmp):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    route_home(value)

    def test_external_materials_keep_program_resources(self):
        with tempfile.TemporaryDirectory(prefix="路线 包") as tmp:
            (Path(tmp) / "data").mkdir()
            subprocess.run(
                [sys.executable, "-B", "-c", """
from pathlib import Path
from unittest.mock import patch
import os
import capture, web_launcher, replay_route
from launch_controller import LaunchController
home = Path(os.environ['DS3_ROUTE_HOME']).resolve()
with patch('launch_controller.Recorder'):
    controller = LaunchController('test')
assert controller.settings_path == home / 'settings.json'
assert controller.data_root == capture.DATA == home / 'data'
assert capture.APP_DIR == Path.cwd().resolve() != home
assert web_launcher.UI == capture.APP_DIR / 'ui'
assert replay_route.CONCORD_PICKUP_NAME.parent == capture.APP_DIR / 'assets'
"""],
                cwd=APP_DIR, env=dict(os.environ, DS3_ROUTE_HOME=tmp), check=True,
            )
