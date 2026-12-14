"""Discover links in Viper thread posts, starting at the first page."""
import re
from urllib.parse import parse_qs, urlsplit

from ..backend import browser


class Viper:
    supports_search = False
    supports_links = True
    supports_galleries = True
    thread = re.compile(r"(/threads/\d+(?:-[^/]*)?)(?:/page\d+)?/?")

    def scan_target(self, url):
        parts = urlsplit(url)
        if parts.hostname != "viper.to" or "p" in parse_qs(parts.query):
            return None
        match = self.thread.fullmatch(parts.path)
        if match:
            return "https://viper.to" + match[1]

    def pages(self, page, thread):
        url = thread
        visited = set()
        while url not in visited:
            visited.add(url)
            page.goto(url, wait_until="domcontentloaded")
            posts = page.locator('[id^="post_message_"] .postcontent')
            posts.first.wait_for(state="attached")
            yield url, browser.anchor_links(posts.locator("a[href]"))
            following = page.locator('.pagination a[rel="next"]')
            if not following.count():
                return
            # Use the browser session, without copying session IDs from the pager.
            url = "https://viper.to" + following.first.evaluate("link => link.pathname")
