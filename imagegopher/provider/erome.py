from urllib.parse import urlencode

from ..backend.browser import Provider, request_bytes
from . import EROME, SITES, format_query


def album_pages(page, url, interval):
    while True:
        page.goto(url, wait_until="domcontentloaded")
        albums = page.locator("a.album-title").evaluate_all(
            "links => links.map(a => [a.href, a.textContent.trim()])")
        following = page.locator('a[rel="next"]').evaluate_all("links => links.map(a => a.href)")
        yield albums
        if not following:
            return
        url, = following
        page.wait_for_timeout(interval)


class EroMe(Provider):
    supports_forums = True
    supports_links = True
    source_referer = True

    def forum_pages(self, page, query, settings, emit):
        url = SITES[EROME] + "search?" + urlencode({"q": format_query(query, settings)})
        yield from album_pages(page, url, settings["index_interval"])

    def open(self, page, url, seen, timeout):
        for albums in album_pages(page, url, 0):
            for source, title in albums:
                page.goto(source, wait_until="domcontentloaded")
                for group in page.locator(".media-group").all():
                    video = group.locator(".video-lg video")
                    if video.count():
                        media, preview = video.evaluate("""v => {
                            v.preload = 'metadata';
                            v.load();
                            return [v.querySelector('source').src, v.poster];
                        }""")
                        dimensions = page.wait_for_function(
                            "v => v.videoWidth && [v.videoWidth, v.videoHeight]", arg=video.element_handle())
                        width, height = dimensions.json_value()
                        dimensions.dispose()
                    else:
                        media, preview, width, height = group.locator(".img[data-src]").evaluate("""group => {
                            const img = group.querySelector('img.img-front');
                            return [group.dataset.src, img.src, +img.getAttribute('width'), +img.getAttribute('height')];
                        }""")
                    if media in seen:
                        continue
                    thumbnail = request_bytes(page, preview, timeout, headers={"Referer": source})
                    yield (media, source, title, width, height), thumbnail
