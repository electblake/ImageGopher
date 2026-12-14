import unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton

from imagegopher.app import Window
from imagegopher.backend import browser
from imagegopher.links import LinksTab
from imagegopher.provider import FAMOUSBOARD, SITES, VIPER
from imagegopher.provider.registry import LINK_SCANNERS
from imagegopher.outputs import NameOptions, link_batches, link_directories
from imagegopher.worker import scan_links


class LinksTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_gallery_worker_and_handoff_after_reordering(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        tab = window.galleries
        window.tabs.tabBar().moveTab(2, 0)
        window.tabs.setCurrentWidget(tab)
        existing = "https://example.org/photo.jpg"
        window.links.input.setPlainText(existing)
        window.links.query.setText("Collection")
        first = "https://www.deviantart.com/example"
        second = "https://www.deviantart.com/another"
        tab.input.setPlainText("\n".join([first, first + "/", existing, second]))
        self.assertFalse(tab.send.isEnabled())
        tab.scan.click()
        self.assertTrue(tab.input.isReadOnly())
        self.assertTrue(window.process.waitForFinished(15000))
        self.assertEqual(window.process.exitCode(), 0, window.output.toPlainText())
        expected = [first + "/gallery", second + "/gallery"]
        self.assertEqual(tab.results.toPlainText().splitlines(), expected)
        tab.send.click()
        self.assertIs(window.tabs.currentWidget(), window.links)
        self.assertFalse(window.history_dock.isHidden())
        self.assertEqual(window.history_list.count(), 0)
        self.assertEqual(window.links.query.text(), "Collection")
        window.tabs.setCurrentWidget(tab)
        tab.clear.click()
        rows = window.history_list
        rows.itemWidget(rows.item(0)).findChildren(QPushButton)[0].click()
        self.assertEqual(tab.urls, expected)
        tab.send.click()
        self.assertEqual(window.links.input.toPlainText().splitlines(), [existing, *expected])
        self.assertEqual(window.links.results.rowCount(), 0)
        window.tabs.setCurrentWidget(window.search_tab)
        self.assertFalse(window.history_dock.isHidden())

    def test_gallery_scan_without_queued_links(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        tab = window.galleries
        tab.input.setPlainText("https://example.org/photo.jpg")
        tab.scan.click()
        self.assertTrue(window.process.waitForFinished(15000))
        self.assertEqual(window.process.exitCode(), 0, window.output.toPlainText())
        self.assertEqual(tab.summary.text(), "0 gallery links")
        self.assertFalse(tab.send.isEnabled())
        tab.clear.click()
        self.assertFalse(tab.scan.isEnabled())
        self.assertEqual(tab.summary.text(), "")

    def test_supported_post_and_direct_image_do_not_open_chrome(self):
        links = ["https://viper.to/threads/12345-title?p=123#post123", "https://example.org/picture.jpg"]
        with patch("imagegopher.backend.browser.browser_context") as context:
            self.assertEqual(scan_links(self.root, links, {VIPER: dict(timeout=5000, index_interval=0)}), links)
            thread = "https://viper.to/threads/12345-title"
            self.assertEqual(scan_links(self.root, [thread], {}), [thread])
        context.assert_not_called()

    def test_thread_with_empty_title_uses_viper_pagination(self):
        url = "https://viper.to/threads/603-"
        self.assertEqual(LINK_SCANNERS[VIPER].scan_target(url), url)

    def test_viper_scans_thread_once_from_any_page_before_extractor_matching(self):
        self.check_thread_scan(VIPER, "threads/3996309-Kiernan-Shipka")

    def test_famousboard_scans_thread_once_from_any_page(self):
        self.check_thread_scan(FAMOUSBOARD, "threads/221-Keira-Knightley")

    def check_thread_scan(self, provider, path):
        site = SITES[provider]
        thread = site + path
        visited = []

        def render(route):
            url = route.request.url
            visited.append(url)
            next_page = {thread: "/page2", thread + "/page2": "/page3"}
            pager = ""
            if url in next_page:
                pager = f'<form class="pagination"><a rel="next" href="{path}{next_page[url]}?s=abc">Next</a></form>'
            route.fulfill(content_type="text/html", body=f'''
                <base href="{site}">
                <a href="https://example.org/navigation.jpg">Navigation</a>
                <div id="post_message_123"><blockquote class="postcontent">
                  <a href="https://example.org/common.jpg">Repeated</a>
                  <a href="https://example.org/{len(visited)}.png">Photo</a>
                  <a href="https://example.org/unknown">Unsupported</a>
                </blockquote></div>{pager}''')

        with browser.browser_context(self.root, headless=True) as context:
            context.route(site + "threads/**", render)
            with patch("imagegopher.backend.browser.browser_context") as session, patch("imagegopher.worker.emit"):
                session.return_value.__enter__.return_value = context
                settings = {provider: dict(timeout=5000, index_interval=0)}
                found = scan_links(self.root, [thread + "/page11", thread + "/page2", thread], settings)
        self.assertEqual(visited, [thread, thread + "/page2", thread + "/page3"])
        self.assertEqual(found, ["https://example.org/common.jpg", "https://example.org/1.png",
                                 "https://example.org/2.png", "https://example.org/3.png"])

    def test_scan_multiple_pages_and_direct_links_without_following_children(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b'<link rel="icon" href="data:,">')
                if self.path == "/one":
                    self.wfile.write(b'''
                        <base href="/photos/">
                        <a href="a.jpg"><img alt="preview"></a>
                        <a href="a.jpg">duplicate</a>
                        <a href="/next">Next page</a>
                        <a href="mailto:test@example.com">Contact</a>
                        <a href="https://imx.to/i/abc123">Image</a>''')
                if self.path == "/two":
                    self.wfile.write(b'''
                        <a href="/photos/a.jpg">Same image</a>
                        <script>document.body.appendChild(document.createElement("a")).href = "/b.png"</script>''')

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        thread = Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        tab = window.links
        window.tabs.setCurrentWidget(tab)
        inputs = [base + "/one", base + "/direct.gif", base + "/two"]
        tab.input.setPlainText("\n".join(inputs))
        tab.scan.click()
        self.assertTrue(window.process.waitForFinished(20000))
        self.assertEqual(window.process.exitCode(), 0, window.output.toPlainText())
        expected = [base + "/photos/a.jpg", "https://imx.to/i/abc123", base + "/direct.gif", base + "/b.png"]
        self.assertEqual(tab.selected(), expected)
        self.assertEqual(tab.input.toPlainText().splitlines(), inputs)
        self.assertEqual(set(tab.host_filters), {"127.0.0.1", "imx.to"})
        tab.host_filters["imx.to"].click()
        self.assertEqual(tab.selected(), [expected[0], *expected[2:]])
        tab.check.click()
        self.assertTrue(window.process.waitForFinished(15000))
        self.assertEqual(tab.selected(), expected)
        self.assertEqual(requests, ["/one", "/two"])
        tab.clear.click()
        self.assertFalse(tab.scan.isEnabled())
        self.assertEqual(tab.results.rowCount(), 0)

    def test_host_filters_preserve_individual_selection_and_reset_on_check(self):
        tab = LinksTab()
        self.addCleanup(tab.close)
        tab.controls(False, True)
        urls = ["https://imx.to/i/abc123", "https://cdn.example.org/a.jpg", "https://imx.to/i/xyz789"]
        tab.input.setPlainText("\n".join(urls + ["https://example.invalid/page"]))
        tab.show_checked(urls)
        self.assertEqual(set(tab.host_filters), {"imx.to", "example.org"})
        self.assertTrue(all(box.isChecked() for box in tab.host_filters.values()))
        self.assertEqual(tab.selected(), urls)
        tab.results.item(0, 0).setCheckState(Qt.Unchecked)
        tab.host_filters["imx.to"].click()
        self.assertEqual([tab.results.isRowHidden(i) for i in range(4)], [True, False, True, True])
        self.assertEqual(tab.selected(), [urls[1]])
        tab.host_filters["example.org"].click()
        self.assertFalse(tab.download.isEnabled())
        tab.host_filters["imx.to"].click()
        self.assertEqual(tab.selected(), [urls[2]])
        tab.show_checked(urls)
        self.assertEqual(tab.selected(), urls)
        self.assertFalse(tab.results.isRowHidden(3))
        tab.clear.click()
        self.assertTrue(tab.host_bar.isHidden())
        self.assertEqual(tab.host_filters, {})

    def test_domain_filters_and_batch_limits(self):
        tab = LinksTab()
        self.addCleanup(tab.close)
        hosts = [f"img{i}.imagevenue.com" for i in range(12)]
        urls = [f"https://{host}/a.jpg" for host in hosts]
        other = ["https://www.example.co.uk/a.jpg", "https://images.example.co.uk/b.jpg"]
        tab.show_scanned(urls + other)
        self.assertEqual(set(tab.host_filters), {"imagevenue.com", "example.co.uk"})
        self.assertEqual(tab.host_filters["imagevenue.com"].text(), "imagevenue.com (12)")
        tab.host_filters["imagevenue.com"].click()
        self.assertEqual(tab.selected(), other)
        batches = link_batches(urls + other, 3, 2)
        self.assertEqual(len(batches), 3)
        self.assertCountEqual([url for batch in batches for url in batch], urls + other)
        self.assertEqual(len(link_batches(urls[:4], 3, 1)), 3)
        self.assertEqual(len(link_batches(urls[:4], 8, 1)), 4)

    def test_gallery_workers_respect_both_limits_for_four_links(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        window.path.setText(str(self.root))
        links = [f"https://img11.imagevenue.com/{i}.jpg" for i in range(4)]
        for threads, per_host, expected in [(3, 1, 1), (4, 2, 2), (3, 4, 3), (8, 8, 4)]:
            with self.subTest(threads=threads, per_host=per_host), patch.object(window, "start_worker") as start:
                window.download_threads.setValue(threads)
                window.threads_per_host.setValue(per_host)
                window.start_download_links(links)
                self.assertEqual(start.call_count, expected)
                self.assertCountEqual([url for c in start.call_args_list for url in c.args[1]["links"]], links)
                self.assertIn(f"1 host · {expected}/{threads} workers · limit {per_host} per host",
                              window.output.toPlainText())
                for _ in range(expected):
                    window.worker_finished(0)

    def test_name_cleanup(self):
        self.assertEqual(NameOptions("_").clean("Café 2!"), "Café_2!")
        self.assertEqual(NameOptions(None, True).clean("Café 2!"), "Café 2")
        names = NameOptions("-", True)
        self.assertEqual(names.clean("Café_2! 画像"), "Café2-画像")
        (self.root / "My-Photos/collection0000").mkdir(parents=True)
        paths = link_directories(["https://example.com/x"], self.root, "My Photos!/{query}", "", names)
        self.assertEqual(paths["example.com"], self.root / "My-Photos/collection0001")

    def test_output_paths_use_each_pasted_link_host(self):
        links = ["https://imx.to/i/abc123", "https://www.flickr.com/photos/user/albums/12345"]
        base = self.root / date.today().isoformat()
        for number in range(2):
            paths = link_directories(links, self.root, "{date}/{site}/{query}", "")
            for host in ("imx.to", "www.flickr.com"):
                self.assertEqual(paths[host], base / host / f"collection-{number:04d}")
            paths["imx.to"].mkdir(parents=True)
        paths = link_directories(links, self.root, "{site}", "")
        self.assertEqual(paths["www.flickr.com"], self.root / "www.flickr.com")

    def test_gallery_batch_reports_missing_link_and_processes_later_urls(self):
        body = b"GIF89a" + bytes(100)
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                if self.path == "/missing.gif":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/gif")
                self.end_headers()
                self.wfile.write(body)

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        thread = Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        window.path.setText(str(self.root))
        window.folder_format.setText("{site}")
        base = f"http://127.0.0.1:{server.server_port}"
        links = [base + path for path in ("/first.gif", "/missing.gif", "/last.gif")]
        window.start_download_links(links)
        self.assertTrue(window.process.waitForFinished(15000))
        self.assertEqual(window.process.exitCode(), 4, window.output.toPlainText())
        self.assertEqual(requests, ["/first.gif", "/missing.gif", "/last.gif"])
        self.assertEqual((self.root / "127.0.0.1/last.gif").read_bytes(), body)
        self.assertIn("Processed 3 of 3 links · Failed 1", window.status.text())
        self.assertEqual(window.files_saved, 2)
        self.assertIn(links[1], window.output.toPlainText())
        requests.clear()
        window.threads_per_host.setValue(2)
        window.start_download_links([base + "/a/same.gif", base + "/b/same.gif", base + "/other.gif"])
        self.assertEqual(len(window.extra_workers), 1)
        for process in [window.process, *window.extra_workers]:
            if process.state() != process.ProcessState.NotRunning:
                self.assertTrue(process.waitForFinished(15000))
            self.assertEqual(process.exitCode(), 0, window.output.toPlainText())
        self.assertFalse(window.busy)
        self.assertTrue(window.resolve_conflicts.isChecked())
        self.assertEqual(len(requests), 3)
        self.assertEqual((self.root / "127.0.0.1/same.gif").read_bytes(), body)
        self.assertEqual((self.root / "127.0.0.1/same.1.gif").read_bytes(), body)
        self.assertEqual((self.root / "127.0.0.1/other.gif").read_bytes(), body)
        self.assertIn("Processed 3 of 3 links · Failed 0", window.status.text())
        self.assertEqual((window.files_saved, window.files_skipped), (3, 0))
        window.resolve_conflicts.setChecked(False)
        window.start_download_links([base + "/a/same.gif"])
        self.assertTrue(window.process.waitForFinished(15000))
        self.assertEqual((window.files_saved, window.files_skipped), (0, 1))
        self.assertEqual(len(requests), 3)

        self.assertEqual(window.space_replacement.text(), "_")
        window.replace_spaces.setChecked(True)
        window.space_replacement.setText("-")
        window.remove_non_alphanumeric.setChecked(True)
        window.folder_format.setText("My Photos!/{site}")
        window.start_download_links([base + "/new%20photo!.gif"])
        self.assertTrue(window.process.waitForFinished(15000))
        self.assertEqual(window.process.exitCode(), 0, window.output.toPlainText())
        self.assertEqual((self.root / "My-Photos/127001/new-photo.gif").read_bytes(), body)

    def test_check_and_download_without_profile_or_search_history(self):
        body = b"GIF89a" + bytes(100)
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "image/gif")
                self.end_headers()
                self.wfile.write(body)

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        thread = Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        tab = window.links
        window.tabs.setCurrentWidget(tab)
        self.assertFalse(window.history_dock.isHidden())
        self.assertEqual(window.downloads_dock.windowTitle(), "Downloads")
        url = f"http://127.0.0.1:{server.server_port}/images/photo.gif"
        tab.input.setPlainText(f"  {url}  \n\n{url}\nhttps://example.invalid/page\nhttps://imx.to/i/abc123")
        tab.check.click()
        self.assertTrue(window.process.waitForFinished(15000))
        self.assertEqual(window.process.exitCode(), 0, window.output.toPlainText())
        self.assertEqual(requests, [])
        tab.clear.click()
        rows = window.history_list
        rows.itemWidget(rows.item(0)).findChildren(QPushButton)[0].click()
        self.assertEqual(tab.results.rowCount(), 3)
        self.assertEqual(tab.results.item(1, 0).text(), "Unsupported")
        self.assertEqual(tab.selected(), [url, "https://imx.to/i/abc123"])
        self.assertFalse(tab.download.isEnabled())
        tab.host_filters["imx.to"].click()
        window.query.setText("  Summer photos  ")
        self.assertEqual(tab.query.text(), "  Summer photos  ")
        window.path.setText(str(self.root))
        window.folder_format.setText("{site}/{query}")
        self.assertTrue(tab.download.isEnabled())
        tab.download.click()
        self.assertTrue(window.process.waitForFinished(15000))
        self.assertEqual(window.process.exitCode(), 0, window.output.toPlainText())
        self.assertEqual(requests, ["/images/photo.gif"])
        self.assertEqual((self.root / "127.0.0.1/Summer photos/photo.gif").read_bytes(), body)
        tab.query.setText("   ")
        tab.download.click()
        self.assertTrue(window.process.waitForFinished(15000))
        self.assertEqual(window.process.exitCode(), 0, window.output.toPlainText())
        self.assertEqual((self.root / "127.0.0.1/collection-0000/photo.gif").read_bytes(), body)
        self.assertEqual(window.query.text(), "   ")
        self.assertEqual(window.db.execute("SELECT count(*) FROM searches").fetchone()[0], 0)
        tab.input.appendPlainText("https://example.org/other.jpg")
        self.assertEqual(tab.results.rowCount(), 0)
        self.assertFalse(tab.download.isEnabled())
        window.tabs.setCurrentIndex(0)
        self.assertFalse(window.history_dock.isHidden())
        window.history_dock.hide()
        window.tabs.setCurrentWidget(tab)
        window.tabs.setCurrentIndex(0)
        self.assertTrue(window.history_dock.isHidden())
