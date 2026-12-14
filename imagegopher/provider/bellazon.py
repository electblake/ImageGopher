from urllib.parse import urlencode

from . import BELLAZON, SITES, format_query


class Bellazon:
    supports_search = False
    supports_forums = True
    supports_links = True
    visible = True

    def forum_pages(self, page, query, settings, emit):
        params = dict(q=format_query(query, settings), type="forums_topic", search_in="titles")
        url = SITES[BELLAZON] + "search/?" + urlencode(params)
        while True:
            page.goto(url, wait_until="domcontentloaded")
            page.locator("#ipsLayout__main").wait_for(state="attached")
            topics = page.locator('.ipsStreamItem a.ipsLinkPanel[href*="/main/topic/"]')
            yield topics.evaluate_all("links => links.map(a => [a.origin + a.pathname, a.textContent.trim()])")
            following = page.locator('[rel="next"][href]')
            if not following.count():
                return
            url = following.first.evaluate("a => a.href")
            page.wait_for_timeout(settings["index_interval"])
