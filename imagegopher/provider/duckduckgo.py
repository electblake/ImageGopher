from urllib.parse import urlsplit

from ..backend.browser import Provider, request_bytes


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
        with page.expect_response(duck_image_batch, timeout=timeout) as following:
            page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        batch = following.value.json()


class DuckDuckGo(Provider):
    visible = True
    source_referer = True

    def open(self, page, url, seen, timeout):
        # The first batch can arrive before DOMContentLoaded or after verification.
        with page.expect_response(duck_image_batch, timeout=timeout) as first:
            page.goto(url, wait_until="domcontentloaded")
        return duck_results(page, seen, timeout, first.value.json())
