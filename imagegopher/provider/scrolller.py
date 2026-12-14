from urllib.parse import quote

from . import SCROLLLER, SITES, format_query


class Scrolller:
    visible = True
    supports_search = False
    supports_forums = True
    supports_links = True

    def forum_pages(self, page, query, settings, emit):
        term = quote(format_query(query, settings), safe="")
        page.goto(SITES[SCROLLLER] + "search/collections/" + term, wait_until="domcontentloaded")
        cards = page.locator('a[href^="/r/"]')
        cards.or_(page.get_by_text("No results found.", exact=True)).first.wait_for(state="attached")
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
            more.click()
            cards.nth(offset).wait_for(state="attached")
