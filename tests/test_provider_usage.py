import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from imagegopher.app import Window
from imagegopher.library import KAGI, SITES


class ProviderUsageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("imagegopher.app.ROOT", root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=root))
        self.window = Window()
        self.addCleanup(self.window.close)

    def site_item(self, site, window=None):
        window = window or self.window
        item, = window.sites.findItems(site, Qt.MatchExactly)
        return item

    def usage_item(self, site, window=None):
        window = window or self.window
        return window.sites.item(self.site_item(site, window).row(), 1)

    def event(self, *values):
        with patch.object(self.window, "process") as process:
            process.canReadLine.side_effect = [True, False]
            process.readLine.return_value = json.dumps(values).encode()
            self.window.events()

    def add_history(self):
        w = self.window
        w.db.execute("INSERT INTO searches(id, provider, query, site) VALUES(1, ?, 'test', 'kagi.com')",
                     (KAGI,))
        w.db.execute("""INSERT INTO images(id, search_id, url, width, height, preview)
                        VALUES(1, 1, 'https://example.org/photo.jpg', 900, 600, X'')""")
        w.db.commit()
        self.site_item("kagi.com").setCheckState(Qt.Checked)

    def test_column_and_open_settings_show_never_and_days_ago(self):
        w = self.window
        self.assertEqual(w.sites.columnCount(), 2)
        self.assertEqual(w.sites.horizontalHeaderItem(1).text(), "Last used")
        self.assertEqual(self.usage_item("kagi.com").text(), "Never")
        w.edit_provider("kagi.com")
        label = w.provider_tabs["kagi.com"].findChild(QLabel, "last_used")
        self.assertEqual(label.text(), "Never")
        now = datetime.now().astimezone()
        with patch("imagegopher.app.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            for days, text in [(0, "0 days ago"), (1, "1 day ago"), (7, "7 days ago")]:
                with self.subTest(days=days):
                    used = (now - timedelta(days=days)).astimezone(timezone.utc)
                    w.settings.setValue("providers/kagi.com/last_used", used.isoformat())
                    w.refresh_provider_usage()
                    item = self.usage_item("kagi.com")
                    self.assertEqual(item.text(), text)
                    self.assertEqual(label.text(), text)
                    self.assertTrue(item.toolTip())
                    self.assertEqual(label.toolTip(), item.toolTip())

    def test_days_ago_uses_local_calendar_dates_across_midnight(self):
        now = datetime.now().astimezone().replace(hour=0, minute=5, second=0, microsecond=0)
        used = (now - timedelta(minutes=10)).astimezone(timezone.utc)
        self.window.settings.setValue("providers/kagi.com/last_used", used.isoformat())
        with patch("imagegopher.app.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            self.window.refresh_provider_usage()
        self.assertEqual(self.usage_item("kagi.com").text(), "1 day ago")

    def test_only_provider_that_started_is_marked_used(self):
        w = self.window
        for site in ("kagi.com", "www.google.com"):
            self.site_item(site).setCheckState(Qt.Checked)
        with patch.object(w, "process"):
            w.start_visit()
        for site in ("kagi.com", "www.google.com"):
            self.assertFalse(w.settings.contains(f"providers/{site}/last_used"))
        before = datetime.now(timezone.utc).replace(microsecond=0)
        self.event("provider", "kagi.com")
        used = datetime.fromisoformat(w.settings.value("providers/kagi.com/last_used"))
        self.assertEqual(used.utcoffset(), timedelta(0))
        self.assertGreaterEqual(used, before)
        self.assertLessEqual(used, datetime.now(timezone.utc))
        self.assertEqual(self.usage_item("kagi.com").text(), "0 days ago")
        self.assertEqual(self.usage_item("www.google.com").text(), "Never")
        self.assertFalse(w.settings.contains("providers/www.google.com/last_used"))
        w.settings.setValue("providers/kagi.com/last_used", (used - timedelta(days=3)).isoformat())
        self.event("provider", "kagi.com")
        self.assertGreaterEqual(datetime.fromisoformat(w.settings.value("providers/kagi.com/last_used")), used)

    def test_usage_persists_for_builtin_and_custom_providers(self):
        w = self.window
        with patch("imagegopher.app.QInputDialog.getText", return_value=("https://photos.example/gallery", True)):
            w.new_site()
        for site in ("kagi.com", "photos.example"):
            self.event("provider", site)
        w.settings.sync()
        reopened = Window()
        self.addCleanup(reopened.close)
        for site in ("kagi.com", "photos.example"):
            self.assertEqual(reopened.settings.value(f"providers/{site}/last_used"),
                             w.settings.value(f"providers/{site}/last_used"))
            self.assertEqual(self.usage_item(site, reopened).text(), "0 days ago")

    def test_no_profile_usage_and_reset_preserve_normal_profile(self):
        key = "providers/kagi.com/last_used"
        saved = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        self.window.settings.setValue(key, saved)
        self.window.settings.sync()
        isolated = Window(no_profile=True)
        self.addCleanup(isolated.close)
        self.assertEqual(self.usage_item("kagi.com", isolated).text(), "Never")
        isolated.edit_provider("kagi.com")
        page = isolated.provider_tabs["kagi.com"]
        label = page.findChild(QLabel, "last_used")
        with patch.object(isolated, "process") as process:
            process.canReadLine.side_effect = [True, False]
            process.readLine.return_value = json.dumps(["provider", "kagi.com"]).encode()
            isolated.events()
        self.assertTrue(isolated.settings.value(key, ""))
        self.assertEqual(self.usage_item("kagi.com", isolated).text(), "0 days ago")
        self.assertEqual(label.text(), "0 days ago")
        reset, = [button for button in page.findChildren(QPushButton)
                  if button.text() == "Reset last used date"]
        reset.click()
        self.assertEqual(isolated.settings.value(key, ""), "")
        self.assertEqual(self.usage_item("kagi.com", isolated).text(), "Never")
        self.assertEqual(label.text(), "Never")
        reopened = Window()
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.settings.value(key), saved)
        self.assertEqual(self.usage_item("kagi.com", reopened).text(), "3 days ago")

    def test_reset_button_clears_only_its_provider_and_updates_open_labels(self):
        w = self.window
        for site in ("kagi.com", "www.google.com"):
            self.site_item(site).setCheckState(Qt.Checked)
            w.edit_provider(site)
            self.event("provider", site)
        google_used = w.settings.value("providers/www.google.com/last_used")
        w.settings.setValue("providers/kagi.com/timeout", 45000)
        page = w.provider_tabs["kagi.com"]
        reset, = [button for button in page.findChildren(QPushButton)
                  if button.text() == "Reset last used date"]
        reset.click()
        self.assertFalse(w.settings.contains("providers/kagi.com/last_used"))
        self.assertEqual(self.usage_item("kagi.com").text(), "Never")
        self.assertEqual(page.findChild(QLabel, "last_used").text(), "Never")
        self.assertEqual(self.usage_item("kagi.com").toolTip(), "")
        self.assertEqual(w.settings.value("providers/www.google.com/last_used"), google_used)
        self.assertEqual(w.provider_tabs["www.google.com"].findChild(QLabel, "last_used").text(), "0 days ago")
        self.assertEqual(w.settings.value("providers/kagi.com/timeout", type=int), 45000)
        self.assertEqual(set(w.enabled), {"kagi.com", "www.google.com"})
        reopened = Window()
        self.addCleanup(reopened.close)
        self.assertEqual(self.usage_item("kagi.com", reopened).text(), "Never")
        self.assertEqual(self.usage_item("www.google.com", reopened).text(), "0 days ago")

    def test_usage_updates_preserve_history_selection_and_enabled_state(self):
        self.add_history()
        w = self.window
        w.provider.setCurrentIndex(w.provider.findData("kagi.com"))
        w.load_search(w.history.findData(1))
        image = w.grid.item(0)
        image.setSelected(True)
        for update in (lambda: self.event("provider", "kagi.com"),
                       w.refresh_provider_usage,
                       lambda: w.reset_provider_usage("kagi.com")):
            update()
            self.assertEqual(w.provider.currentData(), "kagi.com")
            self.assertEqual(w.history.currentData(), 1)
            self.assertIs(w.grid.item(0), image)
            self.assertTrue(image.isSelected())
            self.assertEqual(set(w.enabled), {"kagi.com"})
        self.assertEqual([key for key in w.settings.allKeys() if key.startswith("enabled/")],
                         ["enabled/kagi.com"])

    def test_browser_history_and_download_do_not_mark_usage(self):
        self.add_history()
        w = self.window
        with patch.object(w, "process"):
            w.open_browser(SITES[KAGI], str(w.profiles.profile))
            w.controls(False)
            w.load_search(0)
            w.grid.item(0).setSelected(True)
            w.start_download()
        self.assertFalse(w.settings.contains("providers/kagi.com/last_used"))
        self.assertEqual(self.usage_item("kagi.com").text(), "Never")

    def test_context_menu_on_last_used_column_targets_its_provider(self):
        w = self.window
        w.show()
        self.app.processEvents()
        point = w.sites.visualItemRect(self.usage_item("kagi.com")).center()
        self.assertEqual(w.sites.itemAt(point).column(), 1)
        with patch("imagegopher.app.QMenu") as menu_type, patch.object(w, "edit_provider") as edit:
            menu = menu_type.return_value
            menu.exec.return_value = menu.addAction.return_value
            w.provider_menu(point)
            menu.addAction.assert_any_call(w.chrome_actions["kagi.com"])
            edit.assert_called_once_with("kagi.com")
