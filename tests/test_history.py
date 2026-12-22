import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDockWidget, QLabel, QPushButton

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
        self.window.sites.item(0, 2).setCheckState(Qt.Checked)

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
        self.assertEqual(rows.item(0).data(Qt.UserRole + 1), 22)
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

    def reopen(self):
        self.window.close()
        self.window = Window()
        self.addCleanup(self.window.close)
        self.window.show()
        self.app.processEvents()
        return self.window

    def test_dock_positions_sizes_and_visibility_survive_restart(self):
        w = self.window
        w.show()
        self.app.processEvents()
        w.addDockWidget(Qt.RightDockWidgetArea, w.providers_dock)
        w.addDockWidget(Qt.LeftDockWidgetArea, w.downloads_dock)
        w.resizeDocks([w.providers_dock, w.downloads_dock], [330, 380], Qt.Horizontal)
        w.resizeDocks([w.providers_dock, w.downloads_dock], [381, 424], Qt.Vertical)
        w.activity_dock.hide()
        self.app.processEvents()
        before = [w.providers_dock.geometry(), w.downloads_dock.geometry()]
        self.assertEqual(len({dock.objectName() for dock in w.findChildren(QDockWidget)}), 5)
        w = self.reopen()
        self.assertEqual(w.dockWidgetArea(w.providers_dock), Qt.RightDockWidgetArea)
        self.assertEqual(w.dockWidgetArea(w.downloads_dock), Qt.LeftDockWidgetArea)
        self.assertEqual([w.providers_dock.geometry(), w.downloads_dock.geometry()], before)
        self.assertTrue(w.activity_dock.isHidden())
        self.assertFalse(w.activity_dock.toggleViewAction().isChecked())

    def test_dock_tab_groups_survive_restart_and_remain_switchable(self):
        w = self.window
        w.show()
        w.tabifyDockWidget(w.providers_dock, w.history_dock)
        w.tabifyDockWidget(w.downloads_dock, w.profiles)
        w.history_dock.raise_()
        w.profiles.raise_()
        self.app.processEvents()
        w = self.reopen()
        for first, second in ((w.providers_dock, w.history_dock), (w.downloads_dock, w.profiles)):
            self.assertEqual(w.tabifiedDockWidgets(first), [second])
            self.assertEqual(w.tabifiedDockWidgets(second), [first])
            self.assertFalse(second.visibleRegion().isEmpty())
            first.raise_()
            self.app.processEvents()
            self.assertFalse(first.visibleRegion().isEmpty())
            self.assertTrue(second.visibleRegion().isEmpty())
            second.raise_()
            self.app.processEvents()
            self.assertFalse(second.visibleRegion().isEmpty())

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
        self.assertIsNone(reopened.search)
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
        reopened.sites.item(0, 2).setCheckState(Qt.Unchecked)
        rows.itemWidget(rows.item(0)).findChildren(QPushButton)[0].click()
        self.assertEqual(reopened.grid.count(), 1)
        self.assertTrue(reopened.grid.item(0).isHidden())
        reopened.sites.item(0, 2).setCheckState(Qt.Checked)
        self.assertFalse(reopened.grid.item(0).isHidden())

    def test_only_history_restores_a_search(self):
        window = self.window
        self.assertEqual(set(window.search_tab.findChildren(QComboBox)), {window.provider, window.layout_mode})
        self.assertNotIn("Load", [button.text() for button in window.tabs.findChildren(QPushButton)])
        window.query.setText("draft")
        window.history_filter.setText("20")
        self.assertEqual(window.query.text(), "draft")
        self.assertEqual(window.grid.count(), 0)
        restore, delete = self.row_buttons(1)
        self.assertEqual(restore.toolTip(), "Load history entry and results")
        self.assertEqual(restore.accessibleName(), restore.toolTip())
        icon = restore.icon().pixmap(32).toImage()
        self.assertFalse(icon.isNull())
        self.assertEqual(icon.pixelColor(0, 0).alpha(), 0)
        self.assertTrue(any(icon.pixelColor(x, 16).alpha() for x in range(32)))
        self.assertEqual(delete.accessibleName(), "Delete")
        with patch.object(window, "start") as start:
            restore.click()
            start.assert_not_called()
        self.assertEqual(window.query.text(), "20")
        self.assertEqual(window.grid.item(0).data(Qt.UserRole), 20)
        self.assertEqual(window.search, 20)
        window.provider.setCurrentIndex(1)
        self.assertIsNone(window.search)
        self.assertEqual(window.grid.count(), 0)

    def test_dock_load_and_delete_track_saved_search_ids(self):
        window = self.window
        self.assertEqual(window.history_list.count(), 20)
        window.edit_provider("kagi.com")
        self.assertIs(window.tabs.currentWidget(), window.provider_tabs["kagi.com"])
        window.tabs.tabBar().moveTab(0, 2)
        self.row_buttons(1)[0].click()
        self.assertIs(window.tabs.currentWidget(), window.search_tab)
        self.assertEqual(window.search, 20)
        self.assertEqual(window.query.text(), "20")
        self.row_buttons(0)[1].click()
        self.assertEqual(window.search, 20)
        self.assertEqual(window.grid.item(0).data(Qt.UserRole), 20)
        self.row_buttons(0)[1].click()
        self.assertIsNone(window.search)
        self.assertEqual(window.grid.count(), 0)
        self.assertEqual(window.history_list.count(), 18)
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
            self.assertEqual(isolated.history_list.count(), 0)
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
        self.assertEqual(reopened.history_list.count(), 2)
        self.assertEqual(reopened.path.text(), "personal")

    def test_limit_keeps_newest_searches_and_persists(self):
        window = self.window
        self.assertEqual(window.history_limit.value(), 20)
        self.assertEqual(window.history_list.count(), 20)
        self.row_buttons(19)[0].click()
        self.assertEqual(window.search, 2)
        window.history_limit.setValue(2)
        self.assertEqual([window.history_list.item(i).data(Qt.UserRole + 1) for i in range(window.history_list.count())], [21, 20])
        self.assertIsNone(window.search)
        self.assertEqual(window.grid.count(), 0)
        self.assertEqual(window.history_list.count(), 2)
        window.settings.sync()
        reopened = Window()
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.history_limit.value(), 2)
        self.assertEqual(reopened.history_list.count(), 2)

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
        window.discovery.finished(0)
        self.assertEqual(window.history_list.count(), 20)
        self.assertIsNone(window.search)
        self.assertEqual(window.history_list.item(0).data(Qt.UserRole + 1), search["id"])
        self.assertEqual(window.history_list.item(19).data(Qt.UserRole + 1), 3)
        self.assertTrue(window.clear_history.isEnabled())

    def test_clear_removes_results_and_origins(self):
        window = self.window
        window.clear_history.click()
        self.assertEqual(window.history_list.count(), 0)
        self.assertEqual(window.grid.count(), 0)
        for table in ("searches", "images", "image_origins"):
            self.assertEqual(window.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
