from urllib.parse import quote

from ..backend import browser
from . import SCROLLLER, SITES, format_query
from .base import ForumProvider


class Scrolller(ForumProvider):
    visible = True
    supports_links = True

    def forum_pages(self, page, query, settings, emit):
        term = quote(format_query(query, settings), safe="")
        browser.wait_for_host(page, SITES[SCROLLLER])
        page.goto(SITES[SCROLLLER] + "search/collections/" + term, wait_until="domcontentloaded")
        cards = page.locator('a[href^="/r/"]')
        results = cards.or_(page.get_by_text("No results found.", exact=True)).first
        challenge = page.locator(
            browser.CHALLENGE + ', '
            ':text("Verifying you are human"), :text("Verify you are human")'
        ).filter(visible=True).first
        results.or_(challenge).first.wait_for(state="attached")
        if challenge.count() and not results.count():
            emit("scrolller_verification", browser.browser_pid(page))
            challenge.wait_for(state="hidden", timeout=0)
            browser.minimize_window(page.context, page)
            emit("scrolller_verified")
        results.wait_for(state="attached")
        offset = 0
        while True:
            entries = cards.evaluate_all("""links => links.map(a =>
                [a.href, a.querySelector('[class$="_name"]').textContent.trim()])""")
            yield entries[offset:]
            offset = len(entries)
            more = page.get_by_role("button", name="Load more", exact=True)
            if not more.count():
                return
            page.wait_for_timeout(settings["index_interval"])
            browser.wait_for_host(page, page.url)
            more.click()
            browser.check_challenge(page)
            cards.nth(offset).wait_for(state="attached")
