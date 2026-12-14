"""Startpage Images searches through the site's session-bound forms."""
import json
from urllib.parse import urljoin

from . import SITES, STARTPAGE
from ..backend.browser import Provider, request_bytes


class Startpage(Provider):
    visible = True
    source_referer = True

    def open(self, page, query, seen, timeout):
        page.goto(SITES[STARTPAGE], wait_until="domcontentloaded")
        field = page.locator("#q")
        field.fill(query)
        field.press("Enter")
        page.get_by_test_id("Images").click()

        marker = "React.createElement(UIStartpage.AppSerpImages, "
        while True:
            script = page.locator(f'xpath=//script[contains(., "{marker}")]')
            script.wait_for(state="attached")
            page.wait_for_load_state("domcontentloaded")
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
            following.click()
