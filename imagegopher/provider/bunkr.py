from urllib.parse import urlencode

from . import format_query


class Bunkr:
    supports_search = False
    supports_forums = True
    supports_links = True
    visible = True

    def forum_pages(self, page, query, settings, emit):
        # Bunkr hosts its public album index on a separate domain.
        url = "https://balbums.st/?" + urlencode({"search": format_query(query, settings)})
        while True:
            page.goto(url, wait_until="domcontentloaded")
            page.locator("#searchInput").wait_for(state="attached")
            albums = page.locator('a[href*="/a/"]:has(h3)')
            yield albums.evaluate_all("links => links.map(a => [a.href, a.querySelector('h3').textContent.trim()])")
            following = page.locator('a[href*="page="]').filter(has_text="Next")
            if not following.count():
                return
            url = following.first.evaluate("a => a.href")
            page.wait_for_timeout(settings["index_interval"])
