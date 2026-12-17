"""Providers can combine image search and forum discovery independently."""
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Iterator
from typing import NotRequired, TypedDict

from playwright.sync_api import Page


class ProviderSettings(TypedDict):
    timeout: int
    index_interval: int
    download_interval: int
    quote_queries: NotRequired[bool]
    perpage: NotRequired[int]
    chrome_verification: NotRequired[bool]


# URL, source, title, width, height. Web page results also carry a linked flag.
# Playwright returns JavaScript arrays as lists.
type ImageMetadata = tuple[str, str, str | None, int, int] | list[str | int | bool]
type SearchResult = tuple[ImageMetadata, bytes]
type ForumEntry = tuple[str, str] | list[str]


class BaseProvider:
    supports_search: bool = False
    supports_forums: bool = False
    supports_links: bool = False
    uses_browser_search: bool = True
    visible: bool = False
    source_referer: bool = False


class SearchProvider(BaseProvider, ABC):
    supports_search = True

    @abstractmethod
    def open(self, page: Page, target: str, seen: set[str], timeout: int, /) -> Iterator[SearchResult]:
        """Return image metadata and previews for a URL or search term."""


class ForumProvider(BaseProvider, ABC):
    supports_forums = True

    @abstractmethod
    def forum_pages(self, page: Page, query: str, settings: ProviderSettings,
                    emit: Callable[..., None]) -> Iterator[Iterable[ForumEntry]]:
        """Yield pages of (URL, title) pairs for threads or collections."""
