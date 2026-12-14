from urllib.parse import quote

from . import LISTAL, SITES, format_query


class Listal:
    visible = True
    supports_search = False
    supports_links = True
    supports_forums = True

    def forum_pages(self, page, query, settings, emit):
        term = quote(format_query(query, settings), safe="")
        url = SITES[LISTAL] + "search/person/" + term
        while True:
            page.goto(url, wait_until="domcontentloaded")
            page.locator(".sortfilterbox").first.wait_for(state="attached")
            names = page.locator('div:has(> b > a):has([data-area="person"]) > b > a')
            yield names.evaluate_all("links => links.map(a => [a.href + '/pictures', a.textContent.trim()])")
            following = page.locator('a[href*="/search/"]').filter(has_text="Next »")
            if not following.count():
                return
            url = following.first.evaluate("a => a.href")
            page.wait_for_timeout(settings["index_interval"])
