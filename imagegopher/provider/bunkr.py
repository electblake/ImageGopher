from urllib.parse import urlencode

from ..backend.browser import navigate
from . import format_query
from .base import ForumProvider


class Bunkr(ForumProvider):
    supports_links = True
    visible = True

    def forum_pages(self, page, query, settings, emit):
        # Bunkr hosts its public album index on a separate domain.
        url = "https://balbums.st/?" + urlencode({"search": format_query(query, settings)})
        while True:
            navigate(page, url)
            page.locator("#searchInput").wait_for(state="attached")
            albums = page.locator('a[href*="/a/"]:has(h3)')
            yield albums.evaluate_all("links => links.map(a => [a.href, a.querySelector('h3').textContent.trim()])")
            following = page.locator('a[href*="page="]').filter(has_text="Next")
            if not following.count():
                return
            url = following.first.evaluate("a => a.href")
            page.wait_for_timeout(settings["index_interval"])
