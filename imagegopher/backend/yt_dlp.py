from functools import cache

from yt_dlp.extractor import gen_extractor_classes


@cache
def list_extractors() -> tuple[type, ...]:
    """Return yt-dlp's site-specific extractors in matching order."""
    return tuple(cls for cls in gen_extractor_classes() if cls.ie_key() != "Generic")


@cache
def video_providers() -> frozenset[str]:
    """Index dedicated extractor keys for provider lists, independent of URL paths."""
    return frozenset(cls.ie_key().casefold() for cls in list_extractors())


def supports_url(url: str) -> bool:
    """Check for a dedicated extractor without fetching the URL."""
    return any(cls.suitable(url) for cls in list_extractors())


def check_links(links: list[str]) -> list[str]:
    """Match each distinct URL locally and preserve input order and duplicates."""
    supported = {url for url in dict.fromkeys(links) if supports_url(url)}
    return [url for url in links if url in supported]
