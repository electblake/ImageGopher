import json
import sqlite3
import unittest
from unittest.mock import Mock, patch

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from imagegopher.app import Window
from imagegopher.backend import browser
from imagegopher.provider import FAMOUSBOARD, SITES
from imagegopher.worker import scan_links


class PartialScanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = Window(no_profile=True)
        self.addCleanup(self.window.close)
        self.tab = self.window.links
        self.window.tabs.setCurrentWidget(self.tab)
        self.window.add_site("www.famousboard.com")
        self.window.added_sites["www.famousboard.com"].jobs["Links"].setCheckState(Qt.Checked)
        self.window.path.setText(str(self.window.root))
        self.thread = SITES[FAMOUSBOARD] + "threads/41-Example"
        self.tab.input.setPlainText(self.thread)

    def begin_scan(self, automatic):
        self.tab.auto_download.setChecked(automatic)
        with patch.object(self.window.discovery, "start_worker") as start:
            self.tab.scan.click()
        self.providers = start.call_args.args[1]["providers"]
        self.assertEqual(self.providers[FAMOUSBOARD]["index_interval"], 3000)

    def deliver(self, *event):
        process = Mock()
        process.canReadLine.side_effect = [True, False]
        process.readLine.return_value = json.dumps(event).encode()
        self.window.discovery.events(process)

    def test_later_timeout_keeps_checked_pages_in_links_and_history(self):
        self.begin_scan(automatic=False)
        expected = ["https://example.org/1.jpg", "https://example.org/2.jpg"]
        requested = []
        db = sqlite3.connect(self.window.root / "library.db")
        self.addCleanup(db.close)

        def render(route):
            requested.append(route.request.url)
            number = len(requested)
            if number == 3:
                route.fulfill(status=429, headers={"Retry-After": "60"}, content_type="text/html",
                              body="<title>Too Many Requests</title>")
                return
            route.fulfill(content_type="text/html", body=f"""
                <div id="post_message_1"><div class="postcontent">
                    <a href="{expected[0]}">Repeat</a>
                    <a href="{expected[number - 1]}">Photo</a>
                    <a href="https://example.org/unsupported">Other</a>
                </div></div>
                <div class="pagination"><a rel="next" href="{self.thread}/page{number + 1}">Next</a></div>""")

        self.providers[FAMOUSBOARD].update(timeout=1000, index_interval=0)
        with browser.browser_context(self.window.profiles.profile, headless=True) as context:
            context.route(self.thread + "**", render)
            with patch.object(browser, "browser_context") as session, patch("imagegopher.worker.emit", self.deliver):
                session.return_value.__enter__.return_value = context
                with self.assertRaises(PlaywrightTimeout):
                    scan_links(self.window.profiles.profile, [self.thread], self.providers)
        self.assertEqual(requested, [self.thread, self.thread + "/page2", self.thread + "/page3"])
        self.assertIn("HTTP 429", self.window.output.toPlainText())
        self.assertIn("Retry-After: 60", self.window.output.toPlainText())
        self.assertEqual(self.tab.selected(), expected)
        self.assertEqual(self.window.discovery.progress.value(), 0)
        self.assertIn("2 pages scanned", self.window.discovery.progress.text())
        self.assertIn("2 supported", self.window.discovery.progress.text())
        row, = db.execute("SELECT id, operation, urls FROM scans").fetchall()
        self.assertEqual(row[1], "Partial")
        self.assertEqual(json.loads(row[2]), expected)
        self.window.discovery.worker_finished(1)
        self.assertTrue(self.tab.download.isEnabled())
        self.assertEqual(self.tab.selected(), expected)
        self.assertIn("2 supported links retained", self.window.status.text())
        self.tab.clear.click()
        self.window.load_scan(row[0])
        self.assertEqual(self.tab.selected(), expected)
        self.assertEqual(self.tab.inputs, [self.thread])

    def test_progress_counts_inputs_separately_from_discovered_links(self):
        self.begin_scan(automatic=False)
        w = self.window
        self.assertEqual((w.discovery.progress.value(), w.discovery.progress.maximum()), (0, 1))
        self.deliver("scan_progress", 3, 10, 12, 7100, 6752)
        self.assertEqual((w.discovery.progress.value(), w.discovery.progress.maximum()), (3, 10))
        self.assertIn("30%", w.discovery.progress.text())
        self.assertIn("30%   Scanning URLs   12 pages scanned   7,100 checked   6,752 supported", w.discovery.progress.text())
        self.deliver("scan_progress", 4, 10, 0, 7100, 6752)
        self.assertNotIn("pages", w.discovery.progress.text())
        self.assertEqual(w.discovery.progress.value(), 4)

    def test_success_completes_one_history_entry(self):
        self.begin_scan(automatic=False)
        urls = ["https://example.org/1.jpg", "https://example.org/2.jpg"]
        for url in urls:
            self.deliver("scan_links_batch", [url])
        self.deliver("scanned")
        self.assertEqual(self.window.discovery.progress.value(), 1)
        self.window.discovery.worker_finished(0)
        self.assertTrue(self.window.discovery.row.isHidden())
        self.assertEqual(self.window.discovery.progress.format(), "%p%")
        row, = self.window.db.execute("SELECT operation, urls FROM scans").fetchall()
        self.assertEqual(row["operation"], "Scan")
        self.assertEqual(json.loads(row["urls"]), urls)
        self.assertEqual(self.tab.selected(), urls)

    def test_auto_download_queues_retained_links_after_scan_failure(self):
        self.begin_scan(automatic=True)
        url = "https://example.org/image.jpg"
        self.deliver("scan_links_batch", [url])
        with patch.object(self.window, "start") as start:
            self.window.discovery.worker_finished(1)
            self.assertEqual(start.call_args.kwargs["links"], [url])
        self.assertEqual(self.window.db.execute("SELECT operation FROM scans").fetchone()[0], "Partial")

    def test_stopping_scan_does_not_start_downloads(self):
        self.begin_scan(automatic=True)
        self.deliver("scan_links_batch", ["https://example.org/image.jpg"])
        self.window.discovery.stopping = True
        with patch.object(self.window, "start") as start:
            self.window.discovery.worker_finished(1)
            start.assert_not_called()
        self.assertTrue(self.tab.download.isEnabled())

    def test_many_unlisted_hosts_and_one_disabled_provider_do_not_block_batch(self):
        self.begin_scan(automatic=True)
        self.window.add_site("www.flickr.com")
        hosts = [f"img{i}.example.org" for i in range(196)]
        urls = [f"https://{hosts[i % len(hosts)]}/{i}" for i in range(2492)]
        self.deliver("scan_links_batch", urls + ["https://www.flickr.com/photos/example/12345/"])
        self.deliver("scanned")
        with patch.object(self.window, "start") as start:
            self.window.discovery.worker_finished(0)
            self.assertEqual(start.call_args.kwargs["links"], urls)
        self.assertEqual(self.tab.results.rowCount(), 1)
        self.assertEqual(self.tab.inputs, ["https://www.flickr.com/photos/example/12345/"])
        self.assertLess(len(self.window.status.text()), 100)
