from urllib.parse import quote

from ..backend.browser import request_bytes
from ..backend.gallery_dl import search_extractor
from . import SITES, TUMBLR, format_query
from .base import SearchProvider, ForumProvider


def photo_pages(term, timeout):
    url = SITES[TUMBLR] + "search/" + quote(term, safe="")
    api = search_extractor(url, timeout).api
    params = dict(query=term, mode="top", post_type_filter="photo", npf="true", limit=20)
    while True:
        # Tumblr's next-page parameters omit authentication, including on page three and beyond.
        timeline = api._call("/v2/timeline/search", dict(params, api_key=api.api_key))["timeline"]
        batch = []
        for post in timeline["elements"]:
            photos = [block["media"] for block in post["content"] if block["type"] == "image"]
            source = f"{SITES[TUMBLR]}{post['blog_name']}/{post['id']}"
            batch.append((source, post, photos))
        yield batch
        if "_links" not in timeline or "next" not in timeline["_links"]:
            return
        params = timeline["_links"]["next"]["query_params"]


class Tumblr(SearchProvider, ForumProvider):
    uses_browser_search = False
    supports_links = True
    source_referer = True

    def open(self, page, term, seen, timeout):
        for batch in photo_pages(term, timeout):
            for source, post, photos in batch:
                for sizes in photos:
                    original = max(sizes, key=lambda size: size["width"] * size["height"])
                    if original["url"] in seen:
                        continue
                    preview = min(sizes, key=lambda size: abs(max(size["width"], size["height"]) - 320))
                    metadata = (original["url"], source, post["summary"], original["width"], original["height"])
                    yield metadata, request_bytes(page, preview["url"], timeout)

    def forum_pages(self, page, query, settings, emit):
        term = format_query(query, settings)
        for batch in photo_pages(term, settings["timeout"]):
            entries = []
            for source, post, photos in batch:
                if len(photos) > 1:
                    tags = " ".join("#" + tag for tag in post["tags"])
                    entries.append((source, f"{post['blog_name']} · {len(photos)} photos · {post['summary']} {tags}"))
            yield entries
            page.wait_for_timeout(settings["index_interval"])
