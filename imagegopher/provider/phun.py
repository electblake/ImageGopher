"""Phun's XenForo thread search."""
from . import PHUN, SITES, format_query


class Phun:
    supports_search = False
    supports_forums = True
    supports_links = False
    visible = False

    def forum_pages(self, page, query, settings, emit):
        page.goto(SITES[PHUN], wait_until="domcontentloaded")
        form = page.locator('form.xenForm[action$="search/search"]')
        form.locator('[name="keywords"]').fill(format_query(query, settings))
        form.locator('[name="title_only"]').check()
        form.locator('input[type="submit"]').click()

        # XenForo reports an empty search on the form without navigating.
        results = page.locator(".searchResults")
        results.or_(page.get_by_text("No results found.", exact=True)).first.wait_for(state="attached")
        while True:
            titles = results.locator('.searchResult.thread h3.title a[href*="threads/"]')
            yield titles.evaluate_all("links => links.map(a => [a.origin + a.pathname, a.textContent.trim()])")
            following = page.locator('link[rel="next"]')
            if not following.count():
                return
            url = following.evaluate("a => a.href")
            if settings["index_interval"]:
                page.wait_for_timeout(settings["index_interval"])
            page.goto(url, wait_until="domcontentloaded")
