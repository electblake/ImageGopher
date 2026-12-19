import hashlib
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QThreadPool
from PySide6.QtWidgets import QApplication

from imagegopher.app import Window


class UpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = Window(no_profile=True)
        self.window.show()
        self.addCleanup(self.close_window)
        menu = self.window.menuBar().actions()[-1].menu()
        self.assertEqual(menu.title(), "&Help")
        menu.actions()[0].trigger()
        self.dialog = self.window.updates
        self.assertTrue(self.dialog.isVisible())
        self.dialog.current = "0.9.0"

    def close_window(self):
        if self.window.isVisible():
            self.window.close()

    def click(self, button):
        button.click()
        QThreadPool.globalInstance().waitForDone()
        self.app.processEvents()

    def test_current_and_older_releases(self):
        for tag in ("v0.9.0", "v0.8.9"):
            with patch("imagegopher.updates.latest_release", return_value={"tag_name": tag}):
                self.click(self.dialog.check)
            self.assertIn("up to date", self.dialog.status.text())
            self.assertFalse(self.dialog.download.isEnabled())
            self.assertFalse(self.dialog.install.isEnabled())

    def test_pause_and_stop_update_check(self):
        dialog = self.dialog
        with patch("imagegopher.updates.QThreadPool") as pool:
            dialog.check.click()
            self.assertFalse(dialog.queue.isHidden())
            self.assertNotIn("%", dialog.progress.text())
            self.assertIn("Checking GitHub", dialog.progress.text())
            dialog.queue.pause.click()
            self.assertFalse(dialog.running.is_set())
            self.assertEqual(dialog.queue.pause.text(), "Resume")
            dialog.queue.stop.click()
            self.assertTrue(dialog.running.is_set())
            with patch("imagegopher.updates.latest_release", return_value={"tag_name": "v0.9.0"}):
                pool.globalInstance.return_value.start.call_args.args[0]()
            self.assertTrue(dialog.queue.isHidden())
            self.assertEqual(dialog.status.text(), "Stopped")
            self.assertFalse(dialog.install.isEnabled())

    def test_download_and_quit(self):
        dialog = self.dialog
        data = b"installer" * 40000
        asset = dict(name="ImageGopher-0.10.0-Setup.exe", size=len(data),
                     digest="sha256:" + hashlib.sha256(data).hexdigest(),
                     browser_download_url="https://example.com/setup.exe")
        release = {"tag_name": "v0.10.0", "assets": [{"name": "other"}, asset]}
        with patch("imagegopher.updates.latest_release", return_value=release):
            self.click(dialog.check)
        self.assertTrue(dialog.download.isEnabled())
        self.assertFalse(dialog.install.isEnabled())
        folder = self.enterContext(TemporaryDirectory())
        with patch("imagegopher.updates.mkdtemp", return_value=folder), \
             patch("imagegopher.updates.urlopen", return_value=BytesIO(data)):
            self.click(dialog.download)
        self.assertEqual(dialog.progress.value(), dialog.progress.maximum())
        self.assertTrue(dialog.progress.text().startswith("100%   Downloading update"))
        self.assertEqual(dialog.path.read_bytes(), data)
        self.assertTrue(dialog.install.isEnabled())
        with patch("imagegopher.updates.install_after_exit") as launch:
            dialog.install.click()
        launch.assert_called_once_with(dialog.path)
        self.assertFalse(self.window.isVisible())

    def test_digest_mismatch_disables_install(self):
        self.dialog.asset = {"digest": "sha256:abc"}
        self.dialog.show_download(Path("setup.exe"), "sha256:def")
        self.assertFalse(self.dialog.install.isEnabled())
