import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from imagegopher.library import library
from imagegopher.provider import BING, target
from imagegopher.worker import download, visit


def tile(key):
    record = dict(murl=f"https://cdn.example/{key}.jpg", purl=f"https://example.org/{key}",
                  t=f"Flower {key}", turl=f"https://ts1.mm.bing.net/th?id={key}")
    return json.dumps(record), f"https://www.bing.com/images/search?id={key}&exph=720&expw=1280"


class BingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.db = library(self.root)
        self.addCleanup(self.db.close)
        self.browser = self.enterContext(patch("imagegopher.backend.browser.browser_context"))
        self.emit = self.enterContext(patch("imagegopher.worker.emit"))
        self.settings = {"www.bing.com": dict(timeout=9000, index_interval=0, download_interval=750, quote_queries=True)}
        self.site, self.url = target(BING, "flowers", self.settings)
        self.page = Mock(url=self.url)
        self.page.locator.return_value.filter.return_value.first.is_visible.return_value = False
        self.browser.return_value.__enter__.return_value.pages = [self.page]
        self.grid = self.page.locator.return_value.first
        self.tiles = self.grid.locator.return_value.evaluate_all
        self.page.request.get.return_value.body.return_value = b"preview"

    def test_pagination_deduplication_and_original_download(self):
        self.grid.get_attribute.side_effect = ["/images/async?first=2", ""]
        self.tiles.side_effect = [[tile(1)], [tile(1), tile(2)]]
        visit(self.root, self.db, [(BING, "flowers")], "flowers", 5, self.settings, total_limit=1500)
        self.browser.assert_called_once_with(self.root, headless=True)
        self.browser.return_value.__enter__.return_value.new_cdp_session.assert_not_called()
        self.assertEqual([c.args[0] for c in self.page.goto.call_args_list],
                         ["https://www.bing.com/images/search?q=%22flowers%22",
                          "https://www.bing.com/images/async?first=2"])
        self.assertEqual([c.args[0] for c in self.page.request.get.call_args_list],
                         ["https://ts1.mm.bing.net/th?id=1", "https://ts1.mm.bing.net/th?id=2"])
        self.emit.assert_called_with("indexed", 2)
        row = self.db.execute("SELECT * FROM images WHERE id=2").fetchone()
        self.assertEqual(row["source"], "https://example.org/2")
        self.assertEqual((row["title"], row["width"], row["height"], row["preview"]),
                         ("Flower 2", 1280, 720, b"preview"))
        with patch("imagegopher.worker.run_downloads") as run:
            download(self.root, self.db, row["search_id"], [2], self.root,
                     "{site}", self.settings, 1, 1, resolve_conflicts=True)
        job, = run.call_args.args[1]
        self.assertEqual(job.url, "https://cdn.example/2.jpg")
        self.assertEqual(job.headers["Referer"], "https://example.org/")
        self.assertEqual(job.intervals, {"www.bing.com": 0.75})
        self.assertEqual(job.timeout, 9000)

    def test_limit_stops_before_next_page(self):
        self.grid.get_attribute.return_value = "/images/async?first=3"
        self.tiles.return_value = [tile(1), tile(2)]
        visit(self.root, self.db, [(BING, "flowers")], "flowers", 1, self.settings, total_limit=1500)
        self.page.goto.assert_called_once_with(self.url, wait_until="domcontentloaded")
        self.page.request.get.assert_called_once_with("https://ts1.mm.bing.net/th?id=1",
                                                      fail_on_status_code=True, timeout=9000)
        self.emit.assert_called_with("indexed", 1)

    def test_verification_setting_starts_minimized_chrome(self):
        self.settings[self.site]["chrome_verification"] = True
        self.grid.get_attribute.return_value = ""
        self.tiles.return_value = []
        with patch("imagegopher.backend.browser.minimize_window") as minimize:
            visit(self.root, self.db, [(BING, "flowers")], "flowers", 1, self.settings, total_limit=1500)
        self.browser.assert_called_once_with(self.root, headless=False)
        minimize.assert_called_once_with(self.browser.return_value.__enter__.return_value, self.page)
