import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from PySide6.QtWidgets import QApplication

from imagegopher.app import Window
from imagegopher.backend import browser
from imagegopher.backend.gallery_dl import check_links
from imagegopher.provider import AUTOMATIC, PINTEREST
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

    def test_regional_links_enable_pinterest_without_adding_it_to_search(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        pin = "https://ca.pinterest.com/pin/12345/"
        board = "https://ca.pinterest.com/artist/summer/"
        window.links.input.setPlainText(board + "\n" + pin)
        self.assertEqual(window.missing_link_providers(), ["pinterest.com"])
        window.auto_enable.click()
        self.assertNotIn("pinterest.com", window.selected_hosts())
        self.assertEqual(window.provider.findData("pinterest.com"), -1)
        self.assertNotIn(PINTEREST, AUTOMATIC)
        self.assertEqual(window.enabled_forums(), {})
        self.assertTrue(window.added_sites["pinterest.com"].enabled("Links"))
        window.tabs.setCurrentWidget(window.links)
        window.links.show_scanned([board, pin, "https://pinterest.co.uk/a/"])
        self.assertEqual(window.added_sites["pinterest.com"].results.text(), "3")
        with patch.object(browser, "browser_context") as session, patch("imagegopher.worker.emit"):
            self.assertEqual(scan_links(self.root, window.links.inputs, {PINTEREST: {}}), [board, pin])
            session.assert_not_called()

    def test_gallery_dl_profile_queues_boards(self):
        with patch("gallery_dl.extractor.pinterest.PinterestAPI.boards", return_value=[{"url": "/artist/summer/"}]):
            self.assertEqual(scan_links(self.root, ["https://ca.pinterest.com/artist/"], {}),
                             ["https://ca.pinterest.com/artist/summer/"])
