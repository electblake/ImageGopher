import sys
from contextlib import redirect_stdout
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from functools import cache
from hashlib import sha256
from html.parser import HTMLParser
from math import ceil
from pathlib import Path
from re import Pattern
from time import monotonic, time
from urllib.parse import urlsplit

from filelock import FileLock
from gallery_dl import config, extractor, job
from gallery_dl.extractor.common import BaseExtractor
from gallery_dl.extractor.message import Message
from gallery_dl.extractor.imagehosts import ImagetwistImageExtractor


@dataclass(frozen=True, slots=True)
class ExtractorInstance:
    category: str
    root: str | None


@dataclass(frozen=True, slots=True)
class ExtractorInfo:
    name: str
    category: str
    subcategory: str
    basecategory: str
    root: str
    example: str
    pattern: Pattern[str]
    instances: tuple[ExtractorInstance, ...]


@cache
def list_extractors() -> tuple[ExtractorInfo, ...]:
    """Read the installed gallery-dl registry once, including multi-site instances."""
    catalog = []
    for cls in extractor.extractors():
        instances = ()
        if issubclass(cls, BaseExtractor):
            instances = tuple(ExtractorInstance(category, root) for category, root, _ in cls.instances)
        catalog.append(ExtractorInfo(
            name=cls.__name__,
            category=cls.category,
            subcategory=cls.subcategory,
            basecategory=cls.basecategory,
            root=cls.root,
            example=cls.example,
            pattern=cls.pattern,
            instances=instances,
        ))
    return tuple(catalog)


def supports_url(url: str) -> bool:
    """Check for a matching gallery-dl extractor without fetching the URL."""
    return any(info.pattern.match(url) for info in list_extractors())


def check_links(links: list[str]) -> list[str]:
    """Match each distinct URL locally and preserve input order and duplicates."""
    supported = {url for url in dict.fromkeys(links) if supports_url(url)}
    return [url for url in links if url in supported]


# These listings queue child URLs exclusively. A "user" or "folder" extractor
# on another site may download media directly.
GALLERY_LISTS = {
    "adultphotosets": {"category", "home", "tag"},
    "bbc": {"programme"},
    "behance": {"collection", "user"},
    "bellazon": {"forum"},
    "deviantart": {"user"},
    "erome": {"search", "user"},
    "exhentai": {"favorite", "search"},
    "fitnakedgirls": {"category", "tag"},
    "hentaihand": {"tag"},
    "hentainexus": {"search"},
    "hitomi": {"index", "search", "tag"},
    "imagechest": {"user"},
    "imagefap": {"folder", "user"},
    "imgur": {"search", "tag", "user", "subreddit"},
    "luscious": {"search"},
    "myhentaigallery": {"tag"},
    "nhentai": {"favorite", "search", "tag"},
    "pinterest": {"user"},
    "pixnet": {"folder", "user"},
    "redgifs": {"collections"},
    "pornhub": {"photos"},
    "pornpics": {"category", "listing", "search", "tag"},
    "slickpic": {"user"},
    "xasiat": {"category", "model", "search", "tag"},
    "xhamster": {"user"},
    "xvideos": {"user"},
}


def is_gallery_list(source) -> bool:
    if source.category == "flickr" and source.subcategory == "album":
        # Flickr uses one pattern for both /albums and /albums/<id>.
        return source.groups[1] is None
    return source.subcategory == "albums" or (
        source.category in GALLERY_LISTS and source.subcategory in GALLERY_LISTS[source.category]
    )


def search_extractor(url, timeout):
    """Initialize the site's gallery-dl session with the provider timeout in seconds."""
    with config.apply([(("extractor",), "timeout", timeout / 1000)]):
        source = extractor.find(url)
        source.initialize()
        if source.category == "deviantart":
            DeviantartCooldown().attach(source)
    return source


def gallery_links(source):
    """Yield queued child URLs without running a download job."""
    for kind, link, _ in source:
        if kind == Message.Queue and link.startswith(("https://", "http://")):
            yield link


class GalleryProgress:
    """Forward gallery-dl's native output callbacks, including nested downloads."""

    def __init__(self, emit):
        self.emit = emit

    def start(self, path):
        self.next_update = monotonic()
        self.emit("file_start", path)

    def progress(self, bytes_total, bytes_downloaded, bytes_per_second):
        now = monotonic()
        if now >= self.next_update:
            self.next_update = now + 0.25
            self.emit("file_progress", bytes_total, bytes_downloaded, bytes_per_second)

    def success(self, path):
        self.emit("file_saved", path)

    def skip(self, path):
        self.emit("file_skipped", path)


class DeviantartCooldown:
    """Pace gallery-dl's existing OAuth loop according to DeviantArt's rate limits."""

    def __init__(self):
        self.backoff = 0

    def attach(self, source):
        request = source.request

        def paced_request(url, *args, **kwargs):
            response = request(url, *args, **kwargs)
            if url.startswith("https://www.deviantart.com/api/v1/oauth2/"):
                self.update(source.api, response)
            return response

        source.request = paced_request

    def update(self, api, response):
        if response.status_code == 429:
            if not self.backoff:
                self.pacing = api.delay
            # https://deviantart.readme.io/docs/errors#rate-limits
            self.backoff = min(900, max(1, self.backoff * 2))
            seconds = self.backoff
            if "Retry-After" in response.headers:
                retry = response.headers["Retry-After"]
                seconds = int(retry) if retry.isdigit() else ceil(parsedate_to_datetime(retry).timestamp() - time())
            seconds = max(1, seconds, self.pacing)
            # gallery-dl 1.32.22 increments values below 30 before logging and sleeping.
            api.delay = seconds - 1 if seconds <= 30 else seconds
        elif self.backoff and 200 <= response.status_code < 400:
            self.backoff = 0
            api.delay = max(self.pacing, api.delay_min)


class ImageTwistPage(HTMLParser):
    """Read the photo element, ignoring markup embedded in scripts."""

    def __init__(self):
        super().__init__()
        self.photos = []

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            image = dict(attrs)
            if "class" in image and "pic" in image["class"].split():
                self.photos.append((image["src"], image["alt"]))


def imagetwist_photo(page):
    parser = ImageTwistPage()
    parser.feed(page)
    parser.close()
    photo, = parser.photos
    return photo


class ConcurrentDownloadJob(job.DownloadJob):
    """Serialize gallery-dl's existence check, .part write and rename for matching filenames."""

    def __init__(self, url, parent=None):
        super().__init__(url, parent)
        if parent is not None:
            self.lock_dir = parent.lock_dir
            self.names = parent.names
            self.out = parent.out

    def run(self):
        # Extraction can make many API calls before the first file callback.
        source = self.extractor
        if isinstance(source, ImagetwistImageExtractor):
            source.get_info = imagetwist_photo
        if source.category == "deviantart":
            DeviantartCooldown().attach(source)
        request = source.request
        sleep = source.sleep
        emit = self.out.emit

        def report_request(url, *args, **kwargs):
            emit("extract_request", urlsplit(url).hostname)
            # Child extractors can reach the same service from different input hosts.
            if source.category in ("imagebam", "imgbox"):
                with FileLock(self.lock_dir / f"{source.category}.lock", fallback_to_soft=False):
                    report_sleep(1, "interval")
                    response = request(url, *args, **kwargs)
            else:
                response = request(url, *args, **kwargs)
            emit("extract_response")
            return response

        def report_sleep(seconds, reason):
            emit("extract_sleep", reason, monotonic() + seconds)
            sleep(seconds, reason)
            emit("extract_resume")

        source.request = report_request
        source.sleep = report_sleep
        return super().run()

    def initialize(self, kwdict=None):
        super().initialize(kwdict)
        build_filename = self.pathfmt.build_filename

        def clean_filename(fields):
            filename = build_filename(fields)
            suffix = "." + fields["extension"]
            if filename.endswith(suffix):
                return self.names.clean(filename.removesuffix(suffix)) + suffix
            return self.names.clean(filename)

        self.pathfmt.build_filename = clean_filename

    def handle_url(self, url, kwdict):
        name = self.pathfmt.build_filename(dict(kwdict, extension=""))
        key = sha256((self.pathfmt.directory + name).casefold().encode()).hexdigest()
        with FileLock(self.lock_dir / key, fallback_to_soft=False):
            super().handle_url(url, kwdict)


def download_batch(links, directories, lock_dir, emit, resolve_conflicts, names, providers):
    """Process links as assigned, with gallery-dl's aggregate exit status."""
    created = set()
    lock_dir.mkdir(parents=True, exist_ok=True)
    progress = GalleryProgress(emit)
    config.set(("extractor",), "directory", [])
    config.set(("extractor",), "skip", "enumerate" if resolve_conflicts else True)
    config.set(("extractor", "directlink"), "filename", "{filename}.{extension}")
    config.set(("output",), "mode", "null")
    config.set(("downloader", "http"), "progress", 0.25)
    status = 0
    for number, url in enumerate(links, 1):
        started = monotonic()
        emit("link_start", number, url)
        host = urlsplit(url).hostname
        directory = directories[host]
        if directory not in created:
            Path(directory).mkdir(parents=True, exist_ok=True)
            created.add(directory)
            emit("directory", directory)
        options = [(("extractor",), "base-directory", str(directory))]
        if host in providers:
            settings = providers[host]
            if "videos" in settings and not settings["videos"]:
                options.append((("extractor",), "file-filter", "extension not in exts_video"))
            options.append((("extractor",), "timeout", settings["timeout"] / 1000))
            if settings["download_interval"]:
                options.append((("extractor",), "sleep", settings["download_interval"] / 1000))
        with config.apply(options), redirect_stdout(sys.stderr):
            download = ConcurrentDownloadJob(url)
            download.lock_dir = lock_dir
            download.names = names
            download.out = progress
            result = download.run()
        status |= result
        emit("link_complete", number, url, result, monotonic() - started)
    return status
