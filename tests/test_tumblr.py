import unittest
from unittest.mock import Mock, patch

from imagegopher.backend.gallery_dl import check_links
from imagegopher.provider import TUMBLR, target
from imagegopher.provider.registry import PROVIDERS


def photo(key):
    return {"type": "image", "media": [
        dict(url=f"https://media.tumblr.com/{key}-small.jpg", width=250, height=300),
        dict(url=f"https://media.tumblr.com/{key}.jpg", width=1000, height=1200),
    ]}


def post(key, *photos):
    return dict(blog_name="flowers", id=key, summary="Garden", tags=["spring flowers"],
                content=[dict(type="text"), *photos])


class TumblrTests(unittest.TestCase):
    def setUp(self):
        self.provider = PROVIDERS[TUMBLR]
        self.page = Mock()
        self.settings = dict(timeout=5000, quote_queries=True, index_interval=25)
        self.api = self.enterContext(patch("imagegopher.provider.tumblr.search_extractor")).return_value.api
        self.api.api_key = "test-key"

    def test_search_uses_largest_image_and_small_preview_once(self):
        _, term = target(TUMBLR, "spring flowers", {"www.tumblr.com": self.settings})
        self.api._call.return_value = {"timeline": {"elements": [post(123, photo(1), photo(2))]}}
        with patch("imagegopher.provider.tumblr.request_bytes", return_value=b"thumb") as fetch:
            rows = list(self.provider.open(self.page, term, {"https://media.tumblr.com/1.jpg"}, 5000))
        self.assertEqual(self.api._call.call_args.args[1]["query"], '"spring flowers"')
        self.assertEqual(rows, [(("https://media.tumblr.com/2.jpg", "https://www.tumblr.com/flowers/123",
                                  "Garden", 1000, 1200), b"thumb")])
        fetch.assert_called_once_with(self.page, "https://media.tumblr.com/2-small.jpg", 5000)

    def test_forums_only_sends_photosets_and_authenticates_every_page(self):
        self.api._call.side_effect = [
            {"timeline": {"elements": [post(1, photo(1))], "_links": {"next": {"query_params": {"cursor": "a"}}}}},
            {"timeline": {"elements": [post(2, photo(2), photo(3))],
                          "_links": {"next": {"query_params": {"cursor": "b"}}}}},
            {"timeline": {"elements": []}},
        ]
        pages = list(self.provider.forum_pages(self.page, "spring flowers", self.settings, print))
        self.assertEqual(pages, [[], [("https://www.tumblr.com/flowers/2", "flowers · 2 photos · Garden #spring flowers")], []])
        self.assertEqual([call.args[1] for call in self.api._call.call_args_list[1:]],
                         [dict(cursor="a", api_key="test-key"), dict(cursor="b", api_key="test-key")])
        links = [pages[1][0][0], "https://flowers.tumblr.com/post/123/garden", "https://www.tumblr.com/flowers"]
        self.assertEqual(check_links(links), links)
