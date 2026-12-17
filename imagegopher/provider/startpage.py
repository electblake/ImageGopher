"""Startpage Images searches through the site's session-bound forms."""
import json
from urllib.parse import urljoin, urlsplit

from . import SITES, STARTPAGE
from ..backend.browser import check_challenge, request_bytes, retry_after_seconds, wait_for_host
from .base import SearchProvider

PAGE_INTERVAL_MS = 5_000
BLOCK_PAGE_SECONDS = 60


def cooldown_seconds(response):
    if response.status != 429 and urlsplit(response.url).path != "/sp/cdn/error-pages/blocked-rate-limit.html":
        return None
    # Retry-After can be on the redirect to the CDN or the block page itself.
    while True:
        retry = response.headers.get("retry-after")
        if retry is not None:
            return retry_after_seconds(retry)
        previous = response.request.redirected_from
        if previous is None:
            return BLOCK_PAGE_SECONDS
        response = previous.response()


def navigate(page, action):
    page.wait_for_timeout(PAGE_INTERVAL_MS)
    wait_for_host(page, page.url)
    with page.expect_navigation(wait_until="domcontentloaded") as navigation:
        action()
    return navigation.value


class Startpage(SearchProvider):
    visible = True
    source_referer = True

    def open(self, page, query, seen, timeout):
        # Re-enter through the search form after a block. The CDN URL has no
        # search parameters and seen retains results from earlier pages.
        while (delay := (yield from self.search(page, query, seen, timeout))) is not None:
            page.wait_for_timeout(delay * 1000)

    def search(self, page, query, seen, timeout):
        wait_for_host(page, SITES[STARTPAGE])
        delay = cooldown_seconds(page.goto(SITES[STARTPAGE], wait_until="domcontentloaded"))
        if delay is not None:
            return delay
        check_challenge(page)
        field = page.locator("#q")
        field.fill(query)
        delay = cooldown_seconds(navigate(page, lambda: field.press("Enter")))
        if delay is not None:
            return delay
        check_challenge(page)
        response = navigate(page, page.get_by_test_id("Images").click)

        marker = "React.createElement(UIStartpage.AppSerpImages, "
        while True:
            if (delay := cooldown_seconds(response)) is not None:
                return delay
            check_challenge(page)
            script = page.locator(f'xpath=//script[contains(., "{marker}")]')
            script.wait_for(state="attached")
            state, _ = json.JSONDecoder().raw_decode(script.text_content().split(marker, 1)[1])
            for group in state["render"]["presenter"]["regions"]["mainline"]:
                # Related searches also have thumbnails but no original images.
                if not group["display_type"].startswith("images-"):
                    continue
                for image in group["results"]:
                    original = image["rawImageUrl"]
                    if original in seen or not original.startswith(("https://", "http://")):
                        continue
                    metadata = (original, image["altClickUrl"], image["title"],
                                int(image["width"]), int(image["height"]))
                    yield metadata, request_bytes(page, urljoin(page.url, image["thumbnailUrl"]), timeout)
            following = page.get_by_test_id("pagination-button").filter(has_text="Next")
            if not following.count():
                return
            response = navigate(page, following.click)
