"""Pictoa album search for Forums."""
from ..backend.browser import check_challenge, navigate, wait_for_host
from . import PICTOA, SITES, format_query
from .base import ForumProvider


class Pictoa(ForumProvider):
    supports_links = True

    def forum_pages(self, page, query, settings, emit):
        navigate(page, SITES[PICTOA])
        enter = page.locator(".overlay .disclaimer-box button.disclaimer")
        if enter.is_visible():
            enter.click()

        form = page.locator('form[action$="/search-by-form"]')
        form.locator('input[name="q"]').fill(format_query(query, settings))
        wait_for_host(page, page.url)
        form.locator('input[type="submit"]').click()
        check_challenge(page)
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
            navigate(page, url)
