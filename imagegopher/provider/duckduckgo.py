from urllib.parse import urlsplit

from ..backend.browser import navigate, request_bytes, wait_for_host
from .base import SearchProvider


def duck_image_batch(response):
    parsed = urlsplit(response.url)
    return (parsed.hostname == "duckduckgo.com" and parsed.path == "/i.js"
            and response.status == 200)


def duck_results(page, seen, timeout, batch):
    while True:
        for result in batch["results"]:
            url = result["image"]
            if url in seen or not url.startswith(("https://", "http://")):
                continue
            metadata = (url, result["url"], result["title"], result["width"], result["height"])
            yield metadata, request_bytes(page, result["thumbnail"], timeout)
        if "next" not in batch:
            return
        # The next link alone lacks the parameters added by the live results page.
        wait_for_host(page, page.url)
        with page.expect_response(duck_image_batch, timeout=timeout) as following:
            page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        batch = following.value.json()


class DuckDuckGo(SearchProvider):
    visible = True
    source_referer = True

    def open(self, page, url, seen, timeout):
        # The first batch can arrive before DOMContentLoaded or after verification.
        batches = []

        def capture(response):
            if duck_image_batch(response):
                batches.append(response)

        page.on("response", capture)
        navigate(page, url)
        page.remove_listener("response", capture)
        first = batches[0] if batches else page.wait_for_event("response", predicate=duck_image_batch, timeout=timeout)
        return duck_results(page, seen, timeout, first.json())
