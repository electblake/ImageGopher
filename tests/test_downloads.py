import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from imagegopher.library import library
from imagegopher.outputs import NameOptions
from imagegopher.worker import Download, run_downloads


class DownloadTests(unittest.TestCase):
    def test_certificate_failure_does_not_cancel_independent_requests(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        db = library(root)
        self.addCleanup(db.close)
        jobs = [Download(i, f"https://{host}/{i}", root, {}, 5000, host, "provider.test", {}, False)
                for i, host in enumerate(("bad.test", "good.test"), 1)]
        error = ConnectionError("certificate hostname mismatch")
        response = Mock(ok=True, headers={})
        response.body.return_value = b"GIF89a" + bytes(100)
        with (patch("imagegopher.backend.browser.sync_playwright") as playwright,
              patch("imagegopher.worker.emit") as emit):
            get = playwright.return_value.__enter__.return_value.request.new_context.return_value.get
            get.side_effect = [error, response]
            with self.assertRaises(ConnectionError) as raised:
                run_downloads(db, jobs, {}, 1, 1)
        self.assertIs(raised.exception, error)
        emit.assert_any_call("log", "[download] provider.test - 1 saved - 0 skipped - 1 failed")
        self.assertEqual(get.call_count, 2)
        emit.assert_any_call("image_failed", 1, jobs[0].url, str(error))
        emit.assert_any_call("saved", 2, str(root / "image-000002.gif"))

    def test_retry_after_spaces_later_downloads_without_replaying_the_blocked_file(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        db = library(root)
        self.addCleanup(db.close)
        jobs = [Download(key, f"https://{host}/{key}", root, {}, 5000, host, "provider.test", {"site": 2}, False)
                for key, host in enumerate(["a.test", "a.test", "b.test"], 1)]
        now = 0
        requests = []

        def advance(seconds):
            nonlocal now
            now += seconds

        def get(url, **kwargs):
            requests.append((url, now))
            if url == jobs[0].url:
                return Mock(url=url, ok=False, status=429, headers={"retry-after": "10"})
            return Mock(ok=False, status=404, headers={})

        with (patch("imagegopher.backend.browser.sync_playwright") as playwright,
              patch("imagegopher.worker.monotonic", side_effect=lambda: now),
              patch("imagegopher.worker.sleep", side_effect=advance),
              patch("imagegopher.worker.emit") as emit):
            playwright.return_value.__enter__.return_value.request.new_context.return_value.get.side_effect = get
            run_downloads(db, jobs, {}, 1, 1)
        self.assertEqual(requests, [(jobs[0].url, 0), (jobs[2].url, 2), (jobs[1].url, 10)])
        emit.assert_any_call("skipped", 1, "HTTP 429", jobs[0].url)

    def test_redirect_cools_down_the_host_that_sent_retry_after(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        db = library(root)
        self.addCleanup(db.close)
        jobs = [Download(key, f"https://{host}/{key}", root, {}, 5000, host, "provider.test", {}, False)
                for key, host in enumerate(["origin.test", "origin.test", "cdn.test"], 1)]
        now = 0
        requests = []

        def advance(seconds):
            nonlocal now
            now += seconds

        def get(url, **kwargs):
            requests.append((url, now))
            if url == jobs[0].url:
                return Mock(url="https://cdn.test/image", ok=False, status=503, headers={"retry-after": "5"})
            return Mock(url=url, ok=False, status=404, headers={})

        with (patch("imagegopher.backend.browser.sync_playwright") as playwright,
              patch("imagegopher.worker.monotonic", side_effect=lambda: now),
              patch("imagegopher.worker.sleep", side_effect=advance),
              patch("imagegopher.worker.emit")):
            playwright.return_value.__enter__.return_value.request.new_context.return_value.get.side_effect = get
            run_downloads(db, jobs, {}, 1, 1)
        self.assertEqual(requests, [(jobs[0].url, 0), (jobs[1].url, 0), (jobs[2].url, 5)])

    def test_mp4_saved_only_for_providers_with_direct_video_support(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        db = library(root)
        self.addCleanup(db.close)
        mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(mp4)

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/clip.mp4"
        jobs = [Download(key, url, root, {}, 5000, "127.0.0.1", "provider.test", {}, False, allow_mp4=allowed)
                for key, allowed in [(1, True), (2, False)]]
        with patch("imagegopher.worker.emit") as emit:
            run_downloads(db, jobs, {"cookies": [], "origins": []}, 1, 1)
        self.assertEqual((root / "video-000001.mp4").read_bytes(), mp4)
        emit.assert_any_call("skipped", 2, "Non-image response: video/mp4", url)

    def test_concurrent_hosts_and_serialized_results(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        db = library(root)
        self.addCleanup(db.close)
        arrivals = []
        lock = threading.Lock()
        ready = threading.Event()
        coordinator = threading.get_ident()
        events = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                with lock:
                    arrivals.append(self.path)
                    if len(arrivals) == 3:
                        ready.set()
                ready.wait(10)
                self.send_response(429 if self.path == "/4" else 200)
                self.end_headers()
                self.wfile.write(b"<html>Homepage</html>" if self.path == "/1" else b"GIF89a" + bytes(40))

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

        def record(*event):
            self.assertEqual(threading.get_ident(), coordinator)
            events.append(event)

        jobs = []
        for key, host in enumerate(["127.0.0.1"] * 3 + ["localhost"] * 2, 1):
            url = f"http://{host}:{server.server_port}/{key}"
            db.execute("INSERT INTO images(id, url) VALUES(?, ?)", (key, url))
            names = NameOptions(remove_non_alphanumeric=key == 3)
            jobs.append(Download(key, url, root, {}, 15000, host, "provider.test", {}, True, names))
        original = root / "image-000002.gif"
        original.write_bytes(b"original")
        (root / "image-000002.1.gif").write_bytes(b"first copy")
        with patch("imagegopher.worker.emit", record):
            run_downloads(db, jobs, {"cookies": [], "origins": []}, 3, 2)

        self.assertCountEqual(arrivals[:3], ["/1", "/2", "/4"])
        self.assertEqual(original.read_bytes(), b"original")
        self.assertIn(("saved", 2, str(root / "image-000002.2.gif")), events)
        self.assertIn(("saved", 3, str(root / "image000003.gif")), events)
        self.assertEqual([event[0] for event in events[:3]], ["log"] * 3)
        self.assertCountEqual([e[1] for e in events if e[0] == "saved"], [2, 3, 5])
        self.assertIn(("skipped", 1, "Non-image response: text/html", jobs[0].url), events)
        self.assertIn(("skipped", 4, "HTTP 429", jobs[3].url), events)
        for key, path in db.execute("SELECT id, saved FROM images"):
            if key in (1, 4):
                self.assertIsNone(path)
            else:
                self.assertEqual(Path(path).read_bytes(), b"GIF89a" + bytes(40))
