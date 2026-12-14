import unittest

from gallery_dl import extractor

from imagegopher.backend.gallery_dl import check_links, list_extractors, supports_url


class GalleryDLTests(unittest.TestCase):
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
