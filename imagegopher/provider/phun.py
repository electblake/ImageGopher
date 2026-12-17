"""Phun's XenForo thread search."""
from ..backend.browser import check_challenge, navigate, wait_for_host
from . import PHUN, SITES, format_query
from .base import ForumProvider


class Phun(ForumProvider):
    def forum_pages(self, page, query, settings, emit):
        navigate(page, SITES[PHUN])
        form = page.locator('form.xenForm[action$="search/search"]')
        form.locator('[name="keywords"]').fill(format_query(query, settings))
        form.locator('[name="title_only"]').check()
        wait_for_host(page, page.url)
        form.locator('input[type="submit"]').click()
        check_challenge(page)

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
            navigate(page, url)
