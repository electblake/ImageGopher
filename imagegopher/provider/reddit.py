from urllib.parse import urlencode, urljoin, urlsplit

from ..backend import browser
from . import REDDIT, SITES, format_query
from .base import ForumProvider


class Reddit(ForumProvider):
    supports_links = True
    visible = True

    def forum_pages(self, page, query, settings, emit):
        params = dict(q=format_query(query, settings), type="link", restrict_sr="0")
        url = "https://old.reddit.com/search/?" + urlencode(params)
        visited = set()
        while url not in visited:
            visited.add(url)
            browser.navigate(page, url)
            if urlsplit(page.url).path.rstrip("/") == "/login":
                emit("reddit_login", browser.browser_pid(page))
                page.wait_for_url("https://old.reddit.com/search/**", wait_until="domcontentloaded", timeout=0)
                browser.minimize_window(page.context, page)
                emit("verified")
            listings = page.locator(".search-result-listing")
            listings.first.wait_for(state="attached")
            # Only non-text posts have an outbound link in the result footer.
            titles = listings.locator(".search-result-link:has(a.search-link) a.search-title")
            entries = titles.evaluate_all("links => links.map(a => [a.pathname, a.textContent.trim()])")
            yield [(urljoin(SITES[REDDIT], path), title) for path, title in entries]
            following = listings.locator('.nextprev a[rel~="next"]')
            if not following.count():
                return
            url = following.first.evaluate("a => a.href")
            page.wait_for_timeout(settings["index_interval"])
