from urllib.parse import urlencode, urlsplit

KAGI = "Kagi Images"
GOOGLE = "Google Images"
FLICKR = "Flickr"
DUCK = "DuckDuckGo Images"
BING = "Bing Images"
YANDEX = "Yandex Images"
VIPER = "Viper"
FAMOUSBOARD = "FamousBoard"
IMAGEFAP = "ImageFap"
PINTEREST = "Pinterest"
WEB = "Web page"
ENABLED = "Enabled providers"
SITES = {
    KAGI: "https://kagi.com/",
    GOOGLE: "https://www.google.com/imghp",
    FLICKR: "https://www.flickr.com/",
    DUCK: "https://duckduckgo.com/",
    BING: "https://www.bing.com/images",
    YANDEX: "https://yandex.com/images/",
    VIPER: "https://viper.to/",
    FAMOUSBOARD: "https://www.famousboard.com/",
    IMAGEFAP: "https://www.imagefap.com/",
    PINTEREST: "https://pinterest.com/",
}
AUTOMATIC = frozenset(SITES) - {VIPER, FAMOUSBOARD, IMAGEFAP}


def target(provider, query):
    if provider == WEB:
        return urlsplit(query).hostname, query
    if '"' not in query:
        query = f'"{query}"'
    base, params = {
        KAGI: ("https://kagi.com/images", {"q": query}),
        GOOGLE: ("https://www.google.com/search", {"udm": 2, "q": query}),
        BING: ("https://www.bing.com/images/search", {"q": query}),
        YANDEX: ("https://yandex.com/images/search", {"text": query}),
        FLICKR: ("https://www.flickr.com/search/", {"text": query}),
        PINTEREST: (SITES[PINTEREST] + "search/pins/", {"q": query, "rs": "content_type_filter", "filter_location": 1}),
        DUCK: ("https://duckduckgo.com/", {"ia": "images", "origin": "funnel_home_website",
                                       "t": "h_", "q": query, "iax": "images"}),
    }[provider]
    return urlsplit(base).hostname, base + "?" + urlencode(params)
