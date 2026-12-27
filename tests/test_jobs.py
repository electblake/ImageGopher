import base64
import json
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from time import monotonic
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from imagegopher.app import Window
from imagegopher.tasks import CLEARED, PAUSED


class JobTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = Window(no_profile=True)
        self.addCleanup(self.window.close)
        self.window.path.setText(str(self.window.root))
        self.window.download_threads.setValue(1)
        self.window.show()

    def wait_until(self, condition):
        deadline = monotonic() + 20
        while not condition() and monotonic() < deadline:
            QTest.qWait(20)
        self.assertTrue(condition(), self.window.output.toPlainText())

    def server(self, *, interrupt=False):
        requests = []
        release = Event()
        image = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==")

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                if self.path == "/first.gif":
                    release.wait(20)
                    if interrupt:
                        return
                page = self.path == "/"
                self.send_response(200)
                self.send_header("Content-Type", "text/html" if page else "image/gif")
                self.end_headers()
                self.wfile.write(b'<img src="/preview.gif" width="64" height="64">' if page else image)

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        thread = Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.addCleanup(release.set)
        return f"http://127.0.0.1:{server.server_port}", requests, release

    def test_search_and_image_download_share_profile_and_clear_only_waiting_work(self):
        w = self.window
        base, requests, release = self.server()
        host = "127.0.0.1"
        w.save_web_site(host, base + "/")
        w.add_site(host)
        w.added_sites[host].jobs["Search"].setCheckState(Qt.Checked)
        w.provider.setCurrentIndex(w.provider.findData(host))
        w.db.execute("INSERT INTO searches(id,provider,query,site) VALUES(1,'Web page','local',?)", (host,))
        for key, path in enumerate(("/first.gif", "/second.gif"), 1):
            w.db.execute("INSERT INTO images(id,search_id,url,source) VALUES(?,1,?,?)",
                         (key, base + path, base))
        w.db.commit()
        w.start_visit()
        w.start(action="download", search=1, ids=[1, 2], folder=str(w.root), folder_format="{site}")
        w.start_visit()
        self.wait_until(lambda: w.index.isEnabled() and "/first.gif" in requests)
        self.assertEqual(len(w.waiting), 1)
        self.assertTrue(all(job.row.isVisible() for job in w.slots))
        self.assertNotIn("%", w.discovery.progress.text())
        w.discovery.row.pause.click()
        w.jobs.clear.click()
        self.assertEqual(w.waiting, [])
        self.assertEqual(w.jobs.bar.maximum(), 2)
        self.assertTrue(all(slot.active for slot in w.slots))
        w.transfer.row.clear.click()
        self.wait_until(lambda: w.transfer.pending == {1})
        self.assertEqual(w.available_downloads(1, [1, 2]), [2])
        release.set()
        self.wait_until(lambda: not w.transfer.active)
        self.assertNotIn("/second.gif", requests)
        self.assertTrue(w.transfer.row.isHidden())
        self.assertTrue(w.discovery.row.isVisible())
        self.assertEqual(w.discovery.row.pause.text(), "Resume")
        self.assertTrue(w.db.execute("SELECT saved FROM images WHERE id=1").fetchone()[0])
        w.discovery.row.pause.click()
        w.index.click()
        self.wait_until(lambda: not w.busy)
        self.assertEqual(w.grid.count(), 1)
        self.assertTrue(w.jobs.isHidden())

    def test_broken_response_leaves_later_image_downloadable_in_same_worker(self):
        w = self.window
        base, requests, release = self.server(interrupt=True)
        release.set()
        w.save_web_site("127.0.0.1", base + "/")
        w.db.execute("INSERT INTO searches(id,provider,query,site) VALUES(1,'Web page','local','127.0.0.1')")
        for key, path in enumerate(("/first.gif", "/second.gif"), 1):
            w.db.execute("INSERT INTO images(id,search_id,url,source) VALUES(?,1,?,?)",
                         (key, base + path, base))
        w.db.commit()
        w.start(action="download", search=1, ids=[1, 2], folder=str(w.root), folder_format="{site}",
                state={"cookies": [], "origins": []})
        self.wait_until(lambda: not w.busy)
        self.assertEqual(requests, ["/first.gif", "/second.gif"])
        self.assertEqual(w.transfer.exit_code, 1)
        self.assertIn("1 saved - 1 failed - 0 skipped - 0 pending", w.status.text())
        self.assertIn("[download] 127.0.0.1 - 1 saved - 0 skipped - 1 failed", w.output.toPlainText())
        self.assertIsNone(w.db.execute("SELECT saved FROM images WHERE id=1").fetchone()[0])
        self.assertTrue(w.db.execute("SELECT saved FROM images WHERE id=2").fetchone()[0])

    def test_stop_interrupts_gallery_and_never_dispatches_second_link(self):
        w = self.window
        base, requests, release = self.server(interrupt=True)
        w.start_download_links([base + "/first.gif", base + "/second.gif"])
        self.wait_until(lambda: "/first.gif" in requests)
        w.transfer.row.stop.click()
        self.wait_until(lambda: not w.busy)
        self.assertEqual(requests, ["/first.gif"])
        self.assertEqual(w.status.text(), "Stopped")
        self.assertTrue(w.transfer.row.isHidden())

    def test_local_pause_survives_parent_pause_and_pending_job_starts_in_order(self):
        w = self.window
        with patch.object(w.discovery, "start_worker") as start, patch.object(w.transfer, "process"):
            w.start(action="visit")
            w.start_download_links(["https://example.org/a.gif", "https://example.org/b.gif"])
            w.start(action="visit", query="next")
            w.transfer.row.pause.click()
            w.jobs.pause.click()
            self.assertTrue(all(job.flags[PAUSED] for job in w.slots))
            w.jobs.pause.click()
            self.assertFalse(w.discovery.flags[PAUSED])
            self.assertTrue(w.transfer.flags[PAUSED])
            w.transfer.row.clear.click()
            self.assertTrue(w.transfer.flags[CLEARED])
            self.assertFalse(w.discovery.flags[CLEARED])
            self.assertEqual(w.transfer.progress.maximum(), 1)
            self.assertEqual(len(w.waiting), 1)
            w.discovery.worker_finished(0)
            self.assertEqual(start.call_args.args[1]["query"], "next")
            self.assertEqual(w.waiting, [])
            self.assertTrue(w.transfer.row.isVisible())
            w.jobs.stop.click()
            for slot in w.slots:
                self.assertTrue(slot.stopping)
                slot.worker_finished(1)
            self.assertFalse(w.busy)

    def test_clear_recalculates_eta_and_does_not_dispatch_cleared_link(self):
        w = self.window
        links = [f"https://example.org/{i}.gif" for i in range(4)]
        with patch.object(w.transfer, "process") as process, patch("imagegopher.progress.monotonic") as clock:
            clock.return_value = 100
            w.start_download_links(links)
            clock.return_value = 102
            process.canReadLine.side_effect = [True, True, False]
            process.readLine.side_effect = [json.dumps(event).encode() for event in (
                ["link_start", 1, links[0]], ["link_complete", 1, links[0], 0, 2])]
            w.transfer.events(process)
            self.assertIn("ETA 00:06", w.transfer.progress.text())
            w.transfer.row.clear.click()
            self.assertIn("ETA 00:02", w.transfer.progress.text())
            process.canReadLine.side_effect = [True, True, False]
            process.readLine.side_effect = [json.dumps(event).encode() for event in (
                ["link_start", 2, links[1]], ["link_complete", 2, links[1], 0, 2])]
            w.transfer.events(process)
            self.assertEqual(process.write.call_count, 3)
            process.closeWriteChannel.assert_called_once()
            w.transfer.worker_finished(0)
