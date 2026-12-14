import json
import re
from urllib.parse import urlsplit

from ..backend.browser import Provider, preview_bytes, scripts, tiles


GRID = "[data-docid][data-lpage]:visible"


def needs_verification(page):
    location = urlsplit(page.url)
    if location.path.startswith("/sorry/") or location.hostname == "consent.google.com":
        return True
    prompt = page.locator(
        '#captcha-form:visible, #recaptcha:visible, iframe[src*="recaptcha/api2/anchor"]:visible, '
        'form[action*="consent.google"]:visible, form[action*="consent/save"]:visible'
    )
    grid = page.locator(GRID).first
    grid.or_(prompt).first.wait_for(state="visible")
    return not grid.is_visible()


def google_results(page):
    items = page.locator(GRID)
    pattern = r'"([\w-]+)",\["https?[^"]+",\d+,\d+\],(\["https?[^"]+",\d+,\d+\])'
    # The initial grid is embedded in scripts. Scrolling delivers more records via /search.
    batches = []
    decoder = json.JSONDecoder()

    def capture(response):
        if urlsplit(response.url).path == "/search" and response.request.resource_type in ("xhr", "fetch"):
            batches.append(response)

    page.on("response", capture)
    items.first.wait_for(state="visible")
    # Verification can navigate to a new document whose grid precedes its metadata scripts.
    page.wait_for_load_state("load")
    originals = dict(re.findall(pattern, scripts(page)))
    for tile in tiles(page, items):
        while batches:
            # Each appended tile's metadata is a JSON array encoded as a string.
            body = batches.pop(0).text()
            for match in re.finditer(r'"\[0,\\"[\w-]+\\",\[\\"https?://', body):
                record, _ = decoder.raw_decode(body, match.start())
                originals.update(re.findall(pattern, record))
        key = tile.get_attribute("data-docid")
        url, height, width = json.loads(originals[key])
        img = tile.locator("img").first
        thumbnail = preview_bytes(img)
        source = tile.get_attribute("data-lpage")
        yield (url, source, img.get_attribute("alt"), width, height), thumbnail


class Google(Provider):
    visible = True

    def open(self, page, url, seen, timeout):
        page.goto(url, wait_until="domcontentloaded")
        return google_results(page)
