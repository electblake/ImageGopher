import re
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit

from tldextract import TLDExtract


# Use the packaged Public Suffix List. No network requests during filtering.
_extract = TLDExtract(cache_dir=None, suffix_list_urls=())


@cache
def image_domain(host):
    parts = _extract(host)
    return ".".join(filter(None, (parts.domain, parts.suffix)))


@dataclass(frozen=True)
class NameOptions:
    space_replacement: str | None = None
    remove_non_alphanumeric: bool = False

    def clean(self, name):
        if self.remove_non_alphanumeric:
            name = "".join(c for c in name if c.isalnum() or c == " ")
        if self.space_replacement is not None:
            name = name.replace(" ", self.space_replacement)
        return name


def download_directory(base, folder_format, query, site, today, names=NameOptions()):
    # Only separators in the format create subfolders, even for URL queries.
    tokens = {"query": query, "site": site, "date": today}

    def expand(match):
        return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", tokens[match[1]]).rstrip(" .")

    name = re.sub(r"\{(query|site|date)\}", expand, folder_format)
    name = re.sub(r"[^/\\]+", lambda m: names.clean(m[0]), name)
    return base / (base / name).resolve().relative_to(base)


def collection_query(base, folder_format, hosts, today, names=NameOptions()):
    number = 0
    while any(download_directory(base, folder_format, f"collection-{number:04d}", site, today, names).exists()
              for site in hosts):
        number += 1
    return f"collection-{number:04d}"


def link_directories(links, folder, folder_format, query, names=NameOptions()):
    base = Path(folder).resolve()
    today = date.today().isoformat()
    hosts = {urlsplit(url).hostname for url in links}
    if not query and "{query}" in folder_format:
        query = collection_query(base, folder_format, hosts, today, names)
    return {host: download_directory(base, folder_format, query, host, today, names) for host in hosts}


class LinkQueue:
    """Reserve a slot on the input hostname until gallery-dl finishes the link."""

    def __init__(self, links, threads, per_host):
        self.pending = defaultdict(deque)
        for url in links:
            self.pending[urlsplit(url).hostname].append(url)
        self.ready = deque(self.pending)
        self.active = Counter()
        self.per_host = per_host
        self.workers = min(threads, sum(min(per_host, len(urls)) for urls in self.pending.values()))

    def take(self):
        if not self.ready:
            return None
        host = self.ready.popleft()
        url = self.pending[host].popleft()
        self.active[host] += 1
        if self.pending[host] and self.active[host] < self.per_host:
            self.ready.append(host)
        return url

    def complete(self, url):
        host = urlsplit(url).hostname
        if self.active[host] == self.per_host and self.pending[host]:
            self.ready.append(host)
        self.active[host] -= 1
