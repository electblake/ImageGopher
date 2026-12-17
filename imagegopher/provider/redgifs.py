from itertools import count

from ..backend.browser import request_bytes
from ..backend.gallery_dl import Message, search_extractor
from . import REDGIFS, SITES, format_query
from .base import SearchProvider, ForumProvider


class RedGIFs(SearchProvider, ForumProvider):
    uses_browser_search = False
    supports_links = True
    source_referer = True

    def open(self, page, url, seen, timeout):
        for kind, media, clip in search_extractor(url, timeout):
            if kind == Message.Url and media not in seen:
                source = SITES[REDGIFS] + "watch/" + clip["id"]
                metadata = (media, source, clip["description"], clip["width"], clip["height"])
                yield metadata, request_bytes(page, clip["urls"]["thumbnail"], timeout)

    def forum_pages(self, page, query, settings, emit):
        term = format_query(query, settings)
        api = search_extractor(SITES[REDGIFS] + "browse", settings["timeout"]).api
        for number in count(1):
            data = api._call("/v2/niches", {"query": term, "page": number, "count": 30})
            yield [(SITES[REDGIFS] + "niches/" + niche["id"], niche["name"]) for niche in data["niches"]]
            if number >= data["pages"]:
                return
            page.wait_for_timeout(settings["index_interval"])
