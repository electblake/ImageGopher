import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QHeaderView, QMessageBox, QPushButton, QSpinBox, QTabBar, QToolButton

from imagegopher.app import ProfileName, ProviderDialog, Window
from imagegopher.backend.browser import open_browser, open_results, paced_results
from imagegopher.library import library
from imagegopher.provider import (AUTOMATIC, BING, BUNKR, ENABLED, EROME, FAMOUSBOARD, FORUM_ONLY,
                                  GOOGLE, IMGUR, KAGI, LISTAL, PICTOA, PORNGIFPIC, REDGIFS,
                                  SCROLLLER, SITES, TUMBLR, VIPER, WEB, YANDEX)
from imagegopher.provider.base import BaseProvider, ForumProvider, SearchProvider
from imagegopher.provider.google import google_results
from imagegopher.provider.registry import PROVIDERS
from imagegopher.worker import download, visit


class ProviderTests(unittest.TestCase):
    def test_registered_provider_capabilities(self):
        searches = AUTOMATIC | {WEB}
        forums = FORUM_ONLY | {VIPER, FAMOUSBOARD, EROME, IMGUR, REDGIFS, TUMBLR}
        for name, provider in PROVIDERS.items():
            with self.subTest(provider=name):
                self.assertIsInstance(provider, BaseProvider)
                self.assertEqual(provider.supports_search, name in searches)
                self.assertEqual(provider.supports_forums, name in forums)
                self.assertEqual(provider.supports_search, isinstance(provider, SearchProvider))
                self.assertEqual(provider.supports_forums, isinstance(provider, ForumProvider))

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def click_header(self, table, column):
        header = table.horizontalHeader()
        x = header.sectionViewportPosition(column) + header.sectionSize(column) // 2
        QTest.mouseClick(header.viewport(), Qt.LeftButton, pos=QPoint(x, header.height() // 2))

    def test_provider_sort_cycle_and_live_changes(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        table = window.sites
        window.add_site("www.google.com")
        window.show()
        self.app.processEvents()

        def sites():
            return [table.item(i, 0).data(Qt.UserRole) for i in range(table.rowCount())]

        self.click_header(table, 0)
        window.add_site("viper.to")
        original = list(window.added_sites)
        self.assertEqual(sites(), ["www.google.com", "kagi.com", "viper.to"])
        self.click_header(table, 0)
        self.assertEqual(sites(), ["viper.to", "kagi.com", "www.google.com"])
        self.click_header(table, 0)
        self.assertEqual(sites(), original)
        window.set_last_used("kagi.com", (date.today() - timedelta(days=10)).isoformat())
        self.click_header(table, 1)
        window.set_last_used("viper.to", (date.today() - timedelta(days=2)).isoformat())
        self.assertEqual(sites(), ["viper.to", "kagi.com", "www.google.com"])
        self.click_header(table, 2)
        self.assertEqual(sites()[0], "viper.to")
        self.assertEqual(list(window.added_sites), original)
        self.assertEqual(json.loads(window.settings.values["providers/added"]), original)

    def test_upgrade_and_restart_preserve_independent_jobs(self):
        self.enterContext(patch("imagegopher.app.ROOT", self.root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=self.root))
        site = "imgur.com"
        settings = QSettings(str(self.root / "settings.ini"), QSettings.IniFormat)
        settings.setValue("providers/added", json.dumps([site]))
        settings.setValue("enabled/" + site, True)
        settings.sync()
        window = Window()
        row = window.added_sites[site]
        self.assertEqual(set(row.jobs), {"Search", "Links", "Forums", "Videos"})
        self.assertTrue(all(row.enabled(job) for job in row.jobs))
        row.jobs["Search"].setCheckState(Qt.Unchecked)
        row.jobs["Videos"].setCheckState(Qt.Unchecked)
        row.jobs["Links"].setCheckState(Qt.Unchecked)
        window.auto_enable.click()
        window.links.input.setPlainText("https://imgur.com/a/example")
        window.close()
        reopened = Window()
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.selected_hosts(), [])
        self.assertEqual(reopened.enabled_forums(), {site: IMGUR})
        self.assertFalse(reopened.provider_settings(site)["videos"])
        self.assertIn(site, reopened.link_download_options(False)["sites"])
        reopened.added_sites[site].jobs["Forums"].setCheckState(Qt.Unchecked)
        self.assertEqual(reopened.enabled_forums(), {})
        self.assertIn(site, reopened.link_download_options(False)["sites"])

    def test_results_follow_grid_filters_and_history_origins(self):
        w = Window(no_profile=True)
        self.addCleanup(w.close)
        sites = ("kagi.com", "www.flickr.com")
        w.add_site(sites[1])
        for site in sites:
            w.added_sites[site].jobs["Search"].setCheckState(Qt.Checked)

        def counts():
            return [w.added_sites[site].results.data(Qt.DisplayRole) for site in sites]

        w.db.execute("INSERT INTO searches(id, provider, query) VALUES(1, ?, 'spring')", (ENABLED,))
        for key in range(11):
            w.db.execute("INSERT INTO images(id,search_id,url,width,height,preview) VALUES(?,1,?,?,500,X'')",
                         (key, f"https://cdn.example/{key}.jpg", 100 if key == 0 else 500))
            w.db.execute("INSERT INTO image_origins(image_id, site) VALUES(?,?)", (key, sites[key >= 8]))
        w.db.commit()
        w.load_search(1)
        self.assertEqual(counts(), [8, 3])
        w.grid.selectAll()
        search = w.added_sites[sites[0]].jobs["Search"]
        search.setCheckState(Qt.Unchecked)
        self.assertEqual(counts(), [0, 3])
        self.assertEqual(len(w.grid.selectedItems()), 3)
        search.setCheckState(Qt.Checked)
        self.assertEqual(counts(), [8, 3])
        w.width_filter.minimum.click()
        search.setCheckState(Qt.Unchecked)
        search.setCheckState(Qt.Checked)
        self.assertEqual(counts(), [7, 3])
        self.assertEqual(w.query.text(), "spring")
        self.assertEqual(w.search, 1)
        w.tabs.setCurrentWidget(w.links)
        w.links.show_scanned(["https://www.flickr.com/a", "https://photos.flickr.com/b"])
        self.assertEqual(counts(), [0, 2])
        w.links.results.item(0, 0).setCheckState(Qt.Unchecked)
        self.assertEqual(counts(), [0, 2])
        w.links.host_filters["flickr.com"].click()
        self.assertEqual(counts(), [0, 0])
        w.tabs.setCurrentWidget(w.forums)
        w.forums.show_results([("https://kagi.com/a", "spring"), ("https://kagi.com/b", "winter")])
        self.assertEqual(counts(), [1, 0])
        w.forums.filter_titles.click()
        self.assertEqual(counts(), [2, 0])
        w.tabs.setCurrentWidget(w.search_tab)
        self.assertEqual(counts(), [7, 3])
        w.clear_search()
        self.assertEqual(counts(), [0, 0])

    def test_provider_feature_filter(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        combo = window.feature_filter
        table = window.sites

        def visible():
            return {site for site, row in window.added_sites.items()
                    if not table.isRowHidden(row.host.row())}

        window.add_site("viper.to")
        window.added_sites["kagi.com"].jobs["Search"].setCheckState(Qt.Checked)
        self.assertEqual(combo.currentIndex(), -1)
        self.assertEqual(visible(), {"kagi.com", "viper.to"})
        combo.setCurrentText("Forums")
        window.add_site("www.flickr.com")
        self.assertEqual(visible(), {"viper.to"})
        table.horizontalHeader().setSortIndicator(0, Qt.DescendingOrder)
        self.assertEqual(visible(), {"viper.to"})
        combo.setCurrentText("Links")
        self.assertEqual(visible(), {"viper.to", "www.flickr.com"})
        combo.setCurrentText("Search")
        self.assertEqual(visible(), {"kagi.com", "www.flickr.com"})
        combo.setCurrentText("Video")
        self.assertEqual(visible(), {"www.flickr.com"})
        self.assertIn("kagi.com", window.enabled)
        combo.setCurrentText("All features")
        self.assertEqual(combo.currentIndex(), -1)
        self.assertEqual(visible(), set(window.added_sites))

    def test_manage_sort_preserves_filter_and_actions(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        dialog = ProviderDialog(window)
        dialog.show()
        self.app.processEvents()
        table = dialog.table
        dialog.search.setText("google")
        for column in range(4):
            for reverse in (False, True, None):
                self.click_header(table, column)
                rows = range(table.rowCount())
                hosts = [table.item(i, 1).text() for i in rows]
                self.assertEqual([hosts[i] for i in rows if not table.isRowHidden(i)], ["www.google.com"])
                for i in rows:
                    self.assertIs(table.cellWidget(i, 3), dialog.buttons[hosts[i]])
                if reverse is None:
                    self.assertEqual(hosts, list(window.catalog))
                else:
                    values = [(table.item(i, 0).text().casefold(), hosts[i],
                               table.item(i, 2).data(Qt.AccessibleTextRole),
                               table.cellWidget(i, 3).text())[column] for i in rows]
                    self.assertEqual(values, sorted(values, reverse=reverse))
        self.click_header(table, 3)
        dialog.buttons["www.google.com"].click()
        actions = [table.cellWidget(i, 3).text() for i in range(table.rowCount())]
        self.assertEqual(actions, sorted(actions))
        self.assertIn("www.google.com", window.added_sites)

    def test_manage_providers_filters_and_updates_membership_and_search(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        self.assertEqual(window.sites.rowCount(), 1)
        self.assertEqual(window.sites.item(0, 0).text(), "kagi.com")
        window.manage_providers.click()
        dialog = window.findChild(ProviderDialog)
        table = dialog.table
        self.assertEqual(table.rowCount(), len(SITES))
        for query in ("GOOGLE IM", "gle.co"):
            dialog.search.setText(query)
            i, = [r for r in range(table.rowCount()) if not table.isRowHidden(r)]
            self.assertEqual(table.item(i, 0).text(), GOOGLE)
        action = table.cellWidget(i, 3)
        self.assertEqual(action.text(), "Add")
        action.click()
        self.assertEqual(action.text(), "Remove")
        self.assertEqual(window.sites.rowCount(), 2)
        item = window.sites.item(1, 0)
        self.assertEqual(item.text(), "google.com")
        self.assertEqual(item.data(Qt.UserRole), "www.google.com")
        window.sites.item(item.row(), 2).setCheckState(Qt.Checked)
        self.assertEqual(window.selected_hosts(), ["www.google.com"])
        window.sites.item(item.row(), 2).setCheckState(Qt.Unchecked)
        self.assertEqual(window.selected_hosts(), [])
        self.assertEqual(action.text(), "Remove")
        window.edit_provider(item.data(Qt.UserRole))
        window.tabs.currentWidget().findChild(QSpinBox).setValue(45000)
        window.sites.item(item.row(), 2).setCheckState(Qt.Checked)
        action.click()
        self.assertEqual(window.provider_tabs, {})
        self.assertEqual(window.selected_hosts(), [])
        self.assertEqual(window.sites.rowCount(), 1)
        self.assertEqual(dialog.search.text(), "gle.co")
        self.assertEqual(action.text(), "Add")
        action.click()
        self.assertEqual(window.selected_hosts(), ["www.google.com"])
        self.assertEqual(window.provider_settings("www.google.com")["timeout"], 45000)
        dialog.search.clear()
        self.assertFalse(any(table.isRowHidden(r) for r in range(table.rowCount())))
        dialog.close()

    def test_bulk_actions_update_all_providers_even_when_filtered(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        dialog = ProviderDialog(window)
        dialog.search.setText("google")
        window.added_sites["kagi.com"].jobs["Search"].setCheckState(Qt.Checked)
        for _ in range(2):
            dialog.add_all.click()
            self.assertEqual(set(window.added_sites), set(window.catalog))
            self.assertEqual(window.sites.rowCount(), len(window.catalog))
            self.assertEqual(window.selected_hosts(), ["kagi.com"])
            self.assertEqual({b.text() for b in dialog.buttons.values()}, {"Remove"})
        for _ in range(2):
            dialog.remove_all.click()
            self.assertEqual(window.sites.rowCount(), 0)
            self.assertEqual(window.selected_hosts(), [])
            self.assertEqual({b.text() for b in dialog.buttons.values()}, {"Add"})
        self.assertEqual(dialog.search.text(), "google")

    def test_supported_jobs_have_checkboxes_in_providers_and_icons_in_catalog(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        window.save_web_site("example.org", "https://example.org/photos")
        dialog = ProviderDialog(window)
        for i in range(dialog.table.rowCount()):
            site = dialog.table.item(i, 1).text()
            if site not in window.added_sites:
                dialog.buttons[site].click()
            workflows = {
                "www.flickr.com": "Search, Links, Video",
                "viper.to": "Links, Forums",
                "www.famousboard.com": "Links, Forums",
                "forum.phun.org": "Forums",
                "www.imagefap.com": "Links, Forums",
                "www.pictoa.com": "Links, Forums",
                "pinterest.com": "Links, Forums, Video",
                "www.redgifs.com": "Search, Links, Forums, Video",
                "www.erome.com": "Search, Links, Forums, Video",
                "imgur.com": "Search, Links, Forums, Video",
                "www.deviantart.com": "Search, Links",
                "www.porngifpic.com": "Search, Links",
                "www.tumblr.com": "Search, Links, Forums, Video",
                "www.bellazon.com": "Links, Forums",
                "www.listal.com": "Links, Forums",
                "bunkr.cr": "Links, Forums",
                "scrolller.com": "Links, Forums, Video",
                "www.reddit.com": "Links, Forums, Video",
            }.get(site, "Search")
            row = window.added_sites[site].host.row()
            details = f"{window.catalog[site][0]}\n{site}\nSupports: {workflows}"
            self.assertEqual(dialog.buttons[site].toolTip(), details)
            item = dialog.table.item(i, 2)
            self.assertEqual(item.data(Qt.UserRole), workflows.split(", "))
            icons = dialog.table.itemDelegateForColumn(2).icons
            for workflow in item.data(Qt.UserRole):
                self.assertFalse(icons[workflow].pixmap(16).isNull())
            self.assertEqual(item.data(Qt.AccessibleTextRole), workflows)
            self.assertFalse(item.flags() & (Qt.ItemIsEditable | Qt.ItemIsUserCheckable))
            self.assertFalse(window.sites.item(row, 0).flags() & Qt.ItemIsUserCheckable)
            for column, job in enumerate(("Search", "Links", "Forums", "Videos"), 2):
                self.assertEqual(window.sites.horizontalHeaderItem(column).text(), job)
                cell = window.sites.item(row, column)
                if job.removesuffix("s") in workflows:
                    self.assertTrue(cell.flags() & Qt.ItemIsUserCheckable)
                else:
                    self.assertIsNone(cell)
        host = window.added_sites["viper.to"].jobs["Links"]
        self.assertTrue(host.flags() & Qt.ItemIsUserCheckable)
        host.setCheckState(Qt.Checked)
        self.assertNotIn("viper.to", window.selected_hosts())
        self.assertEqual(window.provider.findData("viper.to"), -1)

    def test_tumblr_blog_links_identify_the_provider(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        window.links.input.setPlainText("https://photos.tumblr.com/post/123/title")
        self.assertEqual(window.missing_link_providers(), ["www.tumblr.com"])
        window.links.input.setPlainText("https://tumblr.com.example.org/post/123")
        self.assertEqual(window.missing_link_providers(), [])

    def test_deviantart_discovered_in_results_respects_selection_and_settings(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        site = "www.deviantart.com"
        url = "https://www.deviantart.com/example/gallery"
        window.path.setText(str(self.root))
        window.links.input.setPlainText("https://example.org/thread")
        window.links.show_scanned([url])
        with patch.object(window.transfer, "process") as process:
            window.links.download.click()
            process.start.assert_not_called()
            self.assertNotIn(site, window.added_sites)
            window.auto_enable.click()
            self.assertTrue(window.added_sites[site].enabled("Links"))
            self.assertNotIn(site, window.selected_hosts())
            window.settings.setValue(f"providers/{site}/timeout", 14500)
            window.settings.setValue(f"providers/{site}/download_interval", 750)
            window.added_sites[site].jobs["Links"].setCheckState(Qt.Unchecked)
            window.links.download.click()
            process.start.assert_not_called()
            window.added_sites[site].jobs["Links"].setCheckState(Qt.Checked)
            window.links.download.click()
            job = json.loads(process.write.call_args_list[0].args[0])
            self.assertEqual(job["providers"][site]["timeout"], 14500)
            self.assertEqual(job["providers"][site]["download_interval"], 750)
            window.transfer.worker_finished(0)

    def test_auto_enable_detects_providers_in_restored_results(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        window.auto_enable.click()
        urls = ["https://www.flickr.com/photos/example/12345/"]
        key = window.db.execute("""
            INSERT INTO scans(capability, operation, query, inputs, urls)
            VALUES('Links', 'Scan', '', ?, ?)
        """, (json.dumps(["https://example.org/thread"]), json.dumps(urls))).lastrowid
        window.load_scan(key)
        self.assertTrue(window.added_sites["www.flickr.com"].enabled("Links"))
        self.assertNotIn("www.flickr.com", window.selected_hosts())

    def test_auto_enable_below_provider_list_defaults_off(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        tab = window.links
        window.add_site("viper.to")
        tab.input.setPlainText("https://www.google.com/images\nhttps://viper.to.example.org/")
        layout = window.providers_dock.widget().layout()
        self.assertIs(layout.itemAt(layout.indexOf(window.sites) + 1).widget(), window.auto_enable)
        self.assertEqual(window.auto_enable.text(), "Automatically enable providers")
        self.assertFalse(window.auto_enable.isChecked())
        tab.input.appendPlainText("https://viper.to/threads/123\nhttps://flickr.com/photos/user/")
        self.assertNotIn("www.flickr.com", window.added_sites)
        self.assertEqual(window.added_sites["viper.to"].jobs["Links"].checkState(), Qt.Unchecked)
        window.auto_enable.click()
        self.assertEqual(window.sites.rowCount(), 3)
        self.assertEqual(window.added_sites["viper.to"].jobs["Links"].checkState(), Qt.Checked)
        self.assertTrue(window.added_sites["www.flickr.com"].enabled("Links"))
        self.assertNotIn("www.flickr.com", window.selected_hosts())
        window.auto_enable.click()
        window.remove_site("viper.to")
        tab.input.appendPlainText("https://viper.to/threads/789")
        self.assertNotIn("viper.to", window.added_sites)

    def test_auto_enable_persists_both_states(self):
        self.enterContext(patch("imagegopher.app.ROOT", self.root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=self.root))
        window = Window()
        self.addCleanup(window.close)
        window.auto_enable.click()
        window.links.input.setPlainText("https://viper.to/threads/123")
        window.settings.sync()
        reopened = Window()
        self.addCleanup(reopened.close)
        host = reopened.added_sites["viper.to"].jobs["Links"]
        self.assertEqual(host.checkState(), Qt.Checked)
        host.setCheckState(Qt.Unchecked)
        reopened.links.input.setPlainText("https://viper.to/threads/789\nhttps://www.flickr.com/photos/user/")
        self.assertTrue(reopened.auto_enable.isChecked())
        self.assertEqual(host.checkState(), Qt.Checked)
        self.assertTrue(reopened.added_sites["www.flickr.com"].enabled("Links"))
        self.assertNotIn("www.flickr.com", reopened.selected_hosts())
        reopened.auto_enable.click()
        reopened.settings.sync()
        final = Window()
        self.addCleanup(final.close)
        self.assertFalse(final.auto_enable.isChecked())

    def test_links_checkbox_persists_and_controls_scans(self):
        self.enterContext(patch("imagegopher.app.ROOT", self.root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=self.root))
        window = Window()
        self.assertEqual(window.providers_dock.windowTitle(), "Providers")
        self.assertEqual(window.sites.horizontalHeaderItem(1).text(), "Last")
        header = window.sites.horizontalHeader()
        window.providers_dock.setFixedWidth(500)
        window.show()
        self.app.processEvents()
        for i in range(3):
            self.assertEqual(header.sectionResizeMode(i), QHeaderView.Interactive)
            header.resizeSection(i, 110 + i)
        window.add_site("viper.to")
        host = window.added_sites["viper.to"].jobs["Links"]
        self.assertEqual(host.checkState(), Qt.Unchecked)
        host.setCheckState(Qt.Checked)
        for width in (600, 450):
            window.providers_dock.setFixedWidth(width)
            self.app.processEvents()
            self.assertEqual([header.sectionSize(i) for i in range(2)], [110, 111])
            self.assertGreaterEqual(header.length(), window.sites.viewport().width())
        window.close()
        window = Window()
        self.addCleanup(window.close)
        host = window.added_sites["viper.to"].jobs["Links"]
        self.assertEqual(host.checkState(), Qt.Checked)
        window.links.input.setPlainText("https://viper.to/threads/12345-title")
        with patch.object(window, "start") as start:
            window.links.scan.click()
            self.assertEqual(start.call_args.kwargs["providers"], {VIPER: window.provider_settings("viper.to")})
            host.setCheckState(Qt.Unchecked)
            window.links.scan.click()
            self.assertEqual(start.call_args.kwargs["providers"], {})
            host.setCheckState(Qt.Checked)
            window.remove_site("viper.to")
            window.links.scan.click()
            self.assertEqual(start.call_args.kwargs["providers"], {})

    def test_empty_selection_and_custom_site_persist_independently_of_history(self):
        self.enterContext(patch("imagegopher.app.ROOT", self.root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=self.root))
        window = Window()
        window.db.execute("INSERT INTO searches(provider, site, query) VALUES('Web page', 'old.org', 'https://old.org')")
        window.db.commit()
        window.save_web_site("example.org", "https://example.org/photos")
        ProviderDialog(window).remove_all.click()
        window.close()
        empty = Window()
        self.assertEqual(empty.sites.rowCount(), 0)
        empty.manage_providers.click()
        dialog = empty.findChild(ProviderDialog)
        dialog.buttons["example.org"].click()
        self.assertEqual(empty.sites.rowCount(), 1)
        empty.sites.item(0, 2).setCheckState(Qt.Checked)
        dialog.close()
        empty.close()
        reopened = Window()
        self.assertEqual(reopened.selected_hosts(), ["example.org"])
        self.assertEqual(reopened.links.query.text(), "")
        reopened.links.query.setText("Summer photos")
        self.assertEqual(reopened.query.text(), "https://example.org/photos")
        reopened.remove_site("example.org")
        self.assertEqual(reopened.query.text(), "Summer photos")
        reopened.close()
        final = Window()
        self.addCleanup(final.close)
        self.assertEqual(final.sites.rowCount(), 0)
        self.assertIn("example.org", final.catalog)

    def test_profiles_preserve_existing_data_and_route_session_actions(self):
        self.enterContext(patch("imagegopher.app.ROOT", self.root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=self.root))
        existing = self.root / "profiles" / b"www.google.com".hex()
        existing.mkdir(parents=True)
        (existing / "Local State").touch()
        window = Window()
        self.addCleanup(window.close)
        dock = window.profiles
        self.assertEqual(window.dockWidgetArea(dock), Qt.RightDockWidgetArea)
        self.assertEqual(dock.profile, existing)
        window.sites.item(0, 2).setCheckState(Qt.Checked)
        window.query.setText("Scifi")
        self.assertTrue(window.visit.isEnabled())
        with patch("imagegopher.app.QInputDialog.getText", return_value=("Other", True)):
            dock.add_session()
        other = dock.profile
        self.assertEqual(other.parent, existing.parent)
        self.assertFalse(window.visit.isEnabled())
        dock.active.setCurrentIndex(0)
        self.assertTrue(window.visit.isEnabled())
        buttons = dock.sessions.itemWidget(dock.sessions.item(1)).findChildren(QPushButton)
        with patch.object(window, "start") as start:
            buttons[0].click()
            start.assert_called_once_with(action="browser", url="about:blank", profile=str(other))
        self.assertEqual(dock.profile, existing)
        dock.active.setCurrentIndex(1)
        window.settings.sync()
        reopened = Window()
        self.assertEqual(reopened.profiles.profile, other)
        reopened.close()
        with patch("imagegopher.app.QMessageBox.question", return_value=QMessageBox.Yes):
            buttons[1].click()
        self.assertFalse(other.exists())
        self.assertEqual(dock.profile, existing)
        dock.path.setText(str(self.root / "new base"))
        dock.apply_folder()
        self.assertEqual(dock.profile.parent, self.root / "new base")
        self.assertTrue((existing / "Local State").exists())

    def test_double_click_renames_profiles_without_changing_session_paths(self):
        self.enterContext(patch("imagegopher.app.ROOT", self.root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=self.root))
        existing = self.root / "profiles" / b"www.google.com".hex()
        existing.mkdir(parents=True)
        window = Window()
        self.addCleanup(window.close)
        dock = window.profiles
        with patch("imagegopher.app.QInputDialog.getText", return_value=("Other", True)):
            dock.add_session()
        active = dock.profile
        window.show()
        self.app.processEvents()
        for i, name in enumerate(("Personal", "Work")):
            field = dock.sessions.itemWidget(dock.sessions.item(i)).findChild(ProfileName)
            QTest.mouseDClick(field, Qt.LeftButton)
            QTest.keyClicks(field, name)
            QTest.keyClick(field, Qt.Key_Return)
            self.assertTrue(field.isReadOnly())
            self.assertEqual(field.text(), name)
            self.assertEqual(dock.active.itemText(i), name)
            self.assertEqual(dock.profile, active)
        QTest.mouseDClick(field, Qt.LeftButton)
        QTest.keyClicks(field, "Cancel")
        QTest.keyClick(field, Qt.Key_Escape)
        self.assertEqual(field.text(), "Work")
        window.close()
        reopened = Window()
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.profiles.active.itemText(0), "Personal")
        self.assertEqual(reopened.profiles.active.currentText(), "Work")
        self.assertEqual(reopened.profiles.profile, active)

    def test_search_dates_persist_age_and_reset_independently(self):
        self.enterContext(patch("imagegopher.app.ROOT", self.root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=self.root))
        window = Window()
        window.add_site("www.google.com")
        site = window.sites.item(0, 0).text()
        other = window.sites.item(1, 0).data(Qt.UserRole)
        self.assertEqual(window.sites.item(0, 1).text(), "Never")
        with patch.object(window.discovery, "process") as process:
            process.canReadLine.side_effect = [True, True, False]
            process.readLine.side_effect = [json.dumps(["provider_complete", host]).encode() for host in (site, other)]
            window.discovery.events(process)
        self.assertEqual(window.sites.item(0, 1).text(), "0 days ago")
        window.close()
        with patch("imagegopher.app.date", wraps=date) as calendar:
            calendar.today.return_value = date.today() + timedelta(days=1)
            reopened = Window()
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.sites.item(0, 1).text(), "1 day ago")
            calendar.today.return_value += timedelta(days=1)
            reopened.refresh_last_used()
            reopened.edit_provider(site)
            reset, = [b for b in reopened.tabs.currentWidget().findChildren(QPushButton)
                      if b.text() == "Reset last used date"]
            reset.click()
            self.assertEqual(reopened.sites.item(0, 1).text(), "Never")
            self.assertEqual(reopened.sites.item(1, 1).text(), "2 days ago")

    def test_double_click_provider_opens_and_reuses_settings_tab(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        window.show()
        self.app.processEvents()
        table = window.sites
        for column in (0, 1, 2):
            window.tabs.setCurrentIndex(0)
            pos = table.visualItemRect(table.item(0, column)).center()
            QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=pos)
            QTest.mouseDClick(table.viewport(), Qt.LeftButton, pos=pos)
            self.assertIs(window.tabs.currentWidget(), window.provider_tabs["kagi.com"])
            self.assertEqual(window.tabs.count(), 4)

    def test_provider_menu_and_tab_open_profile_at_provider_homepage(self):
        self.enterContext(patch("imagegopher.app.ROOT", self.root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=self.root))
        window = Window()
        self.addCleanup(window.close)

        window.add_site("www.google.com")

        def choose_chrome():
            menu = QApplication.activePopupWidget()
            menu.close()
            action, = [a for a in menu.actions() if a.text() == "Open in Chrome"]
            action.trigger()

        with patch.object(window, "start") as start:
            profile = str(window.profiles.profile)
            item, = window.sites.findItems("google.com", Qt.MatchExactly)
            QTimer.singleShot(0, choose_chrome)
            window.provider_menu(window.sites.visualItemRect(item).center())
            start.assert_called_once_with(action="browser", url=SITES[GOOGLE], profile=profile)
            window.edit_provider("kagi.com")
            chrome = window.tabs.currentWidget().findChild(QToolButton)
            self.assertEqual(chrome.text(), "Open in Chrome")
            chrome.click()
            start.assert_called_with(action="browser", url=SITES[KAGI], profile=profile)
            window.controls(True)
            self.assertFalse(chrome.isEnabled())
            window.controls(False)
            sessions = window.profiles.sessions
            sessions.itemWidget(sessions.item(0)).findChild(QPushButton).click()
            start.assert_called_with(action="browser", url="about:blank", profile=profile)

        with patch("imagegopher.backend.browser.subprocess.run") as run:
            open_browser(window.profiles.profile, SITES[GOOGLE])
            args = run.call_args.args[0]
            self.assertIn(f"--user-data-dir={profile}", args)
            self.assertEqual(args[-1], SITES[GOOGLE])

    def test_bing_and_yandex_can_be_selected_independently_or_together(self):
        self.enterContext(patch("imagegopher.app.ROOT", self.root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=self.root))
        window = Window()
        self.addCleanup(window.close)
        window.query.setText("red & blue")
        with patch.object(window, "start") as start:
            for provider, host in [(BING, "www.bing.com"), (YANDEX, "yandex.com")]:
                window.add_site(host)
                item, = window.sites.findItems(host.removeprefix("www."), Qt.MatchExactly)
                window.sites.item(item.row(), 2).setCheckState(Qt.Checked)
                window.provider.setCurrentIndex(window.provider.findData(host))
                self.assertEqual(window.provider.currentText(), provider)
                self.assertTrue(window.index.isHidden())
                window.start_visit()
                self.assertEqual(start.call_args.kwargs["jobs"], [(provider, "red & blue")])
            window.provider.setCurrentIndex(0)
            window.start_visit()
            self.assertEqual(start.call_args.kwargs["jobs"], [(BING, "red & blue"), (YANDEX, "red & blue")])

    def test_quote_queries_defaults_and_persistence(self):
        self.enterContext(patch("imagegopher.app.ROOT", self.root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=self.root))
        window = Window()
        for site, (name, _) in window.catalog.items():
            if site not in window.added_sites:
                window.add_site(site)
            window.edit_provider(site)
            checkbox = window.provider_tabs[site].findChild(QCheckBox)
            self.assertEqual(checkbox.text(), "Quote queries")
            self.assertEqual(checkbox.isChecked(),
                             name not in (FAMOUSBOARD, PICTOA, REDGIFS, SCROLLLER, LISTAL, BUNKR, PORNGIFPIC))
            checkbox.click()
        window.close()
        reopened = Window()
        self.addCleanup(reopened.close)
        for site, (name, _) in reopened.catalog.items():
            self.assertEqual(reopened.provider_settings(site)["quote_queries"],
                             name in (FAMOUSBOARD, PICTOA, REDGIFS, SCROLLLER, LISTAL, BUNKR, PORNGIFPIC))

    def test_total_limit_stops_mid_site_and_skips_remaining_sites(self):
        db = library(self.root)
        self.addCleanup(db.close)
        settings = {site: dict(quote_queries=False) for site in ("www.bing.com", "yandex.com", "www.google.com")}
        a, b, c, d = [(("https://example.org/" + key, "", key, 900, 600), b"preview") for key in "abcd"]
        jobs = [(provider, "flowers") for provider in (BING, YANDEX, GOOGLE)]
        with (patch("imagegopher.worker.browser.search_page"),
              patch("imagegopher.worker.browser.open_results", side_effect=[[a, b, c], [b, c, d]]) as opened,
              patch("imagegopher.worker.emit") as emit):
            visit(self.root, db, jobs, "flowers", 2, settings, total_limit=3)
        self.assertEqual(opened.call_count, 2)
        emit.assert_called_with("indexed", 3)
        origins = db.execute("SELECT provider FROM image_origins ORDER BY image_id")
        self.assertEqual([row[0] for row in origins], [BING, BING, YANDEX])

    def test_combined_search_preserves_origins_and_download_settings(self):
        db = library(self.root)
        self.addCleanup(db.close)
        settings = {"www.bing.com": dict(timeout=6000, index_interval=0, download_interval=300, quote_queries=True),
                    "yandex.com": dict(timeout=9000, index_interval=0, download_interval=700, quote_queries=False)}
        shared = (("https://cdn.example/a.jpg", "https://a.example/photo", "a", 900, 600), b"a")
        unique = (("https://cdn.example/b.jpg", "https://b.example/photo", "b", 800, 600), b"b")
        with (patch("imagegopher.backend.browser.browser_context") as browser,
              patch("imagegopher.worker.emit"),
              patch.object(PROVIDERS[BING], "open", return_value=[shared]) as bing,
              patch.object(PROVIDERS[YANDEX], "open", return_value=[shared, unique]) as yandex,
              patch("imagegopher.worker.run_downloads") as run):
            query = "red & blue"
            context = browser.return_value.__enter__.return_value
            page = context.pages[0]
            cdp = context.new_cdp_session.return_value
            cdp.send.return_value = {"windowId": 42}
            visit(self.root, db, [(BING, query), (YANDEX, query)], query, 1, settings, total_limit=1500)
            context.new_cdp_session.assert_called_once_with(page)
            cdp.send.assert_called_with("Browser.setWindowBounds", {
                "windowId": 42, "bounds": {"windowState": "minimized"},
            })
            context.new_page.assert_not_called()
            page.bring_to_front.assert_not_called()
            self.assertEqual(bing.call_args.args[1], "https://www.bing.com/images/search?q=%22red+%26+blue%22")
            self.assertEqual(yandex.call_args.args[1], "https://yandex.com/images/search?text=red+%26+blue")
            download(self.root, db, 1, [1, 2], self.root, "{site}", settings, 2, 1, resolve_conflicts=True)
        origins = db.execute("SELECT provider,site FROM image_origins ORDER BY image_id")
        self.assertEqual([tuple(row) for row in origins], [(BING, "www.bing.com"), (YANDEX, "yandex.com")])
        jobs = run.call_args.args[1]
        self.assertEqual([job.url for job in jobs], [shared[0][0], unique[0][0]])
        self.assertEqual([job.timeout for job in jobs], [6000, 9000])
        self.assertEqual([job.intervals for job in jobs], [{"www.bing.com": 0.3}, {"yandex.com": 0.7}])

    def test_native_close_and_independent_job_settings(self):
        self.enterContext(patch("imagegopher.app.ROOT", self.root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=self.root))
        window = Window()
        self.addCleanup(window.close)
        window.add_site("www.google.com")
        tabs = window.tabs
        bar = tabs.tabBar()
        self.assertEqual(tabs.count(), 3)
        self.assertTrue(tabs.isMovable())
        self.assertEqual(tabs.tabText(0), "Search")
        self.assertEqual(tabs.tabText(1), "Links")
        self.assertEqual(tabs.tabText(2), "Forums")
        for side in QTabBar.ButtonPosition:
            self.assertIsNone(bar.tabButton(0, side))
            self.assertIsNone(bar.tabButton(1, side))
            self.assertIsNone(bar.tabButton(2, side))
        window.edit_provider("kagi.com")
        fields = tabs.currentWidget().findChildren(QSpinBox)
        for field, value in zip(fields, [45000, 250, 1000], strict=True):
            field.setValue(value)
        window.edit_provider("www.google.com")
        self.assertEqual(tabs.currentWidget().findChild(QSpinBox).value(), 120000)
        window.edit_provider("kagi.com")
        self.assertEqual(tabs.count(), 5)
        close, = [bar.tabButton(tabs.currentIndex(), side) for side in QTabBar.ButtonPosition
                  if bar.tabButton(tabs.currentIndex(), side)]
        close.click()
        self.assertEqual(tabs.count(), 4)
        window.edit_provider("kagi.com")
        self.assertEqual([f.value() for f in tabs.currentWidget().findChildren(QSpinBox)],
                         [45000, 250, 1000])
        with patch.object(window.discovery, "process") as process:
            window.start(action="visit")
            settings = json.loads(process.write.call_args.args[0])["providers"]
        self.assertEqual(settings["kagi.com"], dict(timeout=45000, index_interval=250,
                                                   download_interval=1000, quote_queries=True, chrome_verification=False))
        self.assertEqual(settings["www.google.com"]["index_interval"], 0)

    def test_browser_verification_setting_and_dialog(self):
        self.enterContext(patch("imagegopher.app.ROOT", self.root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=self.root))
        window = Window()
        self.addCleanup(window.close)
        window.edit_provider("kagi.com")
        verify, = [box for box in window.provider_tabs["kagi.com"].findChildren(QCheckBox)
                   if box.text() == "Allow verification in Chrome"]
        self.assertFalse(verify.isChecked())
        verify.click()
        self.assertTrue(window.provider_settings("kagi.com")["chrome_verification"])
        process = Mock()
        process.canReadLine.side_effect = [True, False, True, False]
        process.readLine.side_effect = [b'["verification", 456, "kagi.com"]', b'["verified"]']
        window.discovery.events(process)
        self.assertTrue(window.verification.isVisible())
        self.assertIn("kagi.com", window.verification.instruction.text())
        self.assertEqual(window.verification.pid, 456)
        window.discovery.events(process)
        self.assertFalse(window.verification.isVisible())

    def test_google_verification_dialog_targets_search_browser_and_closes(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        dialog = window.verification
        process = Mock()
        process.canReadLine.side_effect = [True, False, True, False]
        process.readLine.side_effect = [b'["google_verification", 456]', b'["google_verified"]']
        window.discovery.events(process)
        self.assertTrue(dialog.isVisible())
        with patch("imagegopher.app.foreground_chrome") as foreground:
            dialog.show_chrome.click()
            foreground.assert_called_once_with(456)
        self.assertTrue(dialog.isVisible())
        window.discovery.events(process)
        self.assertFalse(dialog.isVisible())

    def test_google_verification_events_only_for_prompt(self):
        db = library(self.root)
        self.addCleanup(db.close)
        settings = {"www.google.com": dict(timeout=6000, index_interval=0, quote_queries=True)}
        with (patch("imagegopher.backend.browser.search_page") as search,
              patch("imagegopher.backend.browser.browser_pid", return_value=456),
              patch("imagegopher.worker.emit") as emit,
              patch("imagegopher.provider.google.google_results", return_value=[])):
            page = search.return_value.__enter__.return_value
            page.url = "https://www.google.com/sorry/index"
            visit(self.root, db, [(GOOGLE, "red")], "red", 1, settings, total_limit=1500)
            emit.assert_any_call("google_verification", 456)
            self.assertEqual(page.wait_for_url.call_args.kwargs, dict(wait_until="domcontentloaded", timeout=0))
            page.locator.return_value.first.wait_for.assert_called_once_with(state="visible")
            emit.assert_any_call("google_verified")
            emit.reset_mock()
            page.url = "https://www.google.com/search?q=red"
            page.locator.return_value.first.is_visible.return_value = True
            visit(self.root, db, [(GOOGLE, "red")], "red", 1, settings, total_limit=1500)
            self.assertFalse(any(call.args[0].startswith("google_") for call in emit.call_args_list))

    def test_google_reads_metadata_after_verification_navigation_loads(self):
        page = Mock()
        tile = Mock()
        tile.get_attribute.side_effect = ["7PoImkMLpJIC-M", "https://example.org"]
        items = page.locator.return_value
        items.count.return_value = 1
        items.all.return_value = [tile]
        items.evaluate_all.return_value = ""

        def loaded(state):
            items.first.wait_for.assert_called_once_with(state="visible")
            items.evaluate_all.return_value = (
                '[0,"7PoImkMLpJIC-M",["https://example.org/thumb",67,45],'
                '["https://example.org/full",2000,1350]]')

        page.wait_for_load_state.side_effect = loaded
        with patch("imagegopher.worker.emit"):
            metadata, _ = next(google_results(page))
        self.assertEqual(metadata[0], "https://example.org/full")
        self.assertEqual(metadata[3:], (1350, 2000))

    def test_kagi_and_web_load_before_returning_lazy_results(self):
        url = "https://example.org/search"
        settings = dict(timeout=5000, index_interval=0)
        for name in (KAGI, WEB):
            with self.subTest(provider=name):
                provider = PROVIDERS[name]
                page = Mock()
                seen = set()
                with patch.object(provider, "results", return_value=iter([])) as results:
                    previews = open_results(page, provider, url, seen, settings)
                    self.assertEqual(page.mock_calls, [
                        call.set_default_timeout(5000),
                        call.goto(url, wait_until="domcontentloaded"),
                        call.wait_for_load_state("load"),
                    ])
                    results.assert_called_once_with(page, seen)
                    self.assertEqual(list(previews), [])

    def test_pause_before_advancing_to_next_preview(self):
        page = Mock()
        results = paced_results(page, iter([1, 2]), 250)
        self.assertEqual(next(results), 1)
        page.wait_for_timeout.assert_not_called()
        self.assertEqual(next(results), 2)
        page.wait_for_timeout.assert_called_once_with(250)

    def test_mixed_download_uses_origin_for_timeout_and_spacing(self):
        db = library(self.root)
        self.addCleanup(db.close)
        db.execute("INSERT INTO searches(id,provider,query) VALUES(1,?,'test')", (ENABLED,))
        for key, provider, site in [(1, KAGI, "kagi.com"), (2, GOOGLE, "www.google.com"),
                                    (3, KAGI, "kagi.com")]:
            db.execute("INSERT INTO images(id, search_id, url, source) VALUES(?,1,?,?)",
                       (key, f"https://example.org/{key}", "https://example.org"))
            db.execute("INSERT INTO image_origins VALUES(?,?,?)", (key, provider, site))
        settings = {"kagi.com": dict(timeout=5000, download_interval=1500),
                    "www.google.com": dict(timeout=8000, download_interval=0)}
        now = 10

        def advance(seconds):
            nonlocal now
            now += seconds

        with (patch("imagegopher.backend.browser.browser_context"),
              patch("imagegopher.backend.browser.sync_playwright") as playwright,
              patch("imagegopher.worker.emit"), patch("imagegopher.worker.sleep", side_effect=advance) as sleep,
              patch("imagegopher.worker.monotonic", side_effect=lambda: now)):
            get = playwright.return_value.__enter__.return_value.request.new_context.return_value.get
            get.return_value.body.return_value = b"GIF89a" + bytes(40)
            download(self.root, db, 1, [1, 2, 3], self.root, "{query}", settings, 3, 1, resolve_conflicts=True)
        self.assertEqual([call.kwargs["timeout"] for call in get.call_args_list], [5000, 8000, 5000])
        self.assertEqual([request.kwargs["headers"].get("Referer") for request in get.call_args_list],
                         ["https://example.org/", None, "https://example.org/"])
        self.assertAlmostEqual(sum(call.args[0] for call in sleep.call_args_list), 1.5)
