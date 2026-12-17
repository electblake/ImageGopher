from ..backend.browser import load_page, preview_bytes
from .base import SearchProvider


def kagi_results(page, seen):
    # Read the rendered results. Only previewing a new tile can advance the page.
    items = page.locator("._0_img-results .item[data-content_url]:not(.item_img_preview):visible")
    while True:
        batch = items.evaluate_all("""items => items.map(item => {
            const d = item.dataset;
            const url = new URL(d.content_url);
            url.hash = "";
            return [url.href, d.host_url, d.title, Number(d.width), Number(d.height)];
        })""")
        before = len(seen)
        for position, metadata in enumerate(batch):
            url = metadata[0]
            if url in seen or not url.startswith(("https://", "http://")):
                continue
            preview = items.nth(position).locator("img").first
            yield metadata, preview_bytes(preview)
        if len(seen) == before or items.count() == len(batch):
            return


class Kagi(SearchProvider):
    source_referer = True
    results = staticmethod(kagi_results)

    def open(self, page, url, seen, timeout):
        load_page(page, url)
        return self.results(page, seen)
