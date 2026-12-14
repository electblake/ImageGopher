import unittest

import yt_dlp
from gallery_dl import ytdl

from imagegopher.backend.yt_dlp import check_links, list_extractors, supports_url


class YtDlpTests(unittest.TestCase):
    def test_gallery_dl_discovers_yt_dlp(self):
        self.assertIs(ytdl.import_module(None), yt_dlp)

    def test_catalog_excludes_generic_matching(self):
        self.assertIs(list_extractors(), list_extractors())
        self.assertFalse(supports_url("https://example.invalid/page"))

    def test_check_links_preserves_order_and_duplicates(self):
        youtube = "https://www.youtube.com/watch?v=BaW_jenozKc"
        vimeo = "https://vimeo.com/123456789"
        links = [youtube, "https://example.invalid/page", vimeo, youtube]
        self.assertEqual(check_links(links), [youtube, vimeo, youtube])
