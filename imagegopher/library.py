import sqlite3
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from platformdirs import user_data_path


ROOT = user_data_path("ImageGopher", appauthor=False)
KAGI = "Kagi Images"
GOOGLE = "Google Images"
FLICKR = "Flickr"
DUCK = "DuckDuckGo Images"
BING = "Bing Images"
YANDEX = "Yandex Images"
WEB = "Web page"
ENABLED = "Enabled providers"
SITES = {
    KAGI: "https://kagi.com/",
    GOOGLE: "https://www.google.com/imghp",
    FLICKR: "https://www.flickr.com/",
    DUCK: "https://duckduckgo.com/",
    BING: "https://www.bing.com/images",
    YANDEX: "https://yandex.com/images/",
}
AUTOMATIC = frozenset(SITES)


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
        DUCK: ("https://duckduckgo.com/", {"ia": "images", "origin": "funnel_home_website",
                                       "t": "h_", "q": query, "iax": "images"}),
    }[provider]
    return urlsplit(base).hostname, base + "?" + urlencode(params)


def session(root):
    # Keep the existing ImageGopher Chrome data directory used for Google sign-in.
    return root / "profiles" / "www.google.com".encode().hex() / "Local State"


def library(root: Path):
    (root / "profiles").mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "library.db")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sites(host TEXT PRIMARY KEY, url TEXT);
        CREATE TABLE IF NOT EXISTS image_origins(
            image_id INTEGER PRIMARY KEY, provider TEXT, site TEXT
        );
        CREATE TABLE IF NOT EXISTS searches(
            id INTEGER PRIMARY KEY, provider TEXT, query TEXT, site TEXT,
            created TEXT DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS images(
            id INTEGER PRIMARY KEY, search_id INTEGER, url TEXT, source TEXT,
            title TEXT, width INTEGER, height INTEGER, preview BLOB, saved TEXT,
            UNIQUE(search_id, url)
        );
    """)
    if db.execute("PRAGMA user_version").fetchone()[0] == 0:
        db.executescript("""
            BEGIN;
            ALTER TABLE images ADD COLUMN linked INTEGER;
            PRAGMA user_version = 1;
            COMMIT;
        """)
    return db
