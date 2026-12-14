from itertools import batched
from urllib.parse import urlencode, urljoin

from ..backend.gallery_dl import Message, search_extractor
from . import REDDIT, SITES, format_query


class Reddit:
    supports_search = False
    supports_forums = True
    supports_links = True
    visible = False

    def forum_pages(self, page, query, settings, emit):
        params = dict(q=format_query(query, settings), type="link", restrict_sr="0")
        url = SITES[REDDIT] + "search/?" + urlencode(params)
        results = search_extractor(url, settings["timeout"])
        posts = ((urljoin(SITES[REDDIT], post["permalink"]), post["title"])
                 for kind, _, post in results if kind == Message.Directory and not post["is_self"])
        for batch in batched(posts, 25):
            yield batch
            page.wait_for_timeout(settings["index_interval"])
