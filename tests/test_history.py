import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from imagegopher.app import Window
from imagegopher.library import library
from imagegopher.provider import ENABLED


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
        self.assertEqual(len(labels), 3)
        self.assertEqual(labels[0].toolTip(), f"{query} — 2026-12-13 17:20")
        self.assertEqual(self.window.history.itemText(0), labels[0].toolTip())
        self.assertLess(len(labels[0].text()), len(query))
        cells = labels + self.row_buttons(0)
        for left, right in zip(cells, cells[1:]):
            self.assertLess(left.geometry().right(), right.x())
            self.assertAlmostEqual(left.geometry().center().y(), right.geometry().center().y(), delta=1)
        self.assertLess(cells[-1].geometry().right(), rows.viewport().width())

    def test_every_workflow_uses_the_same_history_columns(self):
        window = self.window
        window.db.executemany("""
            INSERT INTO scans(capability, operation, query, inputs, urls, supported)
            VALUES(?, ?, ?, '["https://example.org/"]', '["a","b"]', '["a"]')""",
            [("Links", "Check", "Photos"), ("Forums", "Viper", "Photos")])
        window.db.commit()
        window.setAttribute(Qt.WA_DontShowOnScreen)
        window.show()
        rows = window.history_list
        for tab, title, count in [(window.search_tab, "21", "1"), (window.links, "Photos", "1"),
                                  (window.forums, "Photos", "2")]:
            window.tabs.setCurrentWidget(tab)
            self.app.processEvents()
            headers = window.history_dock.widget().findChildren(QLabel, options=Qt.FindDirectChildrenOnly)
            self.assertEqual([label.text() for label in headers], ["Query / URL", "Results", "When", "History limit"])
            query, results, age = rows.itemWidget(rows.item(0)).findChildren(QLabel)
            self.assertEqual(query.toolTip(), f"{title} — {age.toolTip()}")
            self.assertEqual(results.text(), count)
            self.assertEqual(results.width(), headers[1].width())
            self.assertEqual(age.width(), headers[2].width())

    def test_saved_gallery_lists_move_to_links(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        db = library(root)
        db.executescript("""
            PRAGMA user_version = 1;
            INSERT INTO scans(capability, operation, query, inputs, urls)
            VALUES('Galleries', 'Find', '', '["profile"]', '["gallery"]');
        """)
        db.close()
        db = library(root)
        self.addCleanup(db.close)
        row, = db.execute("SELECT capability, operation, inputs, urls FROM scans")
        self.assertEqual(tuple(row), ("Links", "Scan", '["profile"]', '["gallery"]'))

    def test_search_limits_persist_across_restarts(self):
        self.assertEqual(self.window.limit.value(), 500)
        self.assertEqual(self.window.total_limit.value(), 1500)
        self.window.limit.setValue(125)
        self.window.total_limit.setValue(350)
        self.window.settings.sync()
        reopened = Window()
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.limit.value(), 125)
        self.assertEqual(reopened.total_limit.value(), 350)
        with patch.object(reopened, "start") as start:
            reopened.query.setText("flowers")
            reopened.start_visit()
        self.assertEqual(start.call_args.kwargs["limit"], 125)
        self.assertEqual(start.call_args.kwargs["total_limit"], 350)

    def test_query_typeahead_shares_recent_strings_across_tabs_and_restarts(self):
        window = self.window
        self.assertEqual(window.links.query.completer().model().stringList()[0], "21")
        with patch.object(window, "start"):
            window.query.setText("  Summer sky  ")
            window.start_visit()
            window.links.query.setText("Summer lake")
            window.start_download_links(["https://example.org/photo.jpg"])
            self.assertEqual(window.query.text(), "Summer lake")
            window.query.setText("Summer sky")
            window.start_visit()
            window.links.query.setText("  ")
            window.start_download_links(["https://example.org/photo.jpg"])
        window.history_limit.setValue(2)
        window.settings.sync()
        reopened = Window()
        self.addCleanup(reopened.close)
        reopened.show()
        for index, field in enumerate((reopened.query, reopened.links.query)):
            reopened.tabs.setCurrentIndex(index)
            field.setFocus()
            self.app.processEvents()
            completer = field.completer()
            field.clear()
            QTest.keyClicks(field, "suM")
            self.assertEqual(completer.completionCount(), 2)
            self.assertEqual(completer.currentCompletion(), "Summer sky")
            QTest.keyClicks(field, "mer l")
            self.assertEqual(completer.currentCompletion(), "Summer lake")
            self.assertTrue(completer.popup().isVisible())
            QTest.keyClick(completer.popup(), Qt.Key_Down)
            QTest.keyClick(completer.popup(), Qt.Key_Return)
            self.assertEqual(field.text(), "Summer lake")
            self.assertEqual(reopened.query.text(), reopened.links.query.text())
        self.assertEqual(reopened.history.currentIndex(), -1)
        reopened.tabs.setCurrentWidget(reopened.search_tab)
        reopened.clear_history.click()
        self.assertEqual(reopened.query_history.rowCount(), 0)

    def test_filter_matches_substrings_and_keeps_row_actions(self):
        window = self.window
        rows = window.history_list
        window.add_search(dict(id=22, query="Summer Sky", provider="Kagi Images", created="2025-01-01"))
        window.history_filter.setText("MER s")
        self.assertFalse(rows.item(0).isHidden())
        self.assertTrue(rows.item(1).isHidden())
        window.history_filter.clear()
        self.assertFalse(rows.item(1).isHidden())
        entry = rows.itemWidget(rows.item(1))
        self.assertEqual(entry.findChild(QLabel, "results").text(), "1")
        self.assertTrue(rows.itemWidget(rows.item(0)).findChild(QLabel, "age").text().endswith(" ago"))
        window.history_filter.setText("20")
        self.row_buttons(2)[0].click()
        self.assertEqual(window.search, 20)

    def test_scan_survives_restart_and_history_is_separate(self):
        window = self.window
        links = window.links
        links.input.setPlainText("https://example.org/page")
        links.query.setText("Winter")
        urls = ["https://example.org/1.jpg", "https://imx.to/i/abc"]
        links.show_scanned(urls)
        window.save_scan("scanned", urls, links.query.text(), links.inputs)
        window.history_limit.setValue(1)
        window.settings.sync()
        reopened = Window()
        self.addCleanup(reopened.close)
        reopened.tabs.setCurrentWidget(reopened.links)
        rows = reopened.history_list
        self.assertEqual(rows.count(), 1)
        with patch.object(reopened, "start") as start:
            rows.itemWidget(rows.item(0)).findChildren(QPushButton)[0].click()
            start.assert_not_called()
        self.assertEqual(reopened.links.query.text(), "Winter")
        self.assertEqual(reopened.links.inputs, links.inputs)
        self.assertEqual(reopened.links.selected(), urls)
        reopened.links.host_filters["imx.to"].click()
        self.assertEqual(reopened.links.selected(), urls[:1])
        reopened.clear_history.click()
        self.assertEqual(rows.count(), 0)
        reopened.tabs.setCurrentWidget(reopened.search_tab)
        self.assertEqual(rows.count(), 1)
        reopened.sites.item(0, 0).setCheckState(Qt.Unchecked)
        reopened.load_search(0)
        self.assertEqual(reopened.grid.count(), 1)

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
        window.edit_provider("kagi.com")
        self.assertIs(window.tabs.currentWidget(), window.provider_tabs["kagi.com"])
        window.tabs.tabBar().moveTab(0, 2)
        self.row_buttons(1)[0].click()
        self.assertIs(window.tabs.currentWidget(), window.search_tab)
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
        with patch.object(window.discovery, "start_worker"):
            window.start(action="visit")
        window.discovery.done = "Indexed 1 images"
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
        window.discovery.finished(0)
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
