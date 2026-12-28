import json
import unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from PySide6.QtCore import QProcess, Qt, QUrl
from PySide6.QtWidgets import QApplication, QPushButton

from imagegopher.app import Window
from imagegopher.backend import browser
from imagegopher.links import LinksTab
from imagegopher.provider import FAMOUSBOARD, IMAGEFAP, SITES, VIPER
from imagegopher.provider.registry import LINK_SCANNERS
from imagegopher.outputs import LinkQueue, NameOptions, link_directories
from imagegopher.worker import scan_links


class LinksTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_gallery_lists_expand_in_links_and_restore_from_history(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        tab = window.links
        window.tabs.tabBar().moveTab(1, 0)
        window.tabs.setCurrentWidget(tab)
        direct = "https://example.org/photo.jpg"
        first = "https://www.deviantart.com/example"
        second = "https://www.deviantart.com/another"
        inputs = [first, first + "/", direct, second, first + "/gallery"]
        tab.input.setPlainText("\n".join(inputs))
        tab.query.setText("Collection")
        tab.scan.click()
        self.assertTrue(tab.input.isReadOnly())
        self.assertTrue(window.discovery.process.waitForFinished(15000))
        self.assertEqual(window.discovery.process.exitCode(), 0, window.output.toPlainText())
        expected = [first + "/gallery", direct, second + "/gallery"]
        self.assertEqual(tab.selected(), expected)
        self.assertEqual(set(tab.host_filters), {"example.org", "deviantart.com"})
        tab.clear.click()
        rows = window.history_list
        rows.itemWidget(rows.item(0)).findChildren(QPushButton)[0].click()
        self.assertEqual(tab.inputs, inputs)
        self.assertEqual(tab.query.text(), "Collection")
        self.assertEqual(tab.selected(), expected)

    def test_flickr_album_list_expands_but_single_album_stays_local(self):
        listing = "https://www.flickr.com/photos/artist/albums"
        album = listing + "/12345"
        with patch("gallery_dl.extractor.flickr.FlickrAPI") as api, patch("imagegopher.worker.emit"):
            api.return_value.urls_lookupUser.return_value = {"nsid": "42", "path_alias": "artist"}
            api.return_value.photosets_getList.return_value = [{"id": "12345"}]
            self.assertEqual(scan_links(self.root, [listing, album], {}), [album])
            api.return_value.photosets_getList.assert_called_once_with("42")
            api.return_value.photosets_getPhotos.assert_not_called()

    def test_nested_lists_from_page_share_deduplication_with_inputs(self):
        profile = "https://www.imagefap.com/profile/artist"
        folder = "https://www.imagefap.com/organizer/456/"
        gallery = "https://www.imagefap.com/gallery/123"
        with (patch.object(browser, "browser_context"), patch("imagegopher.worker.emit"),
              patch.object(browser, "page_links", return_value=[profile, folder]),
              patch("gallery_dl.extractor.imagefap.ImagefapUserExtractor.folders", return_value=["456"]),
              patch("gallery_dl.extractor.imagefap.ImagefapFolderExtractor.galleries",
                    return_value=[("123", "Gallery", "Folder")]) as galleries):
            providers = {IMAGEFAP: dict(timeout=5000, index_interval=0)}
            self.assertEqual(scan_links(self.root, ["https://example.org/page", gallery], providers), [gallery])
            galleries.assert_called_once()

    def test_discovered_disabled_listing_is_not_expanded(self):
        profile = "https://www.imagefap.com/profile/artist"
        with (patch.object(browser, "browser_context"), patch("imagegopher.worker.emit"),
              patch.object(browser, "page_links", return_value=[profile]),
              patch("gallery_dl.extractor.imagefap.ImagefapUserExtractor.folders") as folders):
            self.assertEqual(scan_links(self.root, ["https://example.org/page"], {}), [profile])
            folders.assert_not_called()

    def test_unlisted_extractor_auto_downloads_silently(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        window.path.setText(str(self.root))
        tab = window.links
        url = "https://imx.to/i/abc123"
        tab.input.setPlainText(url)
        tab.auto_download.click()
        tab.scan.click()
        with patch.object(window, "start") as start:
            self.assertTrue(window.discovery.process.waitForFinished(15000))
            self.assertEqual(start.call_args.kwargs["action"], "download_links")
            self.assertEqual(start.call_args.kwargs["links"], [url])
        self.assertEqual(tab.inputs, [])
        self.assertNotIn("imx.to", window.output.toPlainText())
        self.assertFalse(tab.download.isEnabled())

    def test_empty_listing_has_no_downloadable_rows(self):
        with (patch("gallery_dl.extractor.pinterest.PinterestAPI.boards", return_value=[]),
              patch.object(browser, "browser_context") as session, patch("imagegopher.worker.emit")):
            self.assertEqual(scan_links(self.root, ["https://ca.pinterest.com/artist/"], {}), [])
            session.assert_not_called()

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
        self.assertTrue(window.discovery.process.waitForFinished(20000))
        self.assertEqual(window.discovery.process.exitCode(), 0, window.output.toPlainText())
        expected = [base + "/photos/a.jpg", "https://imx.to/i/abc123", base + "/direct.gif", base + "/b.png"]
        self.assertEqual(tab.selected(), expected)
        self.assertEqual(tab.input.toPlainText().splitlines(), inputs)
        self.assertEqual(set(tab.host_filters), {"127.0.0.1", "imx.to"})
        tab.host_filters["imx.to"].click()
        self.assertEqual(tab.selected(), [expected[0], *expected[2:]])
        tab.check.click()
        self.assertTrue(window.discovery.process.waitForFinished(15000))
        self.assertEqual(tab.selected(), expected)
        self.assertEqual(requests, ["/one", "/two"])
        tab.clear.click()
        self.assertFalse(tab.scan.isEnabled())
        self.assertEqual(tab.results.rowCount(), 0)

    def test_host_filters_wrap_when_resized(self):
        tab = LinksTab()
        self.addCleanup(tab.close)
        tab.show_scanned([f"https://sample{i}.com/image" for i in range(30)])
        tab.resize(850, 720)
        tab.show()
        self.app.processEvents()
        boxes = tab.host_filters.values()
        rows = len({box.y() for box in boxes})
        self.assertGreater(rows, 1)
        self.assertEqual(tab.host_bar.area.horizontalScrollBar().maximum(), 0)
        tab.resize(1700, 720)
        self.app.processEvents()
        self.assertLess(len({box.y() for box in boxes}), rows)
        self.assertTrue(all(box.geometry().right() < tab.host_bar.area.viewport().width() for box in boxes))

    def test_invert_hosts_and_visible_links(self):
        tab = LinksTab()
        self.addCleanup(tab.close)
        tab.controls(False, True)
        urls = ["https://imx.to/1", "https://imx.to/2", "https://example.org/3"]
        tab.show_scanned(urls)
        self.assertEqual(tab.host_bar.selection_count.text(), "(2/2)")
        self.assertEqual(tab.results.selection_count.text(), "(3/3)")
        tab.results.item(0, 0).setCheckState(Qt.Unchecked)
        self.assertEqual(tab.results.selection_count.text(), "(2/3)")
        tab.host_filters["example.org"].click()
        self.assertEqual(tab.host_bar.selection_count.text(), "(1/2)")
        self.assertEqual(tab.results.selection_count.text(), "(1/2)")
        tab.results.invert_selection.click()
        self.assertEqual(tab.selected(), [urls[0]])
        tab.host_bar.invert_selection.click()
        self.assertEqual(tab.selected(), [urls[2]])
        tab.results.invert_selection.click()
        self.assertFalse(tab.download.isEnabled())
        self.assertEqual(tab.results.selection_count.text(), "(0/1)")
        tab.host_bar.invert_selection.click()
        self.assertEqual(tab.selected(), [urls[0]])
        self.assertEqual(tab.download.text(), "Download (1)")
        tab.host_bar.select_none.click()
        self.assertEqual(tab.host_bar.selection_count.text(), "(0/2)")
        self.assertEqual(tab.results.selection_count.text(), "(0/0)")

    def test_bulk_result_selection_preserves_hidden_links(self):
        tab = LinksTab()
        self.addCleanup(tab.close)
        tab.controls(False, True)
        urls = ["https://imx.to/1", "https://imx.to/2", "https://example.org/3"]
        tab.show_scanned(urls)
        tab.results.item(0, 0).setCheckState(Qt.Unchecked)
        tab.host_filters["imx.to"].click()
        tab.results.select_none.click()
        self.assertFalse(tab.download.isEnabled())
        tab.host_bar.select_all.click()
        self.assertEqual(tab.selected(), [urls[1]])
        tab.host_filters["imx.to"].click()
        tab.results.select_all.click()
        self.assertEqual(tab.download.text(), "Download (1)")
        tab.host_bar.select_all.click()
        self.assertEqual(tab.selected(), urls[1:])

    def test_host_filters_preserve_individual_selection_and_reset_on_check(self):
        tab = LinksTab()
        self.addCleanup(tab.close)
        tab.controls(False, True)
        urls = ["https://imx.to/i/abc123", "https://cdn.example.org/a.jpg", "https://imx.to/i/xyz789"]
        tab.input.setPlainText("\n".join(urls + ["https://example.invalid/page"]))
        tab.show_checked(urls)
        self.assertEqual(tab.results.item(1, 1).text(), "example.org")
        self.assertEqual(set(tab.host_filters), {"imx.to", "example.org"})
        self.assertTrue(all(box.isChecked() for box in tab.host_filters.values()))
        self.assertEqual(tab.selected(), urls)
        tab.results.item(0, 0).setCheckState(Qt.Unchecked)
        tab.host_filters["imx.to"].click()
        self.assertEqual([tab.results.isRowHidden(i) for i in range(3)], [True, False, True])
        self.assertEqual(tab.selected(), [urls[1]])
        tab.host_filters["example.org"].click()
        self.assertFalse(tab.download.isEnabled())
        tab.host_filters["imx.to"].click()
        self.assertEqual(tab.selected(), [urls[2]])
        tab.host_bar.select_none.click()
        self.assertFalse(tab.download.isEnabled())
        tab.host_bar.select_all.click()
        self.assertEqual(tab.selected(), urls[1:])
        self.assertTrue(tab.download.isEnabled())
        tab.show_checked(urls)
        self.assertEqual(tab.selected(), urls)
        self.assertEqual(tab.results.rowCount(), 3)
        self.assertEqual(tab.summary.text(), "3 of 4 supported")
        tab.clear.click()
        self.assertTrue(tab.host_bar.isHidden())
        self.assertEqual(tab.host_filters, {})

    def test_domain_filters_and_queue_limits(self):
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
        self.assertEqual(LinkQueue(urls[:4], 3, 1).workers, 3)
        self.assertEqual(LinkQueue(urls[:4], 8, 1).workers, 4)

    def test_fast_worker_takes_more_links_while_slow_host_is_capped(self):
        slow = ["https://slow.example/1", "https://slow.example/2"]
        fast = ["https://fast.example/1", "https://fast.example/2", "https://third.example/1"]
        queue = LinkQueue(slow + fast, 2, 1)
        self.assertEqual(queue.take(), slow[0])
        for url in (fast[0], fast[2], fast[1]):
            self.assertEqual(queue.take(), url)
            queue.complete(url)
        self.assertIsNone(queue.take())
        queue.complete(slow[0])
        self.assertEqual(queue.take(), slow[1])
        queue.complete(slow[1])
        self.assertIsNone(queue.take())

    def test_gallery_workers_respect_both_limits_for_four_links(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        window.path.setText(str(self.root))
        links = [f"https://img11.imagevenue.com/{i}.jpg" for i in range(4)]
        for threads, per_host, expected in [(3, 1, 1), (4, 2, 2), (3, 4, 3), (8, 8, 4)]:
            with self.subTest(threads=threads, per_host=per_host), patch.object(window.transfer, "start_worker") as start:
                window.download_threads.setValue(threads)
                window.threads_per_host.setValue(per_host)
                with patch.object(QProcess, "write") as write:
                    window.start_download_links(links)
                self.assertEqual(start.call_count, expected)
                self.assertEqual([json.loads(c.args[0]) for c in write.call_args_list], links[:expected])
                self.assertIn(f"hosts=1 workers={expected}/{threads} per_host={per_host}",
                              window.output.toPlainText())
                for _ in range(expected):
                    window.transfer.worker_finished(0)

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

    def test_links_uses_gallery_dl_native_retry_for_transient_502(self):
        requests = []
        body = b"GIF89a" + bytes(100)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                if len(requests) == 1:
                    self.send_error(502)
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
        window.start_download_links([f"http://127.0.0.1:{server.server_port}/photo.gif"])
        self.assertTrue(window.transfer.process.waitForFinished(20000))
        self.assertEqual(window.transfer.process.exitCode(), 0, window.output.toPlainText())
        self.assertEqual(requests, ["/photo.gif", "/photo.gif"])
        output = window.output.toPlainText()
        self.assertIn("[WARNING] [worker=1 item=1] [downloader.http] '502 Bad Gateway'", output)
        self.assertIn("(1/5)", output)
        self.assertIn("saved=1 skipped=0 warnings=1 errors=0 exit=0", output)
        self.assertEqual((self.root / "127.0.0.1/photo.gif").read_bytes(), body)
        self.assertEqual((window.transfer.link_count, window.transfer.files_saved, window.transfer.link_failures), (1, 1, 0))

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
        self.assertTrue(window.transfer.process.waitForFinished(15000))
        self.assertEqual(window.transfer.process.exitCode(), 4, window.output.toPlainText())
        self.assertEqual(requests, ["/first.gif", "/missing.gif", "/last.gif"])
        self.assertEqual((self.root / "127.0.0.1/last.gif").read_bytes(), body)
        self.assertIn("Processed 3 of 3 links - Failed 1", window.status.text())
        self.assertEqual(window.transfer.files_saved, 2)
        self.assertIn(links[1], window.output.toPlainText())
        self.assertIn("[ERROR] [worker=1 item=2] [download]", window.output.toPlainText())
        self.assertIn("[INFO] [worker=1 item=3] Completed", window.output.toPlainText())
        requests.clear()
        window.threads_per_host.setValue(2)
        window.start_download_links([base + "/a/same.gif", base + "/b/same.gif", base + "/other.gif"])
        self.assertEqual(len(window.transfer.extra_workers), 1)
        for process in [window.transfer.process, *window.transfer.extra_workers]:
            if process.state() != process.ProcessState.NotRunning:
                self.assertTrue(process.waitForFinished(15000))
            self.assertEqual(process.exitCode(), 0, window.output.toPlainText())
        self.assertFalse(window.busy)
        self.assertTrue(window.resolve_conflicts.isChecked())
        self.assertEqual(len(requests), 3)
        self.assertEqual((self.root / "127.0.0.1/same.gif").read_bytes(), body)
        self.assertEqual((self.root / "127.0.0.1/same.1.gif").read_bytes(), body)
        self.assertEqual((self.root / "127.0.0.1/other.gif").read_bytes(), body)
        self.assertIn("Processed 3 of 3 links - Failed 0", window.status.text())
        self.assertEqual((window.transfer.files_saved, window.transfer.files_skipped), (3, 0))
        window.resolve_conflicts.setChecked(False)
        window.start_download_links([base + "/a/same.gif"])
        self.assertTrue(window.transfer.process.waitForFinished(15000))
        self.assertEqual((window.transfer.files_saved, window.transfer.files_skipped), (0, 1))
        self.assertEqual(len(requests), 3)

        self.assertEqual(window.space_replacement.text(), "_")
        window.replace_spaces.setChecked(True)
        window.space_replacement.setText("-")
        window.remove_non_alphanumeric.setChecked(True)
        window.folder_format.setText("My Photos!/{site}")
        window.start_download_links([base + "/new%20photo!.gif"])
        self.assertTrue(window.transfer.process.waitForFinished(15000))
        self.assertEqual(window.transfer.process.exitCode(), 0, window.output.toPlainText())
        self.assertEqual((self.root / "My-Photos/127001/new-photo.gif").read_bytes(), body)

    def test_auto_download_setting_persists_between_sessions(self):
        self.enterContext(patch("imagegopher.app.ROOT", self.root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=self.root))
        for expected in (False, True, False):
            window = Window()
            self.assertEqual(window.links.auto_download.isChecked(), expected)
            window.links.auto_download.click()
            window.close()

    def image_server(self):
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
        return f"http://127.0.0.1:{server.server_port}/images", requests, body

    def test_gallery_video_choice_does_not_block_images(self):
        base, requests, body = self.image_server()
        w = Window(no_profile=True)
        self.addCleanup(w.close)
        w.path.setText(str(self.root))
        w.add_site("imgur.com")
        row = w.added_sites["imgur.com"]
        row.jobs["Links"].setCheckState(Qt.Checked)
        with patch("imagegopher.app.link_site", return_value="imgur.com"):
            w.start_download_links([base + "/still.gif", base + "/movie.mp4"])
            self.assertTrue(w.transfer.process.waitForFinished(15000))
            self.assertEqual(requests, ["/images/still.gif"], w.output.toPlainText())
            row.jobs["Videos"].setCheckState(Qt.Checked)
            w.start_download_links([base + "/movie.mp4"])
            self.assertTrue(w.transfer.process.waitForFinished(15000))
            self.assertEqual(requests, ["/images/still.gif", "/images/movie.mp4"], w.output.toPlainText())

    def test_scan_automatically_downloads_all_supported_links(self):
        base, requests, body = self.image_server()
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        window.tabs.setCurrentWidget(window.links)
        window.path.setText(str(self.root))
        window.folder_format.setText("{site}/{query}")
        window.download_threads.setValue(1)
        tab = window.links
        tab.query.setText("Scanned")
        urls = [f"{base}/first.gif", f"{base}/second.gif"]
        tab.input.setPlainText("\n".join(urls))
        self.assertFalse(tab.auto_download.isChecked())
        tab.auto_download.click()
        tab.scan.click()
        window.path.setText(str(self.root / "later"))
        window.query.setText("Another query")
        tab.auto_download.click()
        self.assertTrue(window.discovery.process.waitForFinished(15000))
        self.assertEqual(tab.selected(), [])
        self.assertEqual(tab.inputs, [])
        self.assertFalse(tab.scan.isEnabled())
        self.assertEqual(window.transfer.action, "download_links", window.output.toPlainText())
        self.assertTrue(window.transfer.process.waitForFinished(15000))
        self.assertEqual(window.transfer.process.exitCode(), 0, window.output.toPlainText())
        self.assertCountEqual(requests, ["/images/first.gif", "/images/second.gif"])
        for name in ("first.gif", "second.gif"):
            self.assertEqual((self.root / "127.0.0.1/Scanned" / name).read_bytes(), body)

    def test_consecutive_forum_sends_download_only_the_new_batch_to_its_folder(self):
        base, requests, body = self.image_server()
        w = Window(no_profile=True)
        self.addCleanup(w.close)
        w.path.setText(str(self.root))
        w.folder_format.setText("{query}")
        w.links.auto_download.setChecked(True)
        for query in ("Spring", "Summer"):
            url = f"{base}/{query}.gif"
            w.tabs.setCurrentWidget(w.forums)
            w.forums.query.setText(query)
            w.forums.show_results([(url, query)])
            w.forums.send.click()
            self.assertEqual(w.links.selected(), [])
            self.assertFalse(w.links.download.isEnabled())
            w.links.scan.click()
            self.assertTrue(w.discovery.process.waitForFinished(15000))
            self.assertTrue(w.transfer.process.waitForFinished(15000))
            self.assertEqual(w.transfer.process.exitCode(), 0, w.output.toPlainText())
            self.assertEqual((self.root / query / f"{query}.gif").read_bytes(), body)
        self.assertEqual(requests, ["/images/Spring.gif", "/images/Summer.gif"])
        self.assertFalse((self.root / "Spring/Summer.gif").exists())

    def test_forum_query_cannot_redirect_existing_links_download(self):
        base, requests, body = self.image_server()
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        window.path.setText(str(self.root))
        window.folder_format.setText("{query}/{site}")
        tab = window.links
        tab.query.setText("Spring")
        tab.input.setPlainText(base + "/photo.gif")
        tab.show_scanned(tab.inputs)
        window.tabs.setCurrentWidget(window.forums)
        window.forums.query.setText("Summer")
        window.tabs.setCurrentWidget(tab)
        tab.download.click()
        self.assertTrue(window.transfer.process.waitForFinished(15000))
        self.assertEqual(window.transfer.process.exitCode(), 0, window.output.toPlainText())
        self.assertEqual(requests, ["/images/photo.gif"])
        self.assertFalse((self.root / "Summer").exists())
        self.assertEqual((self.root / "Spring/127.0.0.1/photo.gif").read_bytes(), body)

    def test_manual_download_skips_disabled_provider_and_saves_other_links(self):
        base, requests, body = self.image_server()
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        window.path.setText(str(self.root))
        window.folder_format.setText("{site}")
        window.add_site("www.flickr.com")
        tab = window.links
        tab.show_scanned(["https://www.flickr.com/photos/example/12345/", base + "/local.gif"])
        tab.download.click()
        self.assertEqual(tab.inputs, ["https://www.flickr.com/photos/example/12345/"])
        self.assertEqual(tab.selected(), tab.inputs)
        self.assertEqual(window.transfer.total, 1)
        self.assertTrue(window.transfer.process.waitForFinished(15000))
        self.assertEqual(requests, ["/images/local.gif"])
        self.assertEqual((self.root / "127.0.0.1/local.gif").read_bytes(), body)
        self.assertEqual(window.added_sites["www.flickr.com"].jobs["Links"].checkState(), Qt.Unchecked)
        self.assertNotIn("Skipped 1 of 2 selected links", window.output.toPlainText())
        self.assertFalse(window.busy)

    def test_check_and_download_without_profile_or_search_history(self):
        base, requests, body = self.image_server()
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        tab = window.links
        window.tabs.setCurrentWidget(tab)
        self.assertFalse(window.history_dock.isHidden())
        self.assertEqual(window.downloads_dock.windowTitle(), "Downloads")
        url = f"{base}/photo.gif"
        tab.input.setPlainText(f"  {url}  \n\n{url}\nhttps://example.invalid/page\nhttps://imx.to/i/abc123")
        tab.check.click()
        self.assertTrue(window.discovery.process.waitForFinished(15000))
        self.assertEqual(window.discovery.process.exitCode(), 0, window.output.toPlainText())
        self.assertEqual(requests, [])
        tab.clear.click()
        rows = window.history_list
        rows.itemWidget(rows.item(0)).findChildren(QPushButton)[0].click()
        self.assertEqual([tab.results.horizontalHeaderItem(i).text() for i in range(tab.results.columnCount())],
                         ["", "Host", "Link", "Open"])
        self.assertEqual(tab.results.item(1, 3).text(), "Open")
        with patch("imagegopher.links.QDesktopServices") as desktop:
            tab.results.cellClicked.emit(1, 0)
            tab.results.cellClicked.emit(1, 1)
            tab.results.cellClicked.emit(1, 2)
            tab.results.cellClicked.emit(1, 3)
            desktop.openUrl.assert_called_once_with(QUrl("https://imx.to/i/abc123"))
        self.assertEqual(tab.results.rowCount(), 2)
        self.assertEqual(tab.results.item(1, 2).text(), "https://imx.to/i/abc123")
        self.assertEqual(tab.results.item(1, 0).checkState(), Qt.Checked)
        self.assertEqual(tab.summary.text(), "2 of 3 supported")
        self.assertIn("https://example.invalid/page", tab.inputs)
        self.assertEqual(tab.selected(), [url, "https://imx.to/i/abc123"])
        self.assertFalse(tab.download.isEnabled())
        tab.host_filters["imx.to"].click()
        window.query.setText("  Summer photos  ")
        self.assertEqual(tab.query.text(), "  Summer photos  ")
        window.path.setText(str(self.root))
        window.folder_format.setText("{site}/{query}")
        self.assertTrue(tab.download.isEnabled())
        tab.download.click()
        self.assertTrue(window.transfer.process.waitForFinished(15000))
        self.assertEqual(window.transfer.process.exitCode(), 0, window.output.toPlainText())
        self.assertEqual(requests, ["/images/photo.gif"])
        self.assertEqual((self.root / "127.0.0.1/Summer photos/photo.gif").read_bytes(), body)
        self.assertEqual(tab.inputs, ["https://example.invalid/page", "https://imx.to/i/abc123"])
        self.assertEqual(tab.results.rowCount(), 1)
        self.assertTrue(tab.results.isRowHidden(0))
        self.assertFalse(tab.download.isEnabled())
        tab.query.setText("   ")
        tab.input.setPlainText(url)
        tab.show_scanned([url])
        tab.download.click()
        self.assertTrue(window.transfer.process.waitForFinished(15000))
        self.assertEqual(window.transfer.process.exitCode(), 0, window.output.toPlainText())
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
