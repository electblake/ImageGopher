import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from imagegopher.library import library
from imagegopher.provider import FLICKR, target
from imagegopher.worker import download, visit


def photo(key):
    def size(name, width, height):
        return {"data": {"url": f"//live.staticflickr.com/{key}_{name}.jpg",
                         "width": width, "height": height}}

    return {"data": {"ownerNsid": "123@N01", "id": key, "title": f"Photo {key}",
                     "sizes": {"data": {"l": size("large", 768, 1024),
                                        "n": size("small", 240, 320)}}}}


def search_script(entries, end):
    photos = {"_data": entries, "fetchedEnd": end, "totalItems": 3}
    models = [{"data": {"photos": {"data": photos}}}]
    return 'window.data={"main":{"search-photos-lite-models":' + json.dumps(models) + '}};'


class FlickrTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.db = library(self.root)
        self.addCleanup(self.db.close)
        self.browser = self.enterContext(patch("imagegopher.backend.browser.browser_context"))
        self.emit = self.enterContext(patch("imagegopher.worker.emit"))
        self.scripts = self.enterContext(patch("imagegopher.provider.flickr.scripts"))
        self.settings = {"www.flickr.com": dict(timeout=8000, index_interval=0, download_interval=500, quote_queries=True)}
        self.site, self.url = target(FLICKR, "flowers", self.settings)
        self.page = Mock(url=self.url)
        self.page.locator.return_value.filter.return_value.first.is_visible.return_value = False
        self.browser.return_value.__enter__.return_value.pages = [self.page]

    def test_paged_index_and_download(self):
        self.scripts.side_effect = [search_script([photo("1")], False),
                                    search_script([None, photo("1"), photo("2")], True)]
        self.page.request.get.return_value.body.return_value = b"preview"
        visit(self.root, self.db, [(FLICKR, "flowers")], "flowers", 10, self.settings, total_limit=1500)
        self.browser.assert_called_once_with(self.root, headless=True)
        self.assertEqual([c.args[0] for c in self.page.goto.call_args_list],
                         [self.url, self.url + "&page=2"])
        self.assertEqual([c.args[0] for c in self.page.request.get.call_args_list],
                         [f"https://live.staticflickr.com/{key}_small.jpg" for key in (1, 2)])
        self.emit.assert_called_with("indexed", 2)
        row = self.db.execute("SELECT * FROM images WHERE id=2").fetchone()
        self.assertEqual(row["source"], "https://www.flickr.com/photos/123@N01/2/")
        self.assertEqual((row["title"], row["width"], row["height"], row["preview"]),
                         ("Photo 2", 768, 1024, b"preview"))
        with patch("imagegopher.worker.run_downloads") as run:
            download(self.root, self.db, row["search_id"], [2], self.root,
                     "{site}", self.settings, 1, 1, resolve_conflicts=True)
        job, = run.call_args.args[1]
        self.assertEqual(job.url, "https://live.staticflickr.com/2_large.jpg")
        self.assertEqual(job.headers["Referer"], "https://www.flickr.com/")
        self.assertEqual(job.intervals, {"www.flickr.com": 0.5})
        self.assertEqual(job.timeout, 8000)

    def test_empty_search(self):
        self.scripts.return_value = search_script([], True)
        visit(self.root, self.db, [(FLICKR, "flowers")], "flowers", 10, self.settings, total_limit=1500)
        self.page.request.get.assert_not_called()
        self.emit.assert_called_with("indexed", 0)
        self.assertIsNone(self.db.execute("SELECT id FROM searches").fetchone())
