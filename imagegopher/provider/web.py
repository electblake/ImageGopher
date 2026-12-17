from ..backend.browser import load_page, preview_bytes, tiles
from .base import SearchProvider


class WebPage(SearchProvider):
    selector = "img:visible"
    metadata = """img => [img.currentSrc, location.href, img.alt,
                           img.naturalWidth, img.naturalHeight,
                           img.closest('a[href]') !== null]"""

    def open(self, page, url, seen, timeout):
        load_page(page, url)
        return self.results(page, seen)

    def results(self, page, seen):
        items = page.locator(self.selector)
        items.first.wait_for(state="visible")
        for image in tiles(page, items):
            preview = preview_bytes(image)
            yield image.evaluate(self.metadata), preview
