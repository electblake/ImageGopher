import json
from urllib.parse import urljoin

from ..backend.browser import Provider, request_bytes


def yandex_results(page, url, seen, timeout):
    while True:
        page.goto(url, wait_until="domcontentloaded")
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


class Yandex(Provider):
    visible = True
    source_referer = True
    open = staticmethod(yandex_results)
