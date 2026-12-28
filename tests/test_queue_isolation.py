import json
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from imagegopher.app import Window


def deliver(job, *event):
    process = Mock()
    process.canReadLine.side_effect = [True, False]
    process.readLine.return_value = json.dumps(event).encode()
    job.events(process)


class QueueIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        w = self.window = Window(no_profile=True)
        self.addCleanup(w.close)
        (w.profiles.profile / "Local State").touch()
        w.path.setText(str(w.root / "original"))
        w.folder_format.setText("{query}")
        w.added_sites["kagi.com"].jobs["Search"].setCheckState(Qt.Checked)
        w.query.setText("spring")
        self.discovery = self.enterContext(patch.object(w.discovery, "start_worker"))
        self.transfer = self.enterContext(patch.object(w.transfer, "start_worker"))

    def images(self):
        db = self.window.db
        db.execute("INSERT INTO searches(id,provider,query,site) VALUES(1,'Kagi Images','spring','kagi.com')")
        db.executemany("INSERT INTO images(id,search_id,url,width,height,preview) VALUES(?,1,?,500,400,X'')",
                       [(key, f"https://example.org/{key}.jpg") for key in range(1, 4)])
        db.commit()

    def test_send_during_scan_keeps_results_history_and_automatic_download_separate(self):
        w = self.window
        page = "https://example.org/page"
        other = "https://example.org/other"
        photos = ["https://example.org/1.jpg", "https://example.org/2.jpg"]
        w.forums.query.setText("summer")
        w.forums.show_results([(other, "summer")])
        w.links.input.setPlainText(page)
        w.links.auto_download.setChecked(True)
        w.links.scan.click()
        deliver(w.discovery, "scan_links_batch", photos[:1])
        w.forums.send.click()
        w.forums.send.click()
        self.assertEqual(w.links.inputs, [other])
        self.assertEqual(w.links.selected(), [])
        self.assertEqual(w.discovery.inputs, [page])
        deliver(w.discovery, "scan_links_batch", photos[1:])
        deliver(w.discovery, "scanned")
        with patch.object(w, "start") as start:
            w.discovery.worker_finished(0)
        self.assertEqual(start.call_args.kwargs["links"], photos)
        self.assertEqual(start.call_args.kwargs["query"], "spring")
        self.assertEqual(w.links.query.text(), "summer")
        self.assertEqual(w.links.inputs, [other])
        self.assertEqual(w.links.selected(), [])
        row, = w.db.execute("SELECT * FROM scans")
        self.assertEqual(json.loads(row["inputs"]), [page])
        self.assertEqual(json.loads(row["urls"]), photos)
        w.links.scan.click()
        self.assertEqual(self.discovery.call_args.args[1]["links"], [other])
        w.discovery.stop()
        w.discovery.worker_finished(1)

    def test_queued_download_consumes_only_selected_links_from_expanded_page(self):
        w = self.window
        photos = ["https://example.org/1.jpg", "https://example.org/2.jpg"]
        w.links.input.setPlainText("https://example.org/page")
        w.links.show_scanned(photos)
        w.links.results.item(1, 0).setCheckState(Qt.Unchecked)
        w.start_download_links(["https://example.org/active.jpg"])
        w.links.download.click()
        self.assertEqual(w.waiting[0][1]["links"], photos[:1])
        self.assertEqual(w.links.input.toPlainText(), photos[1])
        self.assertEqual(w.links.urls, photos[1:])
        self.assertEqual(w.links.results.rowCount(), 1)
        self.assertEqual(w.links.selected(), [])
        self.assertFalse(w.links.download.isEnabled())
        w.links.results.select_all.click()
        self.assertEqual(w.links.selected(), photos[1:])
        w.jobs.clear.click()
        w.transfer.worker_finished(0)

    def test_queued_check_cannot_restore_links_after_new_forum_send(self):
        w = self.window
        old = "https://example.org/1.jpg"
        new = "https://example.org/2.jpg"
        w.visit.click()
        w.links.input.setPlainText(old)
        w.links.check.click()
        w.forums.query.setText("summer")
        w.forums.show_results([(new, "summer")])
        w.forums.send.click()
        w.discovery.worker_finished(0)
        deliver(w.discovery, "checked", [old])
        w.discovery.worker_finished(0)
        self.assertEqual(w.links.urls, [new])
        self.assertEqual(w.links.selected(), [])
        self.assertFalse(w.links.download.isEnabled())

    def test_disable_search_during_visit_hides_late_results_until_rechecked(self):
        w = self.window
        w.visit.click()
        self.images()
        deliver(w.discovery, "search", 1)
        deliver(w.discovery, "image", 1)
        row = w.added_sites["kagi.com"]
        self.assertTrue(w.sites.isEnabled())
        self.assertEqual(row.results.text(), "1")
        row.jobs["Search"].setCheckState(Qt.Unchecked)
        deliver(w.discovery, "image", 2)
        self.assertEqual(row.results.text(), "0")
        self.assertFalse(w.visit.isEnabled())
        self.assertTrue(all(w.grid.item(i).isHidden() for i in range(2)))
        row.jobs["Search"].setCheckState(Qt.Checked)
        self.assertEqual(row.results.text(), "2")
        self.assertFalse(any(w.grid.item(i).isHidden() for i in range(2)))
        self.discovery.assert_called_once()
        deliver(w.discovery, "indexed", 2)
        w.discovery.worker_finished(0)

    def test_provider_detection_preserves_live_search_and_download_ids(self):
        w = self.window
        w.auto_enable.click()
        w.visit.click()
        self.images()
        deliver(w.discovery, "search", 1)
        deliver(w.discovery, "image", 1)
        w.grid.selectAll()
        w.links.input.setPlainText("https://www.flickr.com/photos/example/12345/")
        self.assertNotIn("www.flickr.com", w.selected_hosts())
        deliver(w.discovery, "image", 2)
        deliver(w.discovery, "indexed", 2)
        w.discovery.worker_finished(0)
        self.assertEqual(w.grid.count(), 2)
        self.assertEqual(w.query.text(), "spring")
        self.assertEqual(w.grid.selectedItems(), [w.grid.item(0)])
        w.download.click()
        payload = self.transfer.call_args.args[1]
        self.assertEqual((payload["search"], payload["ids"]), (1, [1]))
        w.transfer.worker_finished(0)
        w.added_sites["www.flickr.com"].jobs["Search"].setCheckState(Qt.Checked)
        w.provider.setCurrentIndex(w.provider.findData("www.flickr.com"))
        self.assertIsNone(w.search)
        self.assertEqual(w.grid.count(), 0)

    def test_forum_failure_keeps_results_and_runs_next_provider_once(self):
        w = self.window
        for site in ("www.reddit.com", "viper.to"):
            w.add_site(site)
            w.added_sites[site].jobs["Forums"].setCheckState(Qt.Checked)
        w.forums.search.click()
        rows = [["https://reddit.com/a", "spring"], ["https://viper.to/b", "spring"]]
        deliver(w.discovery, "forums", rows[:1])
        w.discovery.worker_finished(1)
        self.assertTrue(w.discovery.active)
        self.assertEqual(w.discovery.forum_name, "Viper")
        deliver(w.discovery, "forums", rows)
        w.discovery.worker_finished(0)
        self.assertEqual(self.discovery.call_count, 2)
        self.assertIn("Reddit", w.status.text())
        self.assertEqual(w.discovery.exit_code, 1)
        scan, = w.db.execute("SELECT urls FROM scans")
        self.assertEqual(json.loads(scan[0]), rows)

    def test_active_forum_query_survives_edits_in_both_other_tabs(self):
        w = self.window
        w.add_site("viper.to")
        w.added_sites["viper.to"].jobs["Forums"].setCheckState(Qt.Checked)
        w.forums.search.click()
        rows = [["https://example.org/1", "spring one"], ["https://example.org/2", "spring two"]]
        deliver(w.discovery, "forums", rows[:1])
        w.query.setText("summer")
        w.links.query.setText("autumn")
        deliver(w.discovery, "forums", rows[1:])
        self.assertEqual(w.forums.query.text(), "spring")
        self.assertEqual(w.forums.selected(), [url for url, title in rows])
        self.assertEqual(w.query.text(), "autumn")
        w.discovery.worker_finished(0)
        row, = w.db.execute("SELECT * FROM scans")
        self.assertEqual((row["query"], json.loads(row["urls"])), ("spring", rows))
        w.query.setText("winter")
        self.assertEqual(w.forums.query.text(), "winter")

    def test_waiting_forum_job_uses_submitted_filter(self):
        w = self.window
        w.add_site("viper.to")
        w.added_sites["viper.to"].jobs["Forums"].setCheckState(Qt.Checked)
        w.visit.click()
        w.forums.search.click()
        w.query.setText("summer")
        w.discovery.worker_finished(0)
        deliver(w.discovery, "forums", [["https://example.org/1", "spring"]])
        self.assertEqual(w.forums.selected(), ["https://example.org/1"])
        self.assertEqual(w.query.text(), "summer")
        w.discovery.worker_finished(0)

    def test_overlapping_active_and_waiting_selections_release_on_clear_skip_and_stop(self):
        w = self.window
        self.images()
        w.load_search(1)
        w.grid.item(0).setSelected(True)
        w.download.click()
        self.assertFalse(w.download.isEnabled())
        w.start_download()
        self.assertEqual(w.waiting, [])
        w.grid.item(1).setSelected(True)
        self.assertEqual(w.download.text(), "Download (1)")
        w.download.click()
        self.assertEqual(w.waiting[0][1]["ids"], [2])
        w.grid.item(2).setSelected(True)
        w.download.click()
        self.assertEqual(w.waiting[1][1]["ids"], [3])
        self.assertFalse(w.download.isEnabled())
        w.jobs.clear.click()
        self.assertEqual(w.download.text(), "Download (2)")
        deliver(w.transfer, "skipped", 1, "HTTP 404", "https://example.org/1.jpg")
        self.assertEqual(w.download.text(), "Download (3)")
        w.transfer.worker_finished(0)
        w.download.click()
        w.transfer.row.clear.click()
        deliver(w.transfer, "queue_size", 1, [1])
        self.assertEqual(w.download.text(), "Download (2)")
        w.transfer.row.stop.click()
        w.transfer.worker_finished(1)
        self.assertEqual(w.download.text(), "Download (3)")

    def test_duplicate_click_does_not_redispatch_after_save(self):
        w = self.window
        self.images()
        w.load_search(1)
        w.grid.item(0).setSelected(True)
        w.download.click()
        w.download.click()
        w.grid.item(1).setSelected(True)
        w.download.click()
        deliver(w.transfer, "saved", 1, "one.jpg")
        w.transfer.worker_finished(0)
        self.assertEqual([call.args[1]["ids"] for call in self.transfer.call_args_list], [[1], [2]])
        deliver(w.transfer, "saved", 2, "two.jpg")
        w.transfer.worker_finished(0)
        self.assertFalse(w.busy)

    def test_queued_scan_captures_settings_and_manual_download_uses_new_values(self):
        w = self.window
        w.visit.click()
        w.links.input.setPlainText("https://example.org/page")
        w.links.auto_download.setChecked(True)
        w.replace_spaces.setChecked(True)
        w.download_threads.setValue(4)
        w.links.scan.click()
        w.path.setText(str(w.root / "later"))
        w.folder_format.setText("{site}")
        w.resolve_conflicts.setChecked(False)
        w.replace_spaces.setChecked(False)
        w.download_threads.setValue(2)
        w.query.setText("summer")
        w.links.auto_download.setChecked(False)
        w.discovery.worker_finished(0)
        deliver(w.discovery, "scan_links_batch", ["https://example.org/1.jpg"])
        deliver(w.discovery, "scanned")
        with patch.object(w, "start") as start:
            w.discovery.worker_finished(0)
            auto = start.call_args.kwargs
            self.assertEqual((auto["query"], auto["folder"], auto["folder_format"]),
                             ("spring", str(w.root / "original"), "{query}"))
            self.assertTrue(auto["resolve_conflicts"])
            self.assertEqual(auto["names"]["space_replacement"], "_")
            self.assertEqual(auto["threads"], 4)
            self.assertEqual(w.links.query.text(), "summer")
            self.assertFalse(w.links.download.isEnabled())
            w.links.input.setPlainText("https://example.org/2.jpg")
            w.links.show_scanned(w.links.inputs)
            w.links.query.setText("winter")
            w.links.download.click()
            manual = start.call_args.kwargs
            self.assertEqual((manual["query"], manual["folder"], manual["folder_format"]),
                             ("winter", str(w.root / "later"), "{site}"))
            self.assertFalse(manual["resolve_conflicts"])
            self.assertIsNone(manual["names"]["space_replacement"])
            self.assertEqual(manual["threads"], 2)

    def test_enabling_automatic_download_mid_scan_applies_to_next_scan(self):
        w = self.window
        w.links.input.setPlainText("https://example.org/page")
        w.links.scan.click()
        w.links.auto_download.setChecked(True)
        deliver(w.discovery, "scan_links_batch", ["https://example.org/1.jpg"])
        w.discovery.worker_finished(0)
        self.transfer.assert_not_called()
