"""Search vBulletin forums and discover links in thread posts."""
import re
from urllib.parse import parse_qs, urlsplit

from ..backend import browser
from . import format_query
from .base import ForumProvider


class VBulletin(ForumProvider):
    supports_links = True
    thread = re.compile(r"(/threads/\d+(?:-[^/]*)?)(?:/page\d+)?/?")

    def __init__(self, site, *, visible):
        self.visible = visible
        self.origin = site.rstrip("/")
        host = urlsplit(site).hostname
        self.hosts = {host, host.removeprefix("www.")}

    def scan_target(self, url):
        parts = urlsplit(url)
        if parts.hostname not in self.hosts or "p" in parse_qs(parts.query):
            return None
        match = self.thread.fullmatch(parts.path)
        if match:
            return self.origin + match[1]

    def pages(self, page, thread, log, interval):
        url = thread
        visited = set()
        while url not in visited:
            visited.add(url)
            log(f"Opening {url}")
            response = browser.navigate(page, url)
            log(f"HTTP {response.status} - {page.title()} - {response.url.split('?')[0]}")
            if "retry-after" in response.headers:
                log(f"Retry-After: {response.headers['retry-after']}")
            posts = page.locator('[id^="post_message_"] .postcontent')
            posts.first.wait_for(state="attached")
            yield url, browser.anchor_links(posts.locator("a[href]"))
            if interval:
                page.wait_for_timeout(interval)
            following = page.locator('.pagination a[rel="next"]')
            if not following.count():
                return
            # Use the browser session, without copying session IDs from the pager.
            url = self.origin + following.first.evaluate("link => link.pathname")

    def forum_pages(self, page, query, settings, emit):
        browser.navigate(page, self.origin + "/search.php")
        form = page.locator("#searchform")
        for box in form.locator('input[name="type[]"]').all():
            box.uncheck()
        form.get_by_label("Posts", exact=True).check()
        form.locator("#keyword").fill(format_query(query, settings))
        form.locator('select[name="titleonly"]').select_option(label="Search Titles Only")
        if self.visible and form.locator(".g-recaptcha").count():
            # Let the user verify and submit in Chrome. Only the human step has no deadline.
            challenge = form.locator(".g-recaptcha")
            challenge.wait_for(state="visible")
            challenge.evaluate("widget => widget.scrollIntoView({block: 'center'})")
            emit("forum_verification", browser.browser_pid(page))
            page.wait_for_url(re.compile(r"[?&](?:do=process|searchid=\d+)"), wait_until="commit", timeout=0)
            browser.minimize_window(page.context, page)
            emit("forum_submitted")
        else:
            browser.wait_for_host(page, self.origin)
            form.locator('[name="dosearch"]').first.click()
            browser.check_challenge(page)
        page.wait_for_url(re.compile(r"[?&]searchid=\d+"), wait_until="domcontentloaded")

        while True:
            titles = page.locator('.searchtitle a[id^="thread_title_"]')
            yield titles.evaluate_all("links => links.map(a => [a.origin + a.pathname, a.textContent.trim()])")
            following = page.locator('.pagination a[rel="next"][href*="searchid="]')
            if not following.count():
                return
            browser.wait_for_host(page, self.origin)
            following.first.click()
            page.wait_for_load_state("domcontentloaded")
            browser.check_challenge(page)
