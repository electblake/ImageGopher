import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs

from imagegopher.backend.browser import browser_context
from imagegopher.provider import PHUN, SITES
from imagegopher.provider.registry import PROVIDERS


class PhunTests(unittest.TestCase):
    def test_search_form_and_session_pagination(self):
        search = SITES[PHUN]
        following = search + "918/?page=2&q=example"
        submissions = []

        def render(route):
            request = route.request
            if request.url == search:
                body = """
                    <form class="xenForm" method="post" action="/search/search">
                      <input name="keywords">
                      <input type="checkbox" name="title_only" value="1">
                      <input type="hidden" name="_xfToken" value="session">
                      <input type="submit">
                    </form>"""
            elif request.url == search + "search":
                submissions.append(parse_qs(request.post_data))
                body = ('<script>location.replace("/search/918/")</script>'
                        if len(submissions) == 1 else '<div>No results found.</div>')
            else:
                number = 2 if request.url == following else 1
                head = '<link rel="next" href="search/918/?page=2&amp;q=example">' if number == 1 else ""
                body = f"""
                    <base href="https://forum.phun.org/">{head}
                    <div class="searchResults">
                      <div class="searchResult thread">
                        <h3 class="title"><a href="threads/example.{number}/"><em>Example</em> {number}</a></h3>
                        <a href="threads/unrelated.9/">Snippet</a>
                      </div>
                    </div>"""
            route.fulfill(content_type="text/html", body=body)

        with TemporaryDirectory() as root, browser_context(Path(root), headless=True) as context:
            context.route("https://forum.phun.org/**", render)
            page = context.pages[0]
            settings = dict(index_interval=0, quote_queries=True)
            provider = PROVIDERS[PHUN]
            self.assertEqual(list(provider.forum_pages(page, "Example", settings, None)), [
                [["https://forum.phun.org/threads/example.1/", "Example 1"]],
                [["https://forum.phun.org/threads/example.2/", "Example 2"]],
            ])
            self.assertEqual(page.url, following)
            settings["quote_queries"] = False
            self.assertEqual(list(provider.forum_pages(page, "Missing", settings, None)), [[]])
            self.assertEqual(submissions, [
                {"keywords": ['"Example"'], "title_only": ["1"], "_xfToken": ["session"]},
                {"keywords": ["Missing"], "title_only": ["1"], "_xfToken": ["session"]},
            ])
