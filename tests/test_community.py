import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from gallery_dl import extractor
from PySide6.QtGui import QImage

from imagegopher.backend.browser import browser_context
from imagegopher.backend.gallery_dl import is_gallery_list, supports_url
from imagegopher.provider import DEVIANTART, EROME, IMGUR, PORNGIFPIC, REDGIFS, SITES, target
from imagegopher.provider.registry import PROVIDERS


class CommunityTests(unittest.TestCase):
    settings = dict(timeout=5000, quote_queries=False, index_interval=50)

    def test_deviantart_search_indexes_art_and_uses_thumbnail(self):
        site = "www.deviantart.com"
        _, url = target(DEVIANTART, "red & blue", {site: self.settings})
        self.assertEqual(url, "https://www.deviantart.com/search?q=red+%26+blue")
        source = SITES[DEVIANTART] + "artist/art/Colors-123"
        media = "https://example.org/colors.jpg"
        item = dict(url=source, title="Colors", author=dict(username="artist"),
                    is_deleted=False, published_time="1234567890",
                    content=dict(src=media, width=900, height=600),
                    thumbs=[dict(width=100, src="small"), dict(width=300, src="preview")])
        page = Mock()
        with patch("gallery_dl.extractor.deviantart.DeviantartSearchExtractor.deviations", return_value=[item]), \
             patch("imagegopher.provider.deviantart.request_bytes", return_value=b"thumb") as preview:
            rows = list(PROVIDERS[DEVIANTART].open(page, url, set(), 5000))
        self.assertEqual(rows, [((media, source, "Colors", 900, 600), b"thumb")])
        preview.assert_called_once_with(page, "preview", 5000)

    def test_porngifpic_uses_native_search_and_links_to_pins(self):
        site = "www.porngifpic.com"
        _, url = target(PORNGIFPIC, "Emma Watson", {site: self.settings})
        self.assertEqual(url, "https://www.porngifpic.com/search/Emma%20Watson")
        key = "0123456789abcdef01234567"
        media = "https://cdn.porngifpic.com/example.webp"
        pin = dict(_id=key, slug="example-" + key, title="Example", image=media, width=640, height=480)
        source = SITES[PORNGIFPIC] + "pin/example-" + key
        responses = [dict(pins=[dict(pin, image=media + "?seen")], totalPages=2),
                     dict(pins=[pin], totalPages=2)]
        requests = []

        def search(endpoint, params):
            requests.append((endpoint, params.copy()))
            return responses[params["pg"] - 1]

        pixels = b"P6\n640 480\n255\n" + bytes(640 * 480 * 3)
        with patch("gallery_dl.extractor.porngifpic.PorngifpicExtractor.request_json", side_effect=search), \
             patch("imagegopher.provider.porngifpic.request_bytes", return_value=pixels) as preview:
            rows = list(PROVIDERS[PORNGIFPIC].open(Mock(), url, {media + "?seen"}, 5000))
        self.assertEqual(requests, [(SITES[PORNGIFPIC] + "api/pins", {"search": "Emma Watson", "pg": n})
                                    for n in (1, 2)])
        (metadata, thumbnail), = rows
        self.assertEqual(metadata, (media, source, "Example", 640, 480))
        self.assertEqual(QImage.fromData(thumbnail).size().toTuple(), (320, 240))
        preview.assert_called_once()
        self.assertTrue(supports_url(source))
        self.assertTrue(supports_url(SITES[PORNGIFPIC] + "board/example-" + key))

    def test_redgifs_clips_and_niche_pages(self):
        provider = PROVIDERS[REDGIFS]
        page = Mock()
        site, url = target(REDGIFS, "A & B", {"www.redgifs.com": self.settings})
        self.assertEqual(url, "https://www.redgifs.com/gifs/A%20%26%20B")
        clip = dict(id="clip", description="A & B", width=1280, height=720, createDate=1700000000,
                    urls=dict(hd="https://media.redgifs.com/clip.mp4", thumbnail="https://media.redgifs.com/t.jpg"))
        with patch("gallery_dl.extractor.redgifs.RedgifsAPI._call", side_effect=[
            dict(gifs=[clip], pages=1), dict(niches=[dict(id="art", name="Art")], pages=2),
            dict(niches=[dict(id="photo", name="Photo")], pages=2),
        ]), patch("imagegopher.provider.redgifs.request_bytes", return_value=b"preview"):
            self.assertEqual(list(provider.open(page, url, set(), 5000)), [
                (("https://media.redgifs.com/clip.mp4", "https://www.redgifs.com/watch/clip",
                  "A & B", 1280, 720), b"preview")])
            batches = list(provider.forum_pages(page, "art", self.settings, print))
        self.assertEqual(batches, [[("https://www.redgifs.com/niches/art", "Art")],
                                   [("https://www.redgifs.com/niches/photo", "Photo")]])
        page.wait_for_timeout.assert_called_once_with(50)
        self.assertTrue(supports_url(batches[0][0][0]))
        self.assertTrue(is_gallery_list(extractor.find("https://www.redgifs.com/users/user/collections")))

    def test_erome_search_follows_listing_after_viewing_album(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        context = self.enterContext(browser_context(root, headless=True))
        page = context.pages[0]
        base = SITES[EROME]
        pages = {
            base + "search?q=art": '<a class="album-title" href="/a/one">One</a><a rel="next" href="/next"></a>',
            base + "next": '<a class="album-title" href="/a/two">Two</a>',
        }
        for name in ("one", "two"):
            pages[base + "a/" + name] = f"""
                <div class="media-group"><div class="img" data-src="https://cdn.example/{name}.jpg">
                <img class="img-front" src="/preview" width="640" height="480"></div></div>"""
        context.route(base + "**", lambda route: route.fulfill(
            content_type="text/html", body=pages[route.request.url]) if route.request.resource_type == "document"
            else route.abort())
        provider = PROVIDERS[EROME]
        albums = list(provider.forum_pages(page, "art", self.settings, print))
        self.assertEqual(albums, [[[base + "a/one", "One"]], [[base + "a/two", "Two"]]])
        self.assertTrue(supports_url(albums[0][0][0]))
        with patch("imagegopher.provider.erome.request_bytes", return_value=b"preview"):
            results = list(provider.open(page, base + "search?q=art", {"https://cdn.example/one.jpg"}, 5000))
        self.assertEqual(results, [(("https://cdn.example/two.jpg", base + "a/two", "Two", 640, 480), b"preview")])

    def test_imgur_full_album_and_single_image(self):
        provider = PROVIDERS[IMGUR]
        page = Mock()
        url = "https://imgur.com/search?q=art"
        posts = [dict(is_album=True, title="Album", id="abcDE"), dict(is_album=False, title="Image", id="fghIJ")]
        date = "2025-01-01T00:00:00Z"

        def media(key):
            return dict(id=key, metadata={}, ext="jpeg", created_at=date, width=640, height=480)

        with patch("gallery_dl.extractor.imgur.ImgurAPI.gallery_search", return_value=posts), \
             patch("gallery_dl.extractor.imgur.ImgurAPI.album", return_value=dict(
                 created_at=date, media=[media(f"abcd{i}") for i in range(4)])), \
             patch("gallery_dl.extractor.imgur.ImgurAPI.image", return_value=dict(media=[media("fghIJ")])), \
             patch("imagegopher.provider.imgur.request_bytes", return_value=b"preview"):
            albums = list(provider.forum_pages(page, "art", self.settings, print))
            rows = list(provider.open(page, url, set(), 5000))
        self.assertEqual(albums, [[("https://imgur.com/a/abcDE", "Album")]])
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[3][0][:3], ("https://i.imgur.com/abcd3.jpg", albums[0][0][0], "Album"))
        self.assertEqual(rows[4][0][:3], ("https://i.imgur.com/fghIJ.jpg", "https://imgur.com/fghIJ", "Image"))
        self.assertTrue(is_gallery_list(extractor.find(url)))
        self.assertFalse(is_gallery_list(extractor.find(albums[0][0][0])))
