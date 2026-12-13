import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from imagegopher.app import Window
from imagegopher.library import ENABLED, library


class HistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("imagegopher.app.ROOT", root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=root))
        db = library(root)
        for key in range(1, 22):
            db.execute("INSERT INTO searches(id, query, provider) VALUES(?, ?, ?)",
                       (key, str(key), ENABLED))
            db.execute("INSERT INTO images(id, search_id, url, preview) VALUES(?, ?, ?, X'')",
                       (key, key, "https://example.org/image"))
            db.execute("INSERT INTO image_origins(image_id, site) VALUES(?, 'kagi.com')", (key,))
        db.commit()
        db.close()
        self.window = Window()
        self.addCleanup(self.window.close)
        self.window.sites.item(0, 0).setCheckState(Qt.Checked)

    def test_no_profile_isolates_settings_history_and_browser(self):
        self.window.history_limit.setValue(2)
        self.window.path.setText("personal")
        self.window.settings.sync()
        with patch("imagegopher.app.user_config_path") as config:
            isolated = Window(no_profile=True)
            self.assertEqual(isolated.history_limit.value(), 20)
            self.assertEqual(isolated.history.count(), 0)
            self.assertEqual(isolated.query.text(), "")
            self.assertEqual(isolated.path.text(), "")
            self.assertEqual(isolated.profiles.base, isolated.root / "profiles")
            self.assertTrue(isolated.profiles.path.isReadOnly())
            isolated.history_limit.setValue(7)
            self.assertEqual(isolated.settings.value("history_limit", 20), 7)
            isolated.close()
            self.assertFalse(isolated.root.exists())
            config.assert_not_called()

        reopened = Window()
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.history_limit.value(), 2)
        self.assertEqual(reopened.history.count(), 2)
        self.assertEqual(reopened.path.text(), "personal")

    def test_limit_keeps_newest_searches_and_persists(self):
        window = self.window
        self.assertEqual(window.history_limit.value(), 20)
        self.assertEqual(window.history.count(), 20)
        window.history.setCurrentIndex(19)
        window.history_limit.setValue(2)
        self.assertEqual([window.history.itemData(i) for i in range(window.history.count())], [21, 20])
        self.assertEqual(window.grid.item(0).data(Qt.UserRole), window.history.currentData())
        window.settings.sync()
        reopened = Window()
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.history_limit.value(), 2)
        self.assertEqual(reopened.history.count(), 2)

    def test_completed_search_evicts_oldest_entry(self):
        window = self.window
        window.action = "visit"
        window.done = "Indexed 1 images"
        window.stopping = False
        window.controls(True)
        self.assertFalse(window.clear_history.isEnabled())
        self.assertFalse(window.history_limit.isEnabled())
        search = window.db.execute("""
            INSERT INTO searches(query, provider, site) VALUES('new', 'Kagi Images', 'kagi.com')
            RETURNING *""").fetchone()
        window.db.execute("INSERT INTO images(search_id, url, preview) VALUES(?, ?, X'')",
                          (search["id"], "https://example.org/new"))
        window.db.commit()
        window.add_search(search)
        window.history.setCurrentIndex(0)
        window.finished(0)
        self.assertEqual(window.history.count(), 20)
        self.assertEqual(window.history.currentData(), search["id"])
        self.assertEqual(window.history.itemData(19), 3)
        self.assertTrue(window.clear_history.isEnabled())

    def test_clear_removes_results_and_origins(self):
        window = self.window
        window.clear_history.click()
        self.assertEqual(window.history.count(), 0)
        self.assertEqual(window.grid.count(), 0)
        for table in ("searches", "images", "image_origins"):
            self.assertEqual(window.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
