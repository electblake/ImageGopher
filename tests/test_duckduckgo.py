import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, Mock, patch

from playwright.sync_api import Error

from imagegopher.library import library
from imagegopher.provider import BING, DUCK, ENABLED
from imagegopher.worker import download, visit


class DuckDuckGoTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.db = library(self.root)
        self.addCleanup(self.db.close)
        self.settings = {"duckduckgo.com": dict(timeout=9000, index_interval=25, download_interval=750, quote_queries=True)}
        self.browser = self.enterContext(patch("imagegopher.backend.browser.browser_context"))
        self.emit = self.enterContext(patch("imagegopher.worker.emit"))
        self.page = MagicMock(url="https://duckduckgo.com/?q=flowers")
        self.page.locator.return_value.filter.return_value.first.is_visible.return_value = False
        self.browser.return_value.__enter__.return_value.pages = [self.page]

    def test_thumbnail_404_continues_to_next_result_and_provider(self):
        self.settings["www.bing.com"] = self.settings["duckduckgo.com"].copy()
        missing = dict(image="https://cdn.example/missing.jpg", url="https://example.org/post",
                       title="Flower", width=1600, height=900, thumbnail="https://example.org/thumb")
        rose = dict(missing, image="https://cdn.example/rose.jpg", thumbnail="https://example.org/rose")
        self.page.wait_for_event.return_value.json.return_value = {"results": [missing, rose]}
        self.page.request.get.side_effect = [Error("404 Not Found\nCall log:"), Mock(body=lambda: b"rose")]
        grid = self.page.locator.return_value.first
        grid.get_attribute.return_value = ""
        grid.locator.return_value.evaluate_all.return_value = []
        visit(self.root, self.db, [(DUCK, "flowers"), (BING, "flowers")], "flowers", 1,
              self.settings, total_limit=2)
        rows = self.db.execute("SELECT url, preview FROM images")
        self.assertEqual([tuple(row) for row in rows], [(rose["image"], b"rose")])
        self.emit.assert_any_call("provider_complete", "www.bing.com")
        self.emit.assert_called_with("indexed", 1)

    def test_other_thumbnail_errors_propagate(self):
        result = dict(image="https://cdn.example/flower.jpg", url="https://example.org/post",
                      title="Flower", width=1600, height=900, thumbnail="https://example.org/thumb")
        self.page.wait_for_event.return_value.json.return_value = {"results": [result]}
        error = Error("503 Service Unavailable\nCall log: GET https://example.org/404")
        self.page.request.get.side_effect = error
        with self.assertRaises(Error) as raised:
            visit(self.root, self.db, [(DUCK, "flowers")], "flowers", 1, self.settings, total_limit=2)
        self.assertIs(raised.exception, error)

    def test_automatic_index_waits_for_results_and_pages_to_limit(self):
        page = self.page
        first = page.wait_for_event.return_value
        following = page.expect_response.return_value
        flower = dict(image="https://cdn.example/flower.jpg", url="https://example.org/post",
                      title="Flower", width=1600, height=900, thumbnail="https://example.org/thumb")
        second = dict(flower, image="https://cdn.example/rose.jpg", thumbnail="https://example.org/rose")
        first.json.return_value = {"results": [flower], "next": "/i.js?s=1"}
        batch = {"results": [flower, second], "next": "/i.js?s=3"}
        following.__enter__.return_value.value.json.return_value = batch
        responses = [Mock(), Mock()]
        for response, body in zip(responses, [b"flower", b"rose"]):
            response.body.return_value = body
        page.request.get.side_effect = responses
        visit(self.root, self.db, [(DUCK, "flowers")], "flowers", 2, self.settings, total_limit=1500)
        self.browser.assert_called_once_with(self.root, headless=False)
        predicate, = page.expect_response.call_args.args
        self.assertFalse(predicate(Mock(url="https://duckduckgo.com/i.js", status=202)))
        self.assertTrue(predicate(Mock(url="https://duckduckgo.com/i.js?q=flowers", status=200)))
        self.assertIn("ia=images", page.goto.call_args.args[0])
        page.evaluate.assert_called_once_with("window.scrollTo(0, document.documentElement.scrollHeight)")
        self.assertEqual([c.args[0] for c in page.request.get.call_args_list],
                         [flower["thumbnail"], second["thumbnail"]])
        for response in responses:
            response.dispose.assert_called_once()
        page.wait_for_timeout.assert_called_once_with(25)
        self.assertEqual(tuple(self.db.execute("SELECT provider,site FROM searches").fetchone()),
                         (DUCK, "duckduckgo.com"))
        rows = self.db.execute("SELECT url,source,title,width,height,preview FROM images ORDER BY id")
        self.assertEqual([tuple(row) for row in rows],
                         [(item["image"], flower["url"], "Flower", 1600, 900, preview)
                          for item, preview in [(flower, b"flower"), (second, b"rose")]])
        self.emit.assert_called_with("indexed", 2)

    def test_mixed_download_uses_original_and_duck_settings(self):
        self.db.execute("INSERT INTO searches(id,provider,query) VALUES(1,?,'flowers')", (ENABLED,))
        self.db.execute("""INSERT INTO images(id,search_id,url,source,preview)
                         VALUES(1,1,'https://cdn.example/flower.jpg','https://example.org/post',X'01')""")
        self.db.execute("INSERT INTO image_origins VALUES(1,?,'duckduckgo.com')", (DUCK,))
        with patch("imagegopher.backend.browser.sync_playwright") as playwright:
            get = playwright.return_value.__enter__.return_value.request.new_context.return_value.get
            get.return_value.body.return_value = b"GIF89a" + bytes(40)
            download(self.root, self.db, 1, [1], self.root, "{site}", self.settings, 1, 1, resolve_conflicts=True)
        self.assertEqual(get.call_args.args, ("https://cdn.example/flower.jpg",))
        self.assertEqual(get.call_args.kwargs["headers"]["Referer"], "https://example.org/")
        self.assertEqual(get.call_args.kwargs["timeout"], 9000)
        path = Path(self.db.execute("SELECT saved FROM images").fetchone()[0])
        self.assertEqual(path.parent, self.root / "duckduckgo.com")
        self.assertEqual(path.read_bytes(), get.return_value.body.return_value)
