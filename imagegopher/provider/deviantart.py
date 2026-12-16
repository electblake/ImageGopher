from ..backend.browser import Provider, request_bytes
from ..backend.gallery_dl import Message, search_extractor


class DeviantArt(Provider):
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
