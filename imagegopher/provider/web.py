from ..backend.browser import Provider, preview_bytes, tiles


class WebPage(Provider):
    selector = "img:visible"
    metadata = """img => [img.currentSrc, location.href, img.alt,
                           img.naturalWidth, img.naturalHeight,
                           img.closest('a[href]') !== null]"""

    def results(self, page, seen):
        items = page.locator(self.selector)
        items.first.wait_for(state="visible")
        for image in tiles(page, items):
            preview = preview_bytes(image)
            yield image.evaluate(self.metadata), preview
