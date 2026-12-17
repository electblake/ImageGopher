"""Bing Images search results."""
import json
from urllib.parse import parse_qs, urljoin, urlsplit

from ..backend.browser import navigate, request_bytes
from .base import SearchProvider


def bing_results(page, url, seen, timeout):
    while True:
        navigate(page, url)
        # Only .isv tiles are search results. Nested grids promote related queries.
        grid = page.locator(".dgControl").first
        grid.wait_for(state="attached")
        next_url = grid.get_attribute("data-nexturl")
        tiles = grid.locator(".iuscp.isv > .imgpt > a.iusc[m]").evaluate_all(
            "links => links.map(link => [link.getAttribute('m'), link.href])")
        for record, href in tiles:
            image = json.loads(record)
            original = image["murl"]
            if original in seen or not original.startswith(("https://", "http://")):
                continue
            # Bing stores the original dimensions in the detail link.
            params = parse_qs(urlsplit(href).query)
            metadata = (original, image["purl"], image["t"],
                        int(params["expw"][0]), int(params["exph"][0]))
            yield metadata, request_bytes(page, image["turl"], timeout)
        if not next_url:
            return
        url = urljoin(page.url, next_url)


class Bing(SearchProvider):
    source_referer = True
    open = staticmethod(bing_results)
