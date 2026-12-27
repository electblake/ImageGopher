import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest.mock import patch

from gallery_dl import extractor

from imagegopher.backend.browser import browser_context, prepare_page
from imagegopher.backend.gallery_dl import is_gallery_list
from imagegopher.provider import BELLAZON, BUNKR, LISTAL, REDDIT, SCROLLLER
from imagegopher.provider.registry import PROVIDERS
from imagegopher.worker import scan_links, search_forums


class ForumGalleryTests(unittest.TestCase):
    settings = dict(timeout=5000, quote_queries=False, index_interval=0)

    def pages(self, provider, documents):
        root = Path(self.enterContext(TemporaryDirectory()))
        context = self.enterContext(browser_context(root, headless=True))
        page = context.pages[0]
        page.set_default_timeout(5000)
        context.route("**/*", lambda route: route.fulfill(
            content_type="text/html", body=documents[route.request.url]))
        return list(PROVIDERS[provider].forum_pages(page, "A & B", self.settings, print))

    def check_links(self, batches, expected):
        self.assertEqual([tuple(row) for batch in batches for row in batch], expected)
        links = [url for url, _ in expected]
        with patch("imagegopher.worker.emit"):
            self.assertEqual(scan_links(None, links, {}), links)

    def test_bellazon_threads_strip_comment_parameters(self):
        batches = self.pages(BELLAZON, {
            "https://www.bellazon.com/main/search/?q=A+%26+B&type=forums_topic&search_in=titles": """
                <main id="ipsLayout__main"><div class="ipsStreamItem">
                <a class="ipsLinkPanel" href="/main/topic/123-title/?do=findComment&comment=3"><span>Title</span></a>
                </div></main>""",
        })
        self.check_links(batches, [("https://www.bellazon.com/main/topic/123-title/", "Title")])
        self.assertTrue(is_gallery_list(extractor.find("https://www.bellazon.com/main/forum/123-models/")))

    def test_bunkr_index_follows_next_and_returns_hosted_albums(self):
        batches = self.pages(BUNKR, {
            "https://balbums.st/?search=A+%26+B": """
                <input id="searchInput"><a href="https://bunkr.cr/a/abc"><h3>First</h3>14 files</a>
                <a href="/?page=2"><span>Next</span> ›</a>""",
            "https://balbums.st/?page=2": """
                <input id="searchInput"><a href="https://bunkr.cr/a/def"><h3>Second</h3></a>""",
        })
        self.check_links(batches, [("https://bunkr.cr/a/abc", "First"), ("https://bunkr.cr/a/def", "Second")])

    def test_listal_people_link_to_pictures(self):
        batches = self.pages(LISTAL, {
            "https://www.listal.com/search/person/A%20%26%20B": """
                <div class="sortfilterbox"></div>
                <div><b><a href="/actor">Actor</a></b><span data-area="person"></span></div>
                <div><b><a href="/movie">Movie</a></b><span data-area="movie"></span></div>""",
        })
        self.check_links(batches, [("https://www.listal.com/actor/pictures", "Actor")])

    def test_scrolller_verification_resumes_collection_search(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        context = self.enterContext(browser_context(root, headless=True))
        page = context.pages[0]
        page.set_default_timeout(5000)
        context.route("**/*", lambda route: route.fulfill(
            content_type="text/html",
            body="<h2>Verifying you are human. This may take a few seconds.</h2>"))
        events = []

        def emit(*event):
            events.append(event)
            if event[0] == "scrolller_verification":
                page.evaluate("""() => {
                    document.body.innerHTML = '<div id="challenge-stage">Verify you are human</div>';
                    setTimeout(() => {
                        document.body.innerHTML = '<a href="/r/art"><div class="x_name">Art</div></a>';
                    }, 100);
                }""")
            if event[0] == "scrolller_verified":
                self.assertEqual(page.locator("#challenge-stage").count(), 0)

        with patch("imagegopher.backend.browser.minimize_window") as minimize:
            batches = list(PROVIDERS[SCROLLLER].forum_pages(page, "art", self.settings, emit))
            minimize.assert_called_once_with(context, page)
        self.assertEqual(events[0][0], "scrolller_verification")
        self.assertGreater(events[0][1], 0)
        self.assertEqual(events[1:], [("scrolller_verified",)])
        self.assertEqual(batches, [[["https://scrolller.com/r/art", "Art"]]])

    def test_scrolller_load_more_only_emits_new_collections(self):
        batches = self.pages(SCROLLLER, {
            "https://scrolller.com/search/collections/A%20%26%20B": """
                <a href="/r/first"><div class="x_name">First</div><div>100 Posts</div></a>
                <button onclick="const a=document.querySelector('a').cloneNode(true);a.href='/r/second';
                  a.firstChild.textContent='Second';this.replaceWith(a)">Load more</button>""",
        })
        self.assertEqual(len(batches), 2)
        self.check_links(batches, [("https://scrolller.com/r/first", "First"),
                                   ("https://scrolller.com/r/second", "Second")])

    def test_reddit_search_uses_persistent_chrome_session_and_canonical_post_links(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        with browser_context(root, headless=True) as context:
            context.add_cookies([dict(name="session_test", value="saved", domain=".reddit.com",
                                      path="/", secure=True, expires=time() + 3600)])
        first = "https://old.reddit.com/search/?q=%22A+%26+B%22&type=link&restrict_sr=0"
        second = first + "&after=t3_abc123"
        photo = """
            <div class="search-result-link">
              <a class="search-title" href="/r/photos/comments/abc123/title/?ref=search"> A &amp; <b>B</b> </a>
              <a class="search-link" href="https://i.redd.it/test.jpg">image</a>
            </div>"""
        documents = {
            first: f"""<div class="search-result-listing">
                <div class="search-result-link"><a class="search-title" href="/r/text">Self post</a></div>
                {photo}<span class="nextprev"><a href="{second}" rel="nofollow next">next</a></span></div>""",
            second: f"""<div class="search-result-listing">{photo}
                <div class="search-result-link">
                  <a class="search-title" href="/r/photos/comments/def456/other/">Other</a>
                  <a class="search-link" href="https://example.org/album">album</a>
                </div><span class="nextprev"><a href="{first}" rel="nofollow prev">prev</a></span></div>""",
        }
        requests = []

        def serve(route):
            requests.append((route.request.url, route.request.all_headers()["cookie"]))
            route.fulfill(content_type="text/html", body=documents[route.request.url])

        def prepare_search(page, settings):
            prepare_page(page, settings)
            page.route("**/*", serve)

        with (patch("imagegopher.worker.browser.prepare_page", side_effect=prepare_search),
              patch("imagegopher.worker.emit") as emit):
            search_forums(root, {REDDIT: dict(self.settings, quote_queries=True)}, "A & B")
        self.assertEqual(requests, [(first, "session_test=saved"), (second, "session_test=saved")])
        batches = [event.args[1] for event in emit.call_args_list if event.args[0] == "forums"]
        self.assertEqual([len(batch) for batch in batches], [1, 1])
        self.check_links(batches, [("https://www.reddit.com/r/photos/comments/abc123/title/", "A & B"),
                                   ("https://www.reddit.com/r/photos/comments/def456/other/", "Other")])

    def test_reddit_empty_search_uses_unquoted_query(self):
        batches = self.pages(REDDIT, {
            "https://old.reddit.com/search/?q=A+%26+B&type=link&restrict_sr=0":
                '<div class="search-result-listing"><p class="info">No results</p></div>',
        })
        self.assertEqual(batches, [[]])

    def test_reddit_login_waits_for_return_to_search(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        context = self.enterContext(browser_context(root, headless=True))
        page = context.pages[0]
        events = []

        def serve(route):
            if route.request.url.endswith("signed-in"):
                route.fulfill(content_type="text/html", body='<div class="search-result-listing"></div>')
            else:
                route.fulfill(content_type="text/html", body="""
                    <script>history.replaceState(null, '', '/login/?reason=lor2')</script>
                    <h1>Sign in</h1>""")

        def emit(*event):
            events.append(event)
            if event[0] == "reddit_login":
                self.assertEqual(page.locator("h1").inner_text(), "Sign in")
                page.evaluate("setTimeout(() => location.href = '/search/?q=signed-in', 50)")

        page.route("**/*", serve)
        with patch("imagegopher.backend.browser.minimize_window") as minimize:
            batches = list(PROVIDERS[REDDIT].forum_pages(page, "flowers", self.settings, emit))
            minimize.assert_called_once_with(context, page)
        self.assertEqual(batches, [[]])
        self.assertEqual(events[0][0], "reddit_login")
        self.assertGreater(events[0][1], 0)
        self.assertEqual(events[1:], [("verified",)])
