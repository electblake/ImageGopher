import unittest
from unittest.mock import Mock, call, patch

from gallery_dl import extractor

from imagegopher.backend.gallery_dl import (
    ConcurrentDownloadJob, GalleryProgress, check_links, list_extractors, supports_url,
)


class GalleryDLTests(unittest.TestCase):
    def test_deviantart_api_cooldown_and_activity(self):
        download = ConcurrentDownloadJob("https://www.deviantart.com/example/gallery")
        source = download.extractor
        events = []
        download.out = GalleryProgress(lambda *event: events.append(event))
        responses = [
            Mock(status_code=429, headers=headers, **{"json.return_value": {}})
            for headers in ({}, {}, {}, {"Retry-After": "30"}, {"Retry-After": "75"},
                            {"Retry-After": "Thu, 01 Jan 1970 00:01:50 GMT"})
        ]
        responses.append(Mock(status_code=200, **{"json.return_value": {"user": {}}}))
        source.request = Mock(side_effect=responses)
        source.sleep = sleep = Mock()
        source.items = lambda: iter(source.api.user_profile("example")["user"])
        with (patch("gallery_dl.extractor.deviantart.DeviantartOAuthAPI.authenticate"),
              patch("imagegopher.backend.gallery_dl.time", return_value=100),
              patch("imagegopher.backend.gallery_dl.monotonic", return_value=500)):
            self.assertEqual(download.run(), 0)
        delays = [1, 2, 4, 30, 75, 10]
        self.assertEqual(sleep.call_args_list, [call(delay, "api") for delay in delays])
        self.assertEqual(source.api.delay, 2)
        expected = [("extract_request", "www.deviantart.com"), ("extract_response",)]
        for delay in delays:
            expected.extend([("extract_sleep", "api", 500 + delay), ("extract_resume",),
                             ("extract_request", "www.deviantart.com"), ("extract_response",)])
        self.assertEqual(events, expected)

    def test_catalog_contains_every_extractor_and_its_instances(self):
        catalog = list_extractors()
        self.assertIs(catalog, list_extractors())
        self.assertEqual([info.name for info in catalog], [cls.__name__ for cls in extractor.extractors()])
        thread = next(info for info in catalog if info.name == "VipergirlsThreadExtractor")
        self.assertEqual((thread.category, thread.subcategory), ("vipergirls", "thread"))
        self.assertEqual(thread.root, "https://vipergirls.to")
        self.assertRegex(thread.example, thread.pattern)
        self.assertTrue(any(instance.category == "blogspot" for info in catalog
                            if info.basecategory == "blogger" for instance in info.instances))

    def test_check_links_preserves_supported_urls_in_order(self):
        alias = "https://viper.to/threads/12345-TITLE"
        image = "https://imx.to/i/abc123"
        direct = "https://example.org/photo.jpg"
        links = ["https://www.flickr.com/", alias, image, "https://example.invalid/page", direct, alias]
        self.assertEqual(check_links(links), [alias, image, direct, alias])
        self.assertEqual(check_links([]), [])

    def test_support_depends_on_the_url_path(self):
        self.assertTrue(supports_url("https://www.flickr.com/photos/USER/albums/12345"))
        self.assertFalse(supports_url("https://www.flickr.com/"))

    def test_unknown_site(self):
        self.assertFalse(supports_url("https://example.invalid/page"))
