import json
from urllib.parse import urljoin

from ..backend.browser import Provider, request_bytes, scripts


def flickr_results(page, url, seen, timeout):
    marker = '"main":{"search-photos-lite-models":'
    decoder = json.JSONDecoder()
    number = 1
    while True:
        address = url if number == 1 else f"{url}&page={number}"
        page.goto(address, wait_until="domcontentloaded")
        script = scripts(page)
        models, _ = decoder.raw_decode(script, script.index(marker) + len(marker))
        photos = models[0]["data"]["photos"]["data"]
        # Flickr pads earlier pages with nulls in the embedded collection.
        for entry in photos["_data"]:
            if entry is None:
                continue
            photo = entry["data"]
            sizes = [size["data"] for size in photo["sizes"]["data"].values()]
            largest = max(sizes, key=lambda size: size["width"] * size["height"])
            image = urljoin(page.url, largest["url"])
            if image in seen:
                continue
            source = f"https://www.flickr.com/photos/{photo['ownerNsid']}/{photo['id']}/"
            metadata = (image, source, photo["title"], largest["width"], largest["height"])
            preview = min(sizes, key=lambda size: abs(max(size["width"], size["height"]) - 320))
            yield metadata, request_bytes(page, urljoin(page.url, preview["url"]), timeout)
        if photos["fetchedEnd"] or len(photos["_data"]) >= photos["totalItems"]:
            return
        number += 1


class Flickr(Provider):
    supports_links = True
    supports_galleries = True

    source_referer = True
    open = staticmethod(flickr_results)
