import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from imagegopher.library import library
from imagegopher.provider import YANDEX, target
from imagegopher.worker import download, visit


def search_state(keys, finished):
    entities = {
        key: {"origUrl": f"https://cdn.example/{key}.jpg?w=900&amp;h=600",
              "image": f"//avatars.mds.yandex.net/i?id={key}&n=13",
              "snippet": {"url": f"https://example.org/{key}"}, "alt": key,
              "origWidth": 900, "origHeight": 600}
        for key in reversed(keys)
    }
    results = {"items": {"keys": keys, "entities": entities},
               "loadNextState": "finished" if finished else "fulfilled",
               "navi": {"next": "/images/search?text=%22roses%22&p=1&numdoc=30"}}
    return json.dumps({"initialState": {"serpList": results}})


class YandexTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.db = library(self.root)
        self.addCleanup(self.db.close)
        self.browser = self.enterContext(patch("imagegopher.backend.browser.browser_context"))
        self.emit = self.enterContext(patch("imagegopher.worker.emit"))
        self.settings = {"yandex.com": dict(timeout=9000, index_interval=0, download_interval=300, quote_queries=True)}
        self.site, self.url = target(YANDEX, "roses", self.settings)
        self.page = Mock(url=self.url)
        self.page.locator.return_value.filter.return_value.first.is_visible.return_value = False
        self.browser.return_value.__enter__.return_value.pages = [self.page]

    def test_pagination_order_deduplication_and_original_download(self):
        self.page.locator.return_value.get_attribute.side_effect = [
            search_state(["red", "pink"], False), search_state(["pink", "white"], True)]
        self.page.request.get.return_value.body.return_value = b"preview"
        visit(self.root, self.db, [(YANDEX, "roses")], "roses", 10, self.settings, total_limit=1500)
        self.browser.assert_called_once_with(self.root, headless=False)
        self.assertEqual([c.args[0] for c in self.page.goto.call_args_list],
                         [self.url, self.url + "&p=1&numdoc=30"])
        self.assertEqual(self.page.request.get.call_args_list, [
            call(f"https://avatars.mds.yandex.net/i?id={key}&n=13", fail_on_status_code=True,
                 timeout=9000) for key in ("red", "pink", "white")])
        self.emit.assert_called_with("indexed", 3)
        row = self.db.execute("SELECT * FROM images WHERE id=3").fetchone()
        self.assertEqual(row["source"], "https://example.org/white")
        self.assertEqual((row["title"], row["width"], row["height"], row["preview"]),
                         ("white", 900, 600, b"preview"))
        with patch("imagegopher.worker.run_downloads") as run:
            download(self.root, self.db, row["search_id"], [3], self.root,
                     "{site}", self.settings, 1, 1, resolve_conflicts=True)
        job, = run.call_args.args[1]
        self.assertEqual(job.url, "https://cdn.example/white.jpg?w=900&h=600")
        self.assertEqual(job.headers["Referer"], "https://example.org/")
        self.assertEqual(job.intervals, {"yandex.com": 0.3})
        self.assertEqual(job.timeout, 9000)

    def test_timeout_on_second_page_keeps_committed_first_page(self):
        self.page.request.get.return_value.body.return_value = b"preview"
        self.page.locator.return_value.get_attribute.side_effect = [
            search_state(["red"], False), PlaywrightTimeoutError("missing results")]
        with self.assertRaises(PlaywrightTimeoutError):
            visit(self.root, self.db, [(YANDEX, "roses")], "roses", 10, self.settings, total_limit=1500)
        reader = library(self.root)
        self.addCleanup(reader.close)
        self.assertEqual(reader.execute("SELECT title FROM images").fetchone()[0], "red")
        self.assertNotIn(call("provider_complete", self.site), self.emit.call_args_list)

    def test_verification_prompt_during_pagination(self):
        def navigate(url, **kwargs):
            loaded = self.page.on.call_args.args[1]
            self.page.url = "https://yandex.com/showcaptcha"
            loaded()
            self.page.url = url
            loaded()

        self.page.goto.side_effect = navigate
        self.page.locator.return_value.get_attribute.return_value = search_state([], True)
        with patch("imagegopher.worker.browser.browser_pid", return_value=456):
            visit(self.root, self.db, [(YANDEX, "roses")], "roses", 10, self.settings, total_limit=1500)
        self.emit.assert_has_calls([call("yandex_verification", 456), call("yandex_verified"),
                                    call("provider_complete", self.site)])

    def test_limit_does_not_load_next_page(self):
        self.page.locator.return_value.get_attribute.return_value = search_state(["red"], False)
        self.page.request.get.return_value.body.return_value = b"preview"
        visit(self.root, self.db, [(YANDEX, "roses")], "roses", 1, self.settings, total_limit=1500)
        self.page.goto.assert_called_once_with(self.url, wait_until="domcontentloaded")
        self.emit.assert_called_with("indexed", 1)

    def test_empty_finished_page_still_has_a_next_link(self):
        self.page.locator.return_value.get_attribute.return_value = search_state([], True)
        visit(self.root, self.db, [(YANDEX, "roses")], "roses", 10, self.settings, total_limit=1500)
        self.page.goto.assert_called_once_with(self.url, wait_until="domcontentloaded")
        self.page.request.get.assert_not_called()
        self.emit.assert_called_with("indexed", 0)
