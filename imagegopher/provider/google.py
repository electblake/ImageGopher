import json
import re
from urllib.parse import urlsplit

from ..backend.browser import CHALLENGE, preview_bytes, scripts, tiles, wait_for_host
from .base import SearchProvider


GRID = "[data-docid][data-lpage]:visible"


def verification_url(url):
    location = urlsplit(url)
    return location.path.startswith("/sorry/") or location.hostname == "consent.google.com"


def verification_prompt(page):
    return page.locator(
        '#recaptcha:visible, iframe[src*="recaptcha/api2/anchor"]:visible, '
        'form[action*="consent.google"]:visible, form[action*="consent/save"]:visible'
    ).or_(page.locator(CHALLENGE).filter(visible=True)).first


def needs_verification(page):
    if verification_url(page.url):
        return True
    grid = page.locator(GRID).first
    grid.or_(verification_prompt(page)).first.wait_for(state="visible")
    return not grid.is_visible()


def wait_for_verification(page):
    if verification_url(page.url):
        page.wait_for_url(lambda url: not verification_url(url), wait_until="domcontentloaded", timeout=0)
    # A reCAPTCHA widget can remain mounted beside an already usable grid.
    grid = page.locator(GRID).first
    page.locator("body").filter(has=verification_prompt(page), has_not=grid).wait_for(state="hidden", timeout=0)
    grid.wait_for(state="visible")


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


class Google(SearchProvider):
    visible = True

    def open(self, page, url, seen, timeout):
        wait_for_host(page, url)
        page.goto(url, wait_until="domcontentloaded")
        return google_results(page)
