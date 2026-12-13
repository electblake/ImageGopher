import unittest

from imagegopher.gallery import supports_url


class GalleryTests(unittest.TestCase):
    def test_support_depends_on_the_url_path(self):
        self.assertTrue(supports_url("https://www.flickr.com/photos/USER/albums/12345"))
        self.assertFalse(supports_url("https://www.flickr.com/"))

    def test_unknown_site(self):
        self.assertFalse(supports_url("https://example.invalid/page"))
