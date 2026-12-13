import json
import logging
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QListWidgetItem

from imagegopher.app import Window


class ActivityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("imagegopher.app.ROOT", root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=root))
        self.window = Window()
        self.addCleanup(self.window.close)
        self.process = self.enterContext(patch.object(self.window, "process"))

    def event(self, *values):
        self.process.canReadLine.side_effect = [True, False]
        self.process.readLine.return_value = json.dumps(values).encode()
        self.window.events()

    def test_activity_follows_logs_and_search_without_known_total(self):
        w = self.window
        self.assertEqual(w.activity_dock.windowTitle(), "Activity")
        self.assertEqual(w.dockWidgetArea(w.activity_dock), Qt.BottomDockWidgetArea)
        logging.getLogger("imagegopher.search").info("Starting search")
        w.start(action="visit")
        self.assertIn("Starting search", w.output.toPlainText())
        self.assertEqual((w.progress.minimum(), w.progress.maximum()), (0, 0))
        self.event("indexed", 0)
        w.finished(0)
        self.assertTrue(w.progress.isHidden())
        self.assertIn("Indexed 0 images", w.output.toPlainText())

    def test_download_counts_saved_and_skipped(self):
        w = self.window
        w.total = 2
        w.skipped = 0
        w.pending = {1: QListWidgetItem(), 2: QListWidgetItem()}
        w.start(action="download")
        job = json.loads(self.process.write.call_args.args[0])
        self.assertEqual((job["threads"], job["threads_per_host"]), (3, 1))
        self.assertEqual(w.progress.maximum(), 2)
        self.event("saved", 2, "image.jpg")
        self.assertEqual(list(w.pending), [1])
        self.assertEqual(w.progress.value(), 1)
        self.assertIn("1/2", w.progress_text.text())
        self.event("skipped", 1, "Non-image response: text/html", "https://example.org/image")
        self.assertIn("Skipped (Non-image response: text/html)  https://example.org/image", w.output.toPlainText())
        self.assertEqual(w.progress.value(), 2)
        self.event("downloaded", "photos")
        w.finished(0)
        self.assertIn("2/2", w.output.toPlainText())
        self.assertIn("Skipped 1", w.output.toPlainText())

    def test_download_settings_persist_and_reach_worker(self):
        self.window.download_threads.setValue(5)
        self.window.threads_per_host.setValue(2)
        self.window.settings.sync()
        reopened = Window()
        self.addCleanup(reopened.close)
        reopened.total = 7
        with patch.object(reopened, "process") as process:
            reopened.start(action="download")
            job = json.loads(process.write.call_args.args[0])
        self.assertEqual((job["threads"], job["threads_per_host"]), (5, 2))
