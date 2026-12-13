import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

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

    def row_buttons(self, index):
        rows = self.window.history_list
        return rows.itemWidget(rows.item(index)).findChildren(QPushButton)

    def test_history_entry_stays_on_one_line_at_minimum_width(self):
        query = "long search " * 20
        self.window.add_search(dict(id=22, query=query, provider="Kagi Images", created="2026-12-13 17:20"))
        rows = self.window.history_list
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.history_dock.setFixedWidth(self.window.history_dock.minimumSizeHint().width())
        self.window.show()
        self.app.processEvents()
        entry = rows.itemWidget(rows.item(0))
        labels = entry.findChildren(QLabel)
        self.assertIn(query, labels[0].toolTip())
        self.assertLess(len(labels[0].text()), len(query))
        cells = labels + self.row_buttons(0)
        for left, right in zip(cells, cells[1:]):
            self.assertLess(left.geometry().right(), right.x())
            self.assertAlmostEqual(left.geometry().center().y(), right.geometry().center().y(), delta=1)
        self.assertLess(cells[-1].geometry().right(), rows.viewport().width())

    def test_history_selection_waits_for_load(self):
        window = self.window
        self.assertEqual(window.history.currentIndex(), -1)
        self.assertEqual(window.history.placeholderText(), "Select from History")
        self.assertFalse(window.load_history.isEnabled())
        self.assertEqual(window.grid.count(), 0)
        window.query.setText("draft")
        window.history.setCurrentIndex(1)
        window.history.activated.emit(1)
        self.assertEqual(window.query.text(), "draft")
        self.assertEqual(window.grid.count(), 0)
        window.load_history.click()
        self.assertEqual(window.query.text(), "20")
        self.assertEqual(window.grid.item(0).data(Qt.UserRole), 20)
        window.history.setCurrentIndex(0)
        self.assertEqual(window.search, 20)
        self.assertEqual(window.query.text(), "20")
        window.provider.setCurrentIndex(1)
        self.assertEqual(window.history.currentIndex(), -1)
        self.assertEqual(window.grid.count(), 0)

    def test_dock_load_and_delete_track_loaded_and_pending_searches(self):
        window = self.window
        self.assertEqual(window.history_list.count(), 20)
        window.tabs.setCurrentIndex(1)
        self.row_buttons(1)[0].click()
        self.assertEqual(window.tabs.currentIndex(), 0)
        self.assertEqual(window.history.currentData(), 20)
        self.assertEqual(window.query.text(), "20")
        window.history.setCurrentIndex(0)
        self.row_buttons(0)[1].click()
        self.assertEqual(window.history.currentIndex(), -1)
        self.assertEqual(window.grid.item(0).data(Qt.UserRole), 20)
        window.history.setCurrentIndex(1)
        self.row_buttons(0)[1].click()
        self.assertEqual(window.history.currentData(), 19)
        self.assertEqual(window.grid.count(), 0)
        self.assertEqual(window.history_list.count(), 18)
        self.assertEqual(window.history.count(), 18)
        for table in ("searches", "images", "image_origins"):
            self.assertEqual(window.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 18)
        self.row_buttons(0)[0].click()
        self.assertEqual(window.search, 19)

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
        window.load_history.click()
        window.history_limit.setValue(2)
        self.assertEqual([window.history.itemData(i) for i in range(window.history.count())], [21, 20])
        self.assertEqual(window.history.currentIndex(), -1)
        self.assertEqual(window.grid.count(), 0)
        self.assertEqual(window.history_list.count(), 2)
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
        self.assertFalse(self.row_buttons(0)[0].isEnabled())
        self.assertFalse(self.row_buttons(0)[1].isEnabled())
        search = window.db.execute("""
            INSERT INTO searches(query, provider, site) VALUES('new', 'Kagi Images', 'kagi.com')
            RETURNING *""").fetchone()
        window.db.execute("INSERT INTO images(search_id, url, preview) VALUES(?, ?, X'')",
                          (search["id"], "https://example.org/new"))
        window.db.commit()
        window.add_search(search)
        window.history.setCurrentIndex(-1)
        window.finished(0)
        self.assertEqual(window.history.count(), 20)
        self.assertEqual(window.history.currentIndex(), -1)
        self.assertEqual(window.history.itemData(0), search["id"])
        self.assertEqual(window.history.itemData(19), 3)
        self.assertTrue(window.clear_history.isEnabled())

    def test_clear_removes_results_and_origins(self):
        window = self.window
        window.clear_history.click()
        self.assertEqual(window.history.count(), 0)
        self.assertEqual(window.history_list.count(), 0)
        self.assertEqual(window.grid.count(), 0)
        for table in ("searches", "images", "image_origins"):
            self.assertEqual(window.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
