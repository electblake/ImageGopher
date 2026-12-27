import json
import logging
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QGroupBox, QPushButton

from imagegopher.app import Window
from imagegopher.worker import main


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
        self.process = self.enterContext(patch.object(self.window.discovery, "process"))
        self.enterContext(patch.object(self.window.transfer, "process", self.process))

    def event(self, *values):
        self.process.canReadLine.side_effect = [True, False]
        self.process.readLine.return_value = json.dumps(values).encode()
        next(slot for slot in self.window.slots if slot.active).events(self.process)

    def test_follow_resumes_live_activity_after_scrolling_up(self):
        w = self.window
        w.show()
        self.app.processEvents()
        buttons = [b for b in w.activity_dock.findChildren(QPushButton) if b.parent() == w.activity_dock.widget()]
        self.assertEqual([b.text() for b in buttons], ["Follow", "Copy output", "Clear"])
        follow = next(b for b in buttons if b.text() == "Follow")
        self.assertFalse(follow.isEnabled())
        w.activity_message.emit("\n".join(map(str, range(500))))
        scrollbar = w.output.verticalScrollBar()
        self.assertEqual(scrollbar.value(), scrollbar.maximum())
        self.assertFalse(follow.isEnabled())
        scrollbar.setValue(0)
        self.assertTrue(follow.isEnabled())
        w.activity_message.emit("Still working")
        self.assertEqual(scrollbar.value(), 0)
        self.assertTrue(follow.isEnabled())

        follow.click()
        self.assertFalse(follow.isEnabled())
        bottom = scrollbar.maximum()
        self.assertEqual(scrollbar.value(), bottom)
        w.activity_message.emit("Next update")
        self.assertGreater(scrollbar.maximum(), bottom)
        self.assertEqual(scrollbar.value(), scrollbar.maximum())
        self.assertFalse(follow.isEnabled())
        scrollbar.setValue(0)
        self.assertTrue(follow.isEnabled())
        scrollbar.setValue(scrollbar.maximum())
        self.assertFalse(follow.isEnabled())
        scrollbar.setValue(0)
        w.output.clear()
        self.assertFalse(follow.isEnabled())

    def test_activity_preserves_follow_state_when_viewport_shrinks(self):
        w = self.window
        w.show()
        self.app.processEvents()
        w.activity_message.emit("\n".join(map(str, range(500))))
        scrollbar = w.output.verticalScrollBar()
        w.activity_message.emit("x" * 1000)
        self.app.processEvents()
        self.assertTrue(w.output.horizontalScrollBar().isVisible())
        self.assertEqual(scrollbar.value(), scrollbar.maximum())
        w.activity_message.emit("Next update")
        self.assertEqual(scrollbar.value(), scrollbar.maximum())

        scrollbar.setValue(10)
        w.output.setFixedHeight(w.output.height() - 20)
        self.app.processEvents()
        self.assertEqual(scrollbar.value(), 10)

    def test_activity_follows_logs_and_search_without_known_total(self):
        w = self.window
        self.assertEqual(w.activity_dock.windowTitle(), "Activity")
        self.assertEqual(w.dockWidgetArea(w.activity_dock), Qt.BottomDockWidgetArea)
        logging.getLogger("imagegopher.search").info("Starting search")
        w.start(action="visit")
        self.assertIn("Starting search", w.output.toPlainText())
        self.assertEqual((w.discovery.progress.minimum(), w.discovery.progress.maximum()), (0, 0))
        self.event("indexed", 0)
        w.discovery.finished(0)
        self.assertTrue(w.discovery.row.isHidden())
        self.assertIn("Indexed 0 images", w.output.toPlainText())

    def test_failed_visit_keeps_results_and_marks_only_active_provider(self):
        w = self.window
        hosts = ["kagi.com", "yandex.com", "www.bing.com"]
        for site in hosts:
            if site not in w.added_sites:
                w.add_site(site)
            w.added_sites[site].jobs["Search"].setCheckState(Qt.Checked)
        w.provider.setCurrentIndex(0)
        w.start_visit()
        self.event("provider", hosts[0])
        w.db.execute("INSERT INTO searches VALUES(1,'Enabled providers','roses','','2026-12-13')")
        w.db.execute("INSERT INTO images(id,search_id,url,title,preview,width,height) "
                     "VALUES(1,1,'https://example.org/a.jpg','a',X'01',10,10)")
        w.db.commit()
        self.event("search", 1)
        self.event("image", 1)
        self.event("provider_complete", hosts[0])
        self.event("provider", hosts[1])
        self.event("document_status", 200)
        w.discovery.finished(1)
        w.refresh_last_used()
        self.assertEqual([w.added_sites[s].last_used.text() for s in hosts],
                         ["0 days ago", "failing", "Never"])
        self.assertIn("Not searched: www.bing.com", w.output.toPlainText())
        self.assertEqual(w.grid.count(), 1)
        self.assertTrue(w.select_all.isEnabled())
        self.assertIn("1 indexed", w.status.text())
        w.start_visit()
        self.event("provider", hosts[1])
        self.event("provider_complete", hosts[1])
        w.discovery.finished(0)
        self.assertEqual(w.added_sites[hosts[1]].last_used.text(), "0 days ago")

    def test_http_and_manual_stop_do_not_mark_provider_failing(self):
        w = self.window
        site = "kagi.com"
        w.added_sites[site].jobs["Search"].setCheckState(Qt.Checked)
        for status in (401, 404, 200):
            w.start_visit()
            self.event("provider", site)
            self.event("document_status", status)
            if status == 200:
                w.discovery.stop()
            w.discovery.finished(1)
            self.assertNotEqual(w.added_sites[site].last_used.text(), "failing")

    def test_download_counts_saved_and_skipped(self):
        w = self.window
        w.start(action="download", search=1, ids=[1, 2])
        job = json.loads(self.process.write.call_args.args[0])
        self.assertTrue(job["resolve_conflicts"])
        self.assertEqual((job["threads"], job["threads_per_host"]), (3, 1))
        self.assertEqual(w.transfer.progress.maximum(), 2)
        self.event("saved", 2, "image.jpg")
        self.assertEqual(list(w.transfer.pending), [1])
        self.assertEqual(w.transfer.progress.value(), 1)
        self.assertIn("1/2", w.transfer.progress.text())
        self.event("skipped", 1, "Non-image response: text/html", "https://example.org/image")
        self.assertIn("Skipped (Non-image response: text/html) - https://example.org/image", w.output.toPlainText())
        self.assertEqual(w.transfer.progress.value(), 2)
        self.event("downloaded", "photos")
        w.transfer.finished(0)
        self.assertIn("2/2", w.output.toPlainText())
        self.assertIn("Skipped 1", w.output.toPlainText())

    def test_download_from_partial_search_reaches_worker_and_keeps_pending_selection(self):
        w = self.window
        w.db.execute("INSERT INTO searches(provider,query,site) VALUES('Enabled providers','roses','')")
        w.db.execute("INSERT INTO images(id,search_id,url,source,title,preview,width,height) "
                     "VALUES(1,1,'https://example.org/a.jpg','https://example.org','a',X'01',10,10)")
        w.db.execute("INSERT INTO image_origins VALUES(1,'Yandex Images','yandex.com')")
        w.db.commit()
        w.search = 1
        w.result_web = False
        w.load_search(1)
        w.grid.selectAll()
        w.path.setText(str(w.root))
        w.folder_format.setText("{site}")
        w.resolve_conflicts.setChecked(False)
        w.start_download()
        with (patch("builtins.input", return_value=self.process.write.call_args.args[0]),
              patch("imagegopher.worker.browser.storage_state"),
              patch("imagegopher.worker.emit"), patch("imagegopher.worker.run_downloads") as run):
            main()
        job, = run.call_args.args[1]
        self.assertFalse(job.resolve_conflicts)
        w.transfer.finished(1)
        self.assertIn("1 pending", w.status.text())
        self.assertEqual(w.grid.selectedItems(), [w.grid.item(0)])

    def test_rate_limit_countdown_and_request_activity(self):
        w = self.window
        w.path.setText(str(w.root))
        url = "https://www.deviantart.com/example/gallery"
        w.links.input.setPlainText(url)
        w.auto_enable.click()
        clock = self.enterContext(patch("imagegopher.app.monotonic", return_value=100))
        w.start_download_links([url])
        self.event("link_start", 1, url)
        self.event("extract_request", "www.deviantart.com")
        self.event("extract_response")
        self.event("extract_request", "www.deviantart.com")
        self.event("extract_response")
        self.event("diagnostic", logging.WARNING, "deviantart", "API responded with 429 Too Many Requests")
        self.event("extract_sleep", "api", 130)
        clock.return_value = 112
        w.transfer.refresh_link_progress()
        row = w.link_activity.item(0)
        self.assertIn("API pause   18s left", row.text())
        self.assertIn("429 Too Many Requests", row.text())
        self.assertIn("Request #2", row.text())
        self.assertIn(url, row.toolTip())
        self.assertEqual(w.transfer.progress.value(), 0)
        clock.return_value = 130
        self.event("extract_resume")
        self.event("extract_request", "www.deviantart.com")
        w.transfer.refresh_link_progress()
        self.assertIn("Request #3 to www.deviantart.com", row.text())
        self.assertNotIn("pause", row.text())
        w.transfer.worker_finished(0)

    def test_gallery_file_progress_updates_before_a_link_finishes(self):
        w = self.window
        w.path.setText(str(w.root))
        w.folder_format.setText("{site}")
        url = "https://example.org/gallery"
        w.start_download_links([url])
        self.event("link_start", 1, url)
        self.event("file_saved", "one.jpg")
        self.event("file_skipped", "two.jpg")
        self.event("file_start", "three.jpg")
        self.event("file_progress", 2097152, 1048576, 524288)
        w.transfer.refresh_link_progress()
        self.assertEqual(w.transfer.progress.value(), 0)
        self.assertIn("1 saved   1 skipped", w.transfer.progress.text())
        self.assertIn("50%", w.link_activity.item(0).text())
        self.assertIn("512 KiB/s   three.jpg", w.link_activity.item(0).text())
        self.event("file_saved", "three.jpg")
        self.event("link_complete", 1, url, 0, 1.25)
        self.assertIn(f"[worker=1 item=1] Completed - elapsed=1.250s saved=2 skipped=1 warnings=0 errors=0 exit=0 - {url}",
                      w.output.toPlainText())
        w.transfer.worker_finished(0)
        self.assertIn("2 files saved - 1 skipped", w.status.text())
        self.assertFalse(w.link_timer.isActive())

    def test_link_rate_and_eta_use_recent_completed_links(self):
        w = self.window
        w.path.setText(str(w.root))
        w.download_threads.setValue(1)
        links = [f"https://example.org/{i}" for i in range(4)]
        clock = self.enterContext(patch("imagegopher.app.monotonic", return_value=100))
        self.enterContext(patch("imagegopher.progress.monotonic", clock))
        w.start_download_links(links)
        self.event("link_start", 1, links[0])
        self.event("file_saved", "one.jpg")
        self.event("file_saved", "two.jpg")
        clock.return_value = 101
        w.transfer.refresh_link_progress()
        self.assertIn("0.00 it/s", w.transfer.progress.text())
        self.event("link_complete", 1, links[0], 0, 1.25)
        clock.return_value = 102
        w.transfer.refresh_link_progress()
        self.assertIn("0.50 it/s   00:02   3 left   ETA 00:06", w.transfer.progress.text())
        self.event("link_start", 2, links[1])
        self.event("link_complete", 2, links[1], 4, 1.25)
        clock.return_value = 132
        w.transfer.refresh_link_progress()
        self.assertIn("0.03 it/s   00:32   2 left   ETA 01:00", w.transfer.progress.text())
        w.transfer.worker_finished(4)

    def test_partial_gallery_reports_successes_separately_from_worker_errors(self):
        w = self.window
        w.path.setText(str(w.root))
        links = ["https://www.imagefap.com/gallery.php?gid=1", "https://www.imagefap.com/gallery.php?gid=2"]
        w.links.input.setPlainText(links[0])
        w.auto_enable.click()
        w.start_download_links(links)
        self.event("link_start", 1, links[0])
        self.event("file_saved", "first.jpg")
        self.event("diagnostic", logging.WARNING, "downloader.http", "502 Bad Gateway (1/5)")
        self.event("diagnostic", logging.ERROR, "download", "Failed to download second.jpg")
        self.event("file_saved", "third.jpg")
        self.event("link_complete", 1, links[0], 4, 1.25)
        self.event("link_start", 2, links[1])
        self.event("file_saved", "fourth.jpg")
        self.event("link_complete", 2, links[1], 0, 1.25)
        w.transfer.worker_finished(4)
        output = w.output.toPlainText()
        self.assertRegex(output, r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} \[WARNING\] "
                                 r"\[worker=1 item=1\] \[downloader.http\] 502 Bad Gateway \(1/5\)")
        self.assertIn(f"[ERROR] [worker=1 item=1] Failed - elapsed=1.250s saved=2 skipped=0 warnings=1 errors=1 exit=4 - {links[0]}", output)
        self.assertIn(f"[INFO] [worker=1 item=2] Completed - elapsed=1.250s saved=1 skipped=0 warnings=0 errors=0 exit=0 - {links[1]}", output)
        self.assertEqual((w.transfer.files_saved, w.transfer.link_failures), (3, 1))
        self.assertIn("[download_links] imagefap.com - 1 completed - 1 failed - 2 links", output)

    def test_worker_stderr_preserves_split_lines_and_unterminated_tail(self):
        w = self.window
        w.start(action="visit")
        self.process.readAllStandardError.side_effect = [b"one\r\ntw", b"o\nthree"]
        w.discovery.stderr(self.process)
        w.discovery.stderr(self.process)
        w.discovery.flush_stderr(self.process)
        lines = w.output.toPlainText().splitlines()
        self.assertEqual([line.split("[stderr] ")[1] for line in lines if "[stderr]" in line],
                         ["one", "two", "three"])
        w.discovery.finished(1)

    def test_download_settings_persist_and_reach_worker(self):
        dock = self.window.downloads_dock
        self.assertEqual(dock.windowTitle(), "Downloads")
        self.assertNotIn("Settings", [action.text() for action in self.window.view_menu.actions()])
        self.assertFalse(dock.findChildren(QGroupBox))
        self.assertTrue(dock.isAncestorOf(self.window.path))
        self.assertTrue(dock.isAncestorOf(self.window.folder_format))
        self.assertEqual(self.window.dockWidgetArea(dock), Qt.RightDockWidgetArea)
        self.assertIn(dock.toggleViewAction(), self.window.view_menu.actions())
        self.assertTrue(dock.isAncestorOf(self.window.download_threads))
        self.assertTrue(dock.isAncestorOf(self.window.threads_per_host))
        self.window.download_threads.setValue(5)
        self.window.threads_per_host.setValue(2)
        self.window.settings.sync()
        reopened = Window()
        self.addCleanup(reopened.close)
        with patch.object(reopened.transfer, "process") as process:
            reopened.start(action="download", search=1, ids=[1])
            job = json.loads(process.write.call_args.args[0])
        self.assertEqual((job["threads"], job["threads_per_host"]), (5, 2))
