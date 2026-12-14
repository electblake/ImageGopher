"""ImageFap gallery listings for the shared Forums search."""
from urllib.parse import quote, urlencode

from . import IMAGEFAP, SITES, format_query


class ImageFap:
    supports_search = False
    supports_forums = True
    supports_links = True
    visible = False
    page_sizes = (10, 25, 50, 100, 150)

    def forum_pages(self, page, query, settings, emit):
        params = dict(type=1, userid="", gen=0, search=format_query(query, settings), page=1,
                      perpage=settings["perpage"])
        url = SITES[IMAGEFAP] + "gallery.php?" + urlencode(params, quote_via=quote)
        term = query.casefold()
        visited = set()
        while url not in visited:
            visited.add(url)
            page.goto(url, wait_until="domcontentloaded")
            page.locator('select[name="perpage"]').wait_for(state="attached")
            # Uploader links also use gal_title. Only gallery IDs go to Links.
            titles = page.locator('.gallerylist a.gal_title[href*="gallery.php?gid="]')
            entries = titles.evaluate_all("links => links.map(a => [a.href, a.textContent.trim()])")
            yield entries
            # The site's Next link can lead into unrelated listings even for a quoted search.
            if not any(term in title.casefold() for _, title in entries):
                emit("log", "ImageFap search stopped at a page with no matching gallery titles.")
                return
            following = page.locator('a.link3[href*="perpage="]').filter(has_text=":: next ::")
            if not following.count():
                return
            url = following.first.evaluate("a => a.href")
            if settings["index_interval"]:
                page.wait_for_timeout(settings["index_interval"])
