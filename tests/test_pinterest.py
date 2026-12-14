import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from imagegopher.app import Window
from imagegopher.backend import browser
from imagegopher.backend.gallery_dl import check_links
from imagegopher.provider import PINTEREST, target
from imagegopher.provider.registry import PROVIDERS
from imagegopher.worker import scan_links


class PinterestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.provider = PROVIDERS[PINTEREST]

    def page(self, html):
        context = self.enterContext(browser.browser_context(self.root, headless=True))
        page = context.pages[0]
        page.set_default_timeout(5000)
        page.route("https://pinterest.com/search/**", lambda route: route.fulfill(
            content_type="text/html", body="""<script>
                location.replace("https://ca.pinterest.com" + location.pathname + location.search)
            </script>"""))
        page.route("https://ca.pinterest.com/search/**", lambda route: route.fulfill(
            content_type="text/html", body=html))
        return page

    def test_board_scroll_collects_recycled_cards_and_preserves_country(self):
        page = self.page("""
            <div style="height:130vh" id="feed"></div>
            <script>
            function card(user) {
                return '<div data-test-id="board-card"><a href="/'+user+'/summer/?ref=feed">' +
                       '<h2>Summer &amp; sun</h2>Creator name · 20 Pins</a></div>';
            }
            feed.innerHTML = card('one') + card('two');
            window.onscroll = () => { feed.innerHTML = card('two') + card('three'); };
            </script>""")
        pages = list(self.provider.forum_pages(page, "Summer & sun", {"quote_queries": True}, Mock()))
        self.assertEqual(urlsplit(page.url).path, "/search/boards/")
        self.assertEqual(parse_qs(urlsplit(page.url).query),
                         {"q": ['"Summer & sun"'], "rs": ["content_type_filter"], "filter_location": ["1"]})
        urls = [f"https://ca.pinterest.com/{user}/summer/" for user in ("one", "two", "three")]
        self.assertEqual([entry for batch in pages for entry in batch], [(url, "Summer & sun") for url in urls])
        self.assertEqual(check_links(urls), urls)

    def test_pin_search_less_ai_and_next_batch(self):
        def pin(key):
            return dict(type="pin", id=key, grid_title="Summer " + key,
                        images={"orig": dict(url=f"https://i.pinimg.com/originals/{key}.jpg", width=800, height=900),
                                "236x": dict(url=f"https://i.pinimg.com/236x/{key}.jpg")})

        initial = json.dumps({"initialReduxState": {"pins": {"1": pin("1")}}})
        page = self.page("""
            <script id="__PWS_INITIAL_PROPS__" type="application/json">""" + initial + """</script>
            <button aria-pressed="false" onclick="this.setAttribute('aria-pressed','true')">Less AI</button>
            <div data-test-id="search-feed" style="height:130vh" id="feed"></div>
            <script>
            function card(id) {
                return '<div data-test-id="pin" data-test-pin-id="'+id+'"><a href="/pin/'+id+'/?ref=feed">' +
                       '<img srcset="data:,photo 1x"></a></div>';
            }
            feed.innerHTML = card('1');
            window.onscroll = async () => {
                await fetch('/resource/BaseSearchResource/get/', {method:'POST'});
                feed.innerHTML = card('1') + card('2');
            };
            </script>""")
        page.route("**/resource/BaseSearchResource/get/", lambda route: route.fulfill(
            json={"resource_response": {"data": {"results": [pin("2")]}}}))
        site, url = target(PINTEREST, '"Summer & sun"', {"pinterest.com": {"quote_queries": True}})
        self.assertEqual(site, "pinterest.com")
        self.assertEqual(urlsplit(url).path, "/search/pins/")
        self.assertEqual(parse_qs(urlsplit(url).query)["q"], ['"Summer & sun"'])
        with patch("imagegopher.provider.pinterest.request_bytes", return_value=b"preview") as preview:
            results = list(self.provider.open(page, url, set(), 5000))
        self.assertEqual(page.get_by_role("button", name="Less AI").get_attribute("aria-pressed"), "true")
        self.assertEqual(len(results), 2)
        for i, (metadata, thumbnail) in enumerate(results, 1):
            self.assertEqual(metadata, (f"https://i.pinimg.com/originals/{i}.jpg",
                                        f"https://ca.pinterest.com/pin/{i}/", f"Summer {i}", 800, 900))
            self.assertEqual(thumbnail, b"preview")
            preview.assert_any_call(page, f"https://i.pinimg.com/236x/{i}.jpg", 5000)

    def test_selected_pin_handoff_and_regional_provider_detection(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        pin = "https://ca.pinterest.com/pin/12345/"
        board = "https://ca.pinterest.com/artist/summer/"
        window.links.input.setPlainText(board)
        self.assertEqual(window.missing_link_providers(), ["pinterest.com"])
        window.links.enable_providers.click()
        self.assertIn("pinterest.com", window.selected_hosts())
        self.assertEqual(window.enabled_forums(), {"pinterest.com": PINTEREST})
        window.query.setText("Summer")
        for key, source in enumerate([pin, "https://example.org/pin/1/", pin]):
            window.add_image(dict(id=key, url=f"https://i.pinimg.com/{key}.jpg", source=source,
                                  width=800, height=900, title="Summer", preview=b"", linked=None, saved=None))
        window.grid.selectAll()
        self.assertFalse(window.send_pins.isHidden())
        window.send_pins.click()
        self.assertIs(window.tabs.currentWidget(), window.links)
        self.assertEqual(window.links.inputs, [board, pin])
        self.assertEqual(window.links.query.text(), "Summer")
        with patch.object(browser, "browser_context") as session, patch("imagegopher.worker.emit"):
            self.assertEqual(scan_links(self.root, window.links.inputs, {PINTEREST: {}}), [board, pin])
            session.assert_not_called()

    def test_gallery_dl_profile_queues_boards(self):
        with patch("gallery_dl.extractor.pinterest.PinterestAPI.boards", return_value=[{"url": "/artist/summer/"}]):
            self.assertEqual(scan_links(self.root, ["https://ca.pinterest.com/artist/"], {}),
                             ["https://ca.pinterest.com/artist/summer/"])
