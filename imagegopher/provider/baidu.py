"""Baidu Images search results and scrolling batches."""
import json
from collections import deque
from contextlib import ExitStack
from urllib.parse import urlsplit

from ..backend.browser import navigate, request_bytes, wait_for_host
from .base import SearchProvider


class Baidu(SearchProvider):
    source_referer = True

    def open(self, page, url, seen, timeout):
        # Baidu can prefetch the next batch while previews are being indexed.
        batches = deque()

        def is_batch(response):
            return urlsplit(response.url).path == "/search/acjson"

        def capture(response):
            if is_batch(response):
                batches.append(response)

        with ExitStack() as stack:
            page.on("response", capture)
            stack.callback(page.remove_listener, "response", capture)
            navigate(page, url)
            data = json.loads(page.locator("#image-search-data").text_content())["data"]
            while True:
                for image in data["images"]:
                    original = image["objurl"]
                    if original in seen or not original.startswith(("https://", "http://")):
                        continue
                    metadata = (original, image["fromUrl"], image["titleShow"], image["width"], image["height"])
                    yield metadata, request_bytes(page, image["thumburl"], timeout)
                if not data["hasMore"]:
                    return
                wait_for_host(page, url)
                if not batches:
                    with page.expect_response(is_batch):
                        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
                data = batches.popleft().json()["data"]
