import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from imagegopher.library import library
from imagegopher.outputs import NameOptions
from imagegopher.worker import Download, run_downloads


class DownloadTests(unittest.TestCase):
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
            jobs.append(Download(key, url, root, {}, 15000, host, {}, True, names))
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
