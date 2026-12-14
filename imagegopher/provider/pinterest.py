"""Pinterest's scrolling board and pin search feeds."""
from contextlib import ExitStack
from urllib.parse import urlencode, urlsplit

from ..backend.browser import Provider, request_bytes
from . import PINTEREST, SITES, format_query


BOARDS = '[data-test-id="board-card"] > a[href]'
PINS = '[data-test-id="search-feed"] [data-test-id="pin"] a[href^="/pin/"]:has(img[srcset])'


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
    source_referer = True

    def forum_pages(self, page, query, settings, emit):
        params = urlencode(dict(q=format_query(query, settings), rs="content_type_filter", filter_location=1))
        page.goto(SITES[PINTEREST] + "search/boards/?" + params, wait_until="domcontentloaded")
        yield from scroll_feed(page, page.locator(BOARDS), """cards => cards.map(a =>
            [a.origin + a.pathname, a.querySelector('h2').textContent.trim()])""")

    def open(self, page, url, seen, timeout):
        responses = []

        def capture(response):
            if (urlsplit(response.url).path == "/resource/BaseSearchResource/get/"
                    and "application/json" in response.headers.get("content-type", "")):
                responses.append(response)

        with ExitStack() as stack:
            page.on("response", capture)
            stack.callback(page.remove_listener, "response", capture)
            page.goto(url, wait_until="domcontentloaded")
            page.locator(PINS).first.wait_for(state="attached")
            less_ai = page.get_by_role("button", name="Less AI", exact=True, pressed=False)
            if less_ai.is_visible():
                less_ai.click()
                page.get_by_role("button", name="Less AI", exact=True, pressed=True).wait_for()
            yield from self.pin_results(page, seen, timeout, responses)

    def pin_results(self, page, seen, timeout, responses):
        # Read the original dimensions from the same records that rendered the cards.
        pins = page.locator("#__PWS_INITIAL_PROPS__").evaluate(
            "node => JSON.parse(node.textContent).initialReduxState.pins")
        for batch in scroll_feed(page, page.locator(PINS), """cards => cards.map(a =>
                [a.closest('[data-test-id="pin"]').dataset.testPinId, a.origin + a.pathname])"""):
            for response in responses:
                records = response.json()["resource_response"]["data"]["results"]
                pins.update((pin["id"], pin) for pin in records if pin["type"] == "pin")
            responses.clear()
            for key, source in batch:
                pin = pins[key]
                original = pin["images"]["orig"]
                if original["url"] in seen:
                    continue
                metadata = (original["url"], source, pin["grid_title"], original["width"], original["height"])
                yield metadata, request_bytes(page, pin["images"]["236x"]["url"], timeout)
