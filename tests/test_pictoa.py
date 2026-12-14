import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs

from gallery_dl import extractor

from imagegopher.backend.browser import browser_context
from imagegopher.provider import PICTOA, SITES
from imagegopher.provider.registry import PROVIDERS


class PictoaTests(unittest.TestCase):
    def test_age_disclaimer_clicked_before_search(self):
        root = SITES[PICTOA]
        events = []

        def render(route):
            if route.request.url == root:
                body = """
                    <form action="/search-by-form" method="post">
                      <input name="q"><input type="submit">
                    </form>
                    <div class="overlay" style="position:fixed; inset:0">
                      <div class="disclaimer-box">
                        <button class="disclaimer" onclick="recordEntry(); this.closest('.overlay').remove()">
                          I am 18 years or older - Enter
                        </button>
                      </div>
                    </div>"""
            elif route.request.url == root + "search-by-form":
                events.append(parse_qs(route.request.post_data))
                body = '<script>location.replace("/s/beach/")</script>'
            else:
                body = "<main></main>"
            route.fulfill(content_type="text/html", body=body)

        with TemporaryDirectory() as profile, browser_context(Path(profile), headless=True) as context:
            context.route(root + "**", render)
            page = context.pages[0]
            page.expose_function("recordEntry", lambda: events.append("entered"))
            page.set_default_timeout(3000)
            settings = dict(quote_queries=False, index_interval=0)
            list(PROVIDERS[PICTOA].forum_pages(page, "beach", settings, None))
            self.assertEqual(events, ["entered", {"q": ["beach"]}])

    def test_form_submission_and_full_album_pagination(self):
        root = SITES[PICTOA]
        submissions = []
        first = root + "s/a-b/"
        last = first + "page2.html"

        def render(route):
            request = route.request
            if request.url == root:
                body = """
                    <form action="/search-by-form" method="post">
                      <input name="q"><input type="submit">
                    </form>"""
            elif request.url == root + "search-by-form":
                submissions.append(parse_qs(request.post_data))
                body = f'<script>location.replace("{first}")</script>'
            else:
                number = {first: 1, last: 2}[request.url]
                body = f"""
                    <main>
                      <a class="gallery-link" href="/albums/a-b-{number}/123.html">Cover</a>
                      <a class="gallery-title" href="/albums/a-b-{number}.html"> A &amp; B {number} </a>
                    </main>"""
                if number == 1:
                    body += '<ul class="pagination"><li><a href="page2.html">Next »</a></li></ul>'
            route.fulfill(content_type="text/html", body=body)

        with TemporaryDirectory() as profile, browser_context(Path(profile), headless=True) as context:
            context.route(root + "**", render)
            settings = dict(quote_queries=False, index_interval=0)
            pages = list(PROVIDERS[PICTOA].forum_pages(context.pages[0], '"A & B"', settings, None))
            self.assertEqual(submissions, [{"q": ["A & B"]}])
            self.assertEqual(pages, [
                [[root + "albums/a-b-1.html", "A & B 1"]],
                [[root + "albums/a-b-2.html", "A & B 2"]],
            ])
            for batch in pages:
                for url, title in batch:
                    self.assertEqual(extractor.find(url).subcategory, "album")
