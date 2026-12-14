"""Pictoa album search for Forums."""
from . import PICTOA, SITES, format_query


class Pictoa:
    supports_search = False
    supports_forums = True
    supports_links = True
    visible = False

    def forum_pages(self, page, query, settings, emit):
        page.goto(SITES[PICTOA], wait_until="domcontentloaded")
        enter = page.locator(".overlay .disclaimer-box button.disclaimer")
        if enter.is_visible():
            enter.click()

        form = page.locator('form[action$="/search-by-form"]')
        form.locator('input[name="q"]').fill(format_query(query, settings))
        form.locator('input[type="submit"]').click()
        page.wait_for_url("**/s/**", wait_until="domcontentloaded")

        while True:
            # The cover opens a single photo. Only the title links to the album.
            titles = page.locator('main a.gallery-title[href*="/albums/"]')
            yield titles.evaluate_all("links => links.map(a => [a.href, a.textContent.trim()])")
            following = page.locator(".pagination a").filter(has_text="Next")
            if not following.count():
                return
            url = following.evaluate("a => a.href")
            if settings["index_interval"]:
                page.wait_for_timeout(settings["index_interval"])
            page.goto(url, wait_until="domcontentloaded")
