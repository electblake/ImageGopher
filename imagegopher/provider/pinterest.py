"""Pinterest board search."""
from urllib.parse import urlencode

from ..backend.browser import Provider
from . import PINTEREST, SITES, format_query


BOARDS = '[data-test-id="board-card"] > a[href]'


def scroll_feed(page, cards, extract):
    # Pinterest recycles cards above the viewport. Snapshot each screen before scrolling.
    cards.first.wait_for(state="attached")
    seen = set()
    while True:
        batch = []
        for key, value in cards.evaluate_all(extract):
            if key not in seen:
                seen.add(key)
                batch.append((key, value))
        if batch:
            yield batch
        top = page.evaluate("() => { const top = scrollY; scrollBy(0, innerHeight * 0.9); return top; }")
        page.wait_for_timeout(1200)
        if page.evaluate("""top => scrollY === top &&
                scrollY + innerHeight >= document.documentElement.scrollHeight - 1""", top):
            return


class Pinterest(Provider):
    supports_forums = True
    supports_links = True
    supports_search = False

    def forum_pages(self, page, query, settings, emit):
        params = urlencode(dict(q=format_query(query, settings), rs="content_type_filter", filter_location=1))
        page.goto(SITES[PINTEREST] + "search/boards/?" + params, wait_until="domcontentloaded")
        yield from scroll_feed(page, page.locator(BOARDS), """cards => cards.map(a =>
            [a.origin + a.pathname, a.querySelector('h2').textContent.trim()])""")
