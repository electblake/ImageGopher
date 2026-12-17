from urllib.parse import quote

from ..backend.browser import navigate
from . import LISTAL, SITES, format_query
from .base import ForumProvider


class Listal(ForumProvider):
    visible = True
    supports_links = True

    def forum_pages(self, page, query, settings, emit):
        term = quote(format_query(query, settings), safe="")
        url = SITES[LISTAL] + "search/person/" + term
        while True:
            navigate(page, url)
            page.locator(".sortfilterbox").first.wait_for(state="attached")
            names = page.locator('div:has(> b > a):has([data-area="person"]) > b > a')
            yield names.evaluate_all("links => links.map(a => [a.href + '/pictures', a.textContent.trim()])")
            following = page.locator('a[href*="/search/"]').filter(has_text="Next »")
            if not following.count():
                return
            url = following.first.evaluate("a => a.href")
            page.wait_for_timeout(settings["index_interval"])
