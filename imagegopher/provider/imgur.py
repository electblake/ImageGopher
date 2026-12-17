from itertools import batched
from urllib.parse import urlencode

from ..backend.browser import request_bytes
from ..backend.gallery_dl import Message, search_extractor
from . import IMGUR, SITES, format_query
from .base import SearchProvider, ForumProvider


class Imgur(SearchProvider, ForumProvider):
    uses_browser_search = False
    supports_links = True
    source_referer = True

    def forum_pages(self, page, query, settings, emit):
        url = SITES[IMGUR] + "search?" + urlencode({"q": format_query(query, settings)})
        posts = search_extractor(url, settings["timeout"])
        for batch in batched(posts, 60):
            yield [(link, post["title"]) for _, link, post in batch if post["is_album"]]
            page.wait_for_timeout(settings["index_interval"])

    def open(self, page, url, seen, timeout):
        # Imgur search embeds only the first three files of each album.
        for _, source, post in search_extractor(url, timeout):
            for kind, media, item in search_extractor(source, timeout):
                if kind == Message.Url and media not in seen:
                    metadata = (media, source, post["title"], item["width"], item["height"])
                    preview = f"https://i.imgur.com/{item['id']}m.jpg"
                    yield metadata, request_bytes(page, preview, timeout)
