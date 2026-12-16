import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from imagegopher.backend.browser import browser_context
from imagegopher.provider import BAIDU, STARTPAGE, SITES, target
from imagegopher.provider.registry import PROVIDERS


class ImageEngineTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.context = self.enterContext(browser_context(root, headless=True))
        self.page = self.context.pages[0]
        self.page.set_default_timeout(5000)

    def check_results(self, provider, quoted):
        site = urlsplit(SITES[provider]).hostname
        _, term = target(provider, "A & B", {site: {"quote_queries": quoted}})
        seen = set()
        rows = []
        adapter = PROVIDERS[provider]
        with patch(f"{adapter.__module__}.request_bytes",
                   side_effect=lambda page, url, timeout: url) as preview:
            for metadata, thumbnail in adapter.open(self.page, term, seen, 5000):
                seen.add(metadata[0])
                rows.append((metadata, thumbnail))
        self.assertEqual(preview.call_count, 2)
        self.assertEqual(rows, [
            ((f"https://cdn.example/{n}.jpg", "https://example.org/", f"图 {n}", 1200, 800),
             SITES[provider] + f"thumb/{n}") for n in (1, 2)])

    def test_baidu_scroll_and_quoted_query(self):
        def batch(numbers, more):
            return dict(data=dict(hasMore=more, images=[
                dict(objurl=f"https://cdn.example/{n}.jpg", fromUrl="https://example.org/",
                     titleShow=f"图 {n}", width=1200, height=800, thumburl=SITES[BAIDU] + f"thumb/{n}")
                for n in numbers]))

        def render(route):
            if urlsplit(route.request.url).path == "/search/acjson":
                route.fulfill(json=batch([1, 2], 0))
            else:
                route.fulfill(content_type="text/html", body=f"""
                    <script id="image-search-data" type="application/json">{json.dumps(batch([1], 1))}</script>
                    <body style="height:3000px" onscroll="fetch('/search/acjson')"></body>""")

        self.context.route(SITES[BAIDU] + "**", render)
        self.check_results(BAIDU, True)
        self.assertEqual(parse_qs(urlsplit(self.page.url).query)["word"], ['"A & B"'])

    def test_startpage_form_and_next(self):
        self.startpage_search([], [])

    def test_startpage_rate_limit_on_next(self):
        self.startpage_search([("/last", 302)], [5000, 5000, 5000, 17_000])

    def test_startpage_repeated_429(self):
        with patch("imagegopher.provider.startpage.time", return_value=0):
            self.startpage_search([("/", 429), ("/sp/search", 429), ("/first", 429)],
                                  [60_000, 5000, 90_000, 5000, 5000, 25_000])

    def startpage_search(self, blocks, blocked_waits):
        submissions = []
        expected_searches = 1 + sum(path != "/" for path, _ in blocks)
        blocked = "https://cdn.startpage.com/sp/cdn/error-pages/blocked-rate-limit.html"
        self.context.route(blocked, lambda route: route.fulfill(
            content_type="text/html", body="Too many requests. Wait a minute and try your search again."))

        def render(route):
            path = urlsplit(route.request.url).path
            if path == "/sp/search":
                submissions.append(parse_qs(route.request.post_data))
            if blocks and path == blocks[0][0]:
                _, status = blocks.pop(0)
                if status == 302:
                    route.fulfill(status=status, headers={"Location": blocked, "Retry-After": "17"})
                else:
                    headers = {"/": {}, "/sp/search": {"Retry-After": "90"},
                               "/first": {"Retry-After": "Thu, 01 Jan 1970 00:00:25 GMT"}}[path]
                    route.fulfill(status=status, headers=headers, body="Too many requests")
                return
            if path == "/":
                body = '<form method="post" action="/sp/search"><input id="q" name="query"></form>'
            elif path == "/sp/search":
                body = '<form action="/first"><button data-testid="Images">Images</button></form>'
            else:
                images = [dict(rawImageUrl=f"https://cdn.example/{n}.jpg", altClickUrl="https://example.org/",
                               title=f"图 {n}", width="1200", height="800", thumbnailUrl=f"/thumb/{n}")
                          for n in ([1] if path == "/first" else [1, 2])]
                groups = [dict(display_type="aylf-bing-images", results=[{}]),
                          dict(display_type="images-bing", results=images)]
                state = dict(render=dict(presenter=dict(regions=dict(mainline=groups))))
                body = f'<script type="text/plain">React.createElement(UIStartpage.AppSerpImages, {json.dumps(state)})</script>'
                if path == "/first":
                    body += '<form action="/last"><button data-testid="pagination-button">Next</button></form>'
            route.fulfill(content_type="text/html", body=body)

        self.context.route(SITES[STARTPAGE] + "**", render)
        with patch.object(self.page, "wait_for_timeout") as wait:
            self.check_results(STARTPAGE, False)
        waits = [call.args[0] for call in wait.call_args_list]
        self.assertEqual(waits, blocked_waits + [5000] * 3)
        self.assertEqual(submissions, [{"query": ["A & B"]}] * expected_searches)
