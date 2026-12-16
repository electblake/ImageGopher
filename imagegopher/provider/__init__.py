from urllib.parse import quote, urlencode, urlsplit

KAGI = "Kagi Images"
GOOGLE = "Google Images"
FLICKR = "Flickr"
DUCK = "DuckDuckGo Images"
BING = "Bing Images"
BAIDU = "Baidu Images"
STARTPAGE = "Startpage Images"
YANDEX = "Yandex Images"
VIPER = "Viper"
FAMOUSBOARD = "FamousBoard"
PHUN = "Phun"
IMAGEFAP = "ImageFap"
PICTOA = "Pictoa"
PINTEREST = "Pinterest"
REDGIFS = "RedGIFs"
EROME = "EroMe"
IMGUR = "Imgur"
DEVIANTART = "DeviantArt"
SCROLLLER = "Scrolller"
REDDIT = "Reddit"
BELLAZON = "Bellazon"
LISTAL = "Listal"
BUNKR = "Bunkr"
PORNGIFPIC = "PornGIFPic"
TUMBLR = "Tumblr"
WEB = "Web page"
ENABLED = "Enabled providers"
SITES = {
    KAGI: "https://kagi.com/",
    GOOGLE: "https://www.google.com/imghp",
    FLICKR: "https://www.flickr.com/",
    DUCK: "https://duckduckgo.com/",
    BING: "https://www.bing.com/images",
    BAIDU: "https://image.baidu.com/",
    STARTPAGE: "https://www.startpage.com/",
    YANDEX: "https://yandex.com/images/",
    VIPER: "https://viper.to/",
    FAMOUSBOARD: "https://www.famousboard.com/",
    PHUN: "https://forum.phun.org/search/",
    IMAGEFAP: "https://www.imagefap.com/",
    PICTOA: "https://www.pictoa.com/",
    PINTEREST: "https://pinterest.com/",
    REDGIFS: "https://www.redgifs.com/",
    EROME: "https://www.erome.com/",
    IMGUR: "https://imgur.com/",
    DEVIANTART: "https://www.deviantart.com/",
    SCROLLLER: "https://scrolller.com/",
    REDDIT: "https://www.reddit.com/",
    BELLAZON: "https://www.bellazon.com/main/",
    LISTAL: "https://www.listal.com/",
    BUNKR: "https://bunkr.cr/",
    PORNGIFPIC: "https://www.porngifpic.com/",
    TUMBLR: "https://www.tumblr.com/",
}
FORUM_ONLY = {IMAGEFAP, PHUN, PICTOA, PINTEREST, BELLAZON, BUNKR, LISTAL, REDDIT, SCROLLLER}
AUTOMATIC = frozenset(SITES) - {VIPER, FAMOUSBOARD} - FORUM_ONLY
DIRECT_MP4 = {REDGIFS, EROME, IMGUR}
UNQUOTED = {FAMOUSBOARD, PICTOA, REDGIFS, SCROLLLER, LISTAL, BUNKR, PORNGIFPIC}


def format_query(query, settings):
    if not settings["quote_queries"]:
        return query[1:-1] if query.startswith('"') and query.endswith('"') else query
    return query if '"' in query else f'"{query}"'


def target(provider, query, providers):
    if provider == WEB:
        return urlsplit(query).hostname, query
    site = urlsplit(SITES[provider]).hostname
    query = format_query(query, providers[site])
    if provider == REDGIFS:
        return site, SITES[REDGIFS] + "gifs/" + quote(query, safe="")
    if provider == PORNGIFPIC:
        return site, SITES[PORNGIFPIC] + "search/" + quote(query, safe="")
    if provider in (STARTPAGE, TUMBLR):
        # These providers submit the formatted term through their own search interface.
        return site, query
    base, params = {
        KAGI: ("https://kagi.com/images", {"q": query}),
        GOOGLE: ("https://www.google.com/search", {"udm": 2, "q": query}),
        BING: ("https://www.bing.com/images/search", {"q": query}),
        BAIDU: (SITES[BAIDU] + "search/index", {"tn": "baiduimage", "fm": "result", "ie": "utf-8", "word": query}),
        YANDEX: ("https://yandex.com/images/search", {"text": query}),
        FLICKR: ("https://www.flickr.com/search/", {"text": query}),
        EROME: (SITES[EROME] + "search", {"q": query}),
        IMGUR: (SITES[IMGUR] + "search", {"q": query}),
        DEVIANTART: (SITES[DEVIANTART] + "search", {"q": query}),
        DUCK: ("https://duckduckgo.com/", {"ia": "images", "origin": "funnel_home_website",
                                       "t": "h_", "q": query, "iax": "images"}),
    }[provider]
    return site, base + "?" + urlencode(params)
