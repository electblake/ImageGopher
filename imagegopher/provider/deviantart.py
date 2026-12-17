from ..backend.browser import request_bytes
from ..backend.gallery_dl import Message, search_extractor
from .base import SearchProvider


class DeviantArt(SearchProvider):
    uses_browser_search = False
    supports_links = True
    source_referer = True

    def open(self, page, url, seen, timeout):
        for kind, media, item in search_extractor(url, timeout):
            if kind != Message.Url or media in seen or "content" not in item:
                continue
            content = item["content"]
            if media == content["src"]:
                preview = min(item["thumbs"], key=lambda thumb: abs(thumb["width"] - 320))
                metadata = (media, item["url"], item["title"], content["width"], content["height"])
                yield metadata, request_bytes(page, preview["src"], timeout)
