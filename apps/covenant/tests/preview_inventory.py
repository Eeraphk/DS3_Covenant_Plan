"""Local UI fixture for python -m tests.preview_inventory [--compact].

No hotkeys, game, real saves, recordings or persistent ledger. Only the
quantity dialog and its controls have working commands in this window.
"""

from pathlib import Path
from queue import Queue
import sys
import time
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from launch_controller import LaunchController
from tests.test_atlas_inventory import report, rows
from web_launcher import WebBridge, dark_title_bar, render_document


class FixtureBridge(WebBridge):
    _result = None

    def checked(self, tests, message):
        self._result = (tests, message)

    def _process_commands(self):
        super()._process_commands()
        if self._result is not None or (self._deadline and time.monotonic() > self._deadline):
            self._close_requested.set()

    def _dispatch(self, action, value):
        if action == "fixture_handoff":
            copy = report()
            copy["players"] = copy["players"][:1]
            self._controller.accept_atlas(copy, "sunlight")
        elif action in ("counts_open", "counts_cancel", "inventory_preview", "farm_counts", "unlimited_single"):
            super()._dispatch(action, value)


def preview():
    import webview

    recorder = Mock(busy=False, control_queue=Queue())
    data = report()
    slot = data["players"][0]["rows"]
    slot["sunlight"].update(bag=27, box=60)
    slot["tongue"].update(bag=1, box=2, done=1, needed=0)
    slot["swordgrass"].update(bag=99, box=600)
    starter = rows()
    starter["sunlight"].update(target=120)
    starter["shackle"].update(target=0)
    stock = Mock(report=data, error=None)
    stock.finished.is_set.return_value = True
    compact = "--compact" in sys.argv
    verify = "--verify" in sys.argv
    with TemporaryDirectory() as root, patch("launch_controller.Recorder", return_value=recorder), \
            patch("launch_controller.BASE", Path(root)), patch("launch_controller.DATA", Path(root)), \
            patch("launch_controller.latest_replay", return_value=None), \
            patch("launch_controller.StockPreview", return_value=stock):
        c = LaunchController("test")
        c.farm_progress.edit(starter)
        bridge = FixtureBridge(c, None)
        document = render_document()
        if verify:
            test = Path(__file__).with_name("inventory_view.js").read_text(encoding="utf-8")
            document = document.replace("</body>", "<script>" + test + "</script></body>")
        bridge._deadline = time.monotonic() + 25 if verify else None
        window = webview.create_window("誓约胜利之剑 · 模拟库存", html=document, js_api=bridge, hidden=verify,
                                       width=700 if compact else 1060, height=540 if compact else 730,
                                       min_size=(700, 540), background_color="#0d0c0e", text_select=True)
        bridge._attach(window)
        window.events.before_show += dark_title_bar
        webview.start(bridge._run, gui="edgechromium", debug=False)
        bridge._cleanup()
        if verify:
            assert bridge._result, "No response from the embedded fixture"
            passed, error = bridge._result
            print(len(passed), "WebView2 checks passed", passed[-2:])
            assert not error, error
            assert c.farm_progress.snapshot()[0][1]["remaining"] == 80


if __name__ == "__main__":
    preview()
