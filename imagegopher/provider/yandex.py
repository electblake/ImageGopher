import json
from urllib.parse import urljoin, urlsplit

from ..backend.browser import check_challenge, request_bytes, wait_for_host
from .base import SearchProvider


def yandex_results(page, url, seen, timeout):
    while True:
        wait_for_host(page, url)
        page.goto(url, wait_until="domcontentloaded")
        if "/showcaptcha" in urlsplit(page.url).path:
            page.wait_for_url(lambda url: "/showcaptcha" not in urlsplit(url).path,
                              wait_until="domcontentloaded", timeout=0)
        check_challenge(page)
        # The app root appears after any interactive verification has finished.
        state = page.locator('[id^="ImagesApp-"][data-state]').get_attribute("data-state")
        results = json.loads(state)["initialState"]["serpList"]
        items = results["items"]
        for key in items["keys"]:
            item = items["entities"][key]
            original = item["origUrl"].replace("&amp;", "&")
            if original in seen or not original.startswith(("https://", "http://")):
                continue
            metadata = (original, item["snippet"]["url"].replace("&amp;", "&"), item["alt"],
                        item["origWidth"], item["origHeight"])
            yield metadata, request_bytes(page, urljoin(page.url, item["image"]), timeout)
        if results["loadNextState"] == "finished":
            return
        url = urljoin(page.url, results["navi"]["next"])


class Yandex(SearchProvider):
    visible = True
    source_referer = True
    open = staticmethod(yandex_results)
