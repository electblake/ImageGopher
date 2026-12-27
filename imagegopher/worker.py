"""One process per indexing, link checking or download job."""
import json
import logging
import os
import sys
from collections import Counter, defaultdict, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import date
from importlib.metadata import version
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import urlsplit

from . import tasks
from .backend import browser
from .library import library
from .outputs import NameOptions, download_directory
from .provider import AUTOMATIC, DIRECT_MP4, ENABLED, GOOGLE, SITES, STARTPAGE, WEB, YANDEX, target
from .provider.google import needs_verification, wait_for_verification
from .provider.registry import LINK_NAMES, LINK_SCANNERS, PROVIDERS, link_site
from .provider.startpage import cooldown_seconds


def emit(*values, stream=sys.stdout):
    if values[0] not in ("session", "profile_released"):
        tasks.wait_running()
    # gallery-dl redirects its own text output while its callbacks still send JSON.
    print(json.dumps(values), file=stream, flush=True)


class DownloadLogHandler(logging.Handler):
    """Keep library diagnostics ordered with the worker's link and file events."""

    def emit(self, record):
        emit("diagnostic", record.levelno, record.name, self.format(record))


def index(db, provider, site, limit, results, seen, collection, search):
    before = len(seen)
    for metadata, thumbnail in tasks.queued(results):
        if thumbnail is None:
            continue
        if provider == WEB:
            url, source, title, width, height, linked = metadata
        else:
            url, source, title, width, height = metadata
            linked = None
        if url in seen or not url.startswith(("https://", "http://")):
            continue
        if search is None:
            search = db.execute("INSERT INTO searches(provider,query,site) VALUES(?,?,?)",
                                collection).lastrowid
            db.commit()
            emit("search", search)
        row = db.execute("""INSERT INTO images
            (search_id,url,source,title,width,height,preview,linked)
            VALUES(?,?,?,?,?,?,?,?)""",
            (search, url, source, title, width, height, thumbnail, linked)).lastrowid
        if collection[0] == ENABLED:
            db.execute("INSERT INTO image_origins VALUES(?,?,?)", (row, provider, site))
        db.commit()
        seen.add(url)
        emit("image", row)
        if len(seen) - before == limit:
            break
    return search


def visit(profile, db, jobs, query, limit, providers, total_limit, share_session=False):
    multiple = len(jobs) > 1
    automatic = multiple or jobs[0][0] in AUTOMATIC
    needs_window = any(PROVIDERS[name].visible or name == WEB or
                       providers[urlsplit(SITES[name]).hostname].get("chrome_verification")
                       for name, _ in jobs)
    with browser.search_page(profile, automatic, needs_window) as page:
        if share_session:
            emit("session", page.context.storage_state())
        browser.PageSession(page, emit, interactive=needs_window, minimize=automatic)

        def document_response(response):
            if response.request.is_navigation_request() and response.frame == page.main_frame:
                emit("document_status", response.status)
                if provider == STARTPAGE and (delay := cooldown_seconds(response)) is not None:
                    emit("log", f"Startpage rate limit reached. Resuming search in {delay} seconds.")

        def yandex_loaded():
            if "/showcaptcha" in urlsplit(page.url).path:
                emit("yandex_verification", browser.browser_pid(page))
            else:
                emit("yandex_verified")

        page.on("response", document_response)
        seen = set()
        search = None
        for provider, term in tasks.queued(jobs):
            site, url = target(provider, term, providers)
            settings = providers[site]
            adapter = PROVIDERS[provider]
            emit("provider", site)
            if provider == YANDEX:
                page.on("domcontentloaded", yandex_loaded)
            if provider in AUTOMATIC:
                emit("indexing", provider)
            if adapter.visible and provider != GOOGLE:
                emit("log", f"If {provider} needs verification, restore Chrome from the taskbar to complete it.")
            results = browser.open_results(page, adapter, url, seen, settings)
            if provider == GOOGLE and needs_verification(page):
                emit("google_verification", browser.browser_pid(page))
                wait_for_verification(page)
                emit("google_verified")
            if not automatic:
                emit("ready")
                if input() == "cancel":
                    return
            collection = (ENABLED, query, "") if multiple else (provider, term, site)
            site_limit = min(limit, total_limit - len(seen))
            search = index(db, provider, site, site_limit, results, seen, collection, search)
            if provider == YANDEX:
                page.remove_listener("domcontentloaded", yandex_loaded)
            emit("provider_complete", site)
            if len(seen) == total_limit:
                break
    emit("indexed", len(seen))


@dataclass(frozen=True)
class Download:
    key: int
    url: str
    directory: Path
    headers: dict
    timeout: int
    host: str
    site: str
    intervals: dict
    resolve_conflicts: bool
    names: NameOptions = NameOptions()
    allow_mp4: bool = False


def next_download(pending, hosts, threads_per_host, busy, deadlines):
    now = monotonic()
    wake = None
    for group, queue in pending.items():
        job = queue[0]
        if hosts[job.host] >= threads_per_host or busy.intersection(job.intervals):
            continue
        ready = max(deadlines.get(("host", job.host), 0),
                    max((deadlines.get(k, 0) for k in job.intervals), default=0))
        if ready <= now:
            queue.popleft()
            if not queue:
                del pending[group]
            return job, None
        wake = ready if wake is None else min(wake, ready)
    return None, wake


class ImageWorker:
    def __init__(self, state, shutdown):
        self.thread = shutdown.enter_context(ThreadPoolExecutor(max_workers=1))
        self.resources = ExitStack()
        shutdown.callback(self.close)
        self.client = self.thread.submit(self.resources.enter_context, browser.download_client(state))

    def download(self, job):
        return browser.download_image(*self.client.result(), job)

    def close(self):
        self.thread.submit(self.resources.close).result()


def run_downloads(db, jobs, state, threads, threads_per_host):
    # Only the coordinator owns scheduling, SQLite and the stdout event stream.
    pending = defaultdict(deque)
    for job in jobs:
        pending[job.host, tuple(job.intervals)].append(job)
    active = {}
    hosts = Counter()
    busy = set()
    deadlines = {}
    idle = []
    outcomes = defaultdict(Counter)
    started = 0
    with ExitStack() as shutdown:
        while pending or active:
            if pending and not tasks.take():
                pending.clear()
                emit("queue_size", started, [job.key for job, _ in active.values()])
                if not active:
                    break
            wake = None
            if len(active) < threads:
                job, wake = next_download(pending, hosts, threads_per_host, busy, deadlines)
                if job is not None:
                    worker = idle.pop() if idle else ImageWorker(state, shutdown)
                    result = worker.thread.submit(worker.download, job)
                    active[result] = (job, worker)
                    hosts[job.host] += 1
                    busy.update(job.intervals)
                    started += 1
                    emit("log", f"Downloading {started}/{len(jobs)}  {job.url}")
                    continue
            timeout = None if wake is None else max(0, wake - monotonic())
            if not active:
                emit("log", f"Waiting {timeout:.1f} s for the next download interval")
                while timeout > 0 and not tasks.flags[tasks.CLEARED]:
                    sleep(min(timeout, 0.1))
                    timeout = wake - monotonic()
                continue
            if pending and (timeout is None or timeout > 0.2):
                timeout = 0.2
            done, _ = wait(active, timeout=timeout, return_when=FIRST_COMPLETED)
            for future in done:
                job, worker = active.pop(future)
                idle.append(worker)
                hosts[job.host] -= 1
                busy.difference_update(job.intervals)
                for key, interval in job.intervals.items():
                    deadlines[key] = monotonic() + interval
                if future.exception() is not None:
                    emit("image_failed", job.key, job.url, str(future.exception()))
                    outcomes[job.site]["failed"] += 1
                    # Surface each original exception at batch exit without cancelling sibling jobs.
                    shutdown.callback(future.result)
                    continue
                event, cooldown = future.result()
                if cooldown is not None:
                    host, delay = cooldown
                    key = ("host", host)
                    deadlines[key] = max(deadlines.get(key, 0), monotonic() + delay)
                    emit("log", f"{host} requested a {delay} second pause before further downloads.")
                outcomes[job.site][event[0]] += 1
                if event[0] == "saved":
                    db.execute("UPDATE images SET saved=? WHERE id=?", (event[2], job.key))
                    db.commit()
                emit(*event)
        for site, counts in outcomes.items():
            emit("log", f"[download] {site} - {counts['saved']} saved - {counts['skipped']} skipped"
                        f" - {counts['failed']} failed")


def download(profile, db, search, ids, folder, folder_format, providers, threads, threads_per_host,
             resolve_conflicts, names=NameOptions(), state=None):
    base = Path(folder).resolve()
    today = date.today().isoformat()
    directories = set()
    if state is None:
        state = browser.storage_state(profile)
        emit("profile_released")
    agent = f"ImageGopher/{version('imagegopher')} (desktop image downloader)"
    jobs = []
    for key in ids:
        image = db.execute("""SELECT images.url, images.source, searches.query,
                            CASE WHEN searches.provider=? THEN o.site ELSE searches.site END AS site,
                            CASE WHEN searches.provider=? THEN o.provider ELSE searches.provider END AS provider
                            FROM images JOIN searches ON images.search_id=searches.id
                            LEFT JOIN image_origins o ON o.image_id=images.id
                            WHERE images.id=? AND images.search_id=?""",
                           (ENABLED, ENABLED, key, search)).fetchone()
        directory = download_directory(base, folder_format, image["query"], image["site"], today, names)
        if directory not in directories:
            emit("log", f"Preparing {directory}")
            directory.mkdir(parents=True, exist_ok=True)
            directories.add(directory)
            emit("directory", str(directory))
        provider = PROVIDERS[image["provider"]]
        headers = browser.download_headers(agent, image["source"], source_referer=provider.source_referer)
        host = urlsplit(image["url"]).hostname
        wikimedia = host == "wikimedia.org" or host.endswith(".wikimedia.org")
        site = image["site"]
        settings = providers[site]
        intervals = {}
        if settings["download_interval"]:
            intervals[site] = settings["download_interval"] / 1000
        if wikimedia:
            intervals["Wikimedia"] = 10
        jobs.append(Download(key, image["url"], directory, headers, settings["timeout"], host, site, intervals,
                             resolve_conflicts, names, image["provider"] in DIRECT_MP4 and settings["videos"]))
    run_downloads(db, jobs, state, threads, threads_per_host)
    emit("downloaded", os.path.commonpath(directories))


def scan_links(profile, links, providers):
    from gallery_dl import config, extractor

    from .backend.gallery_dl import gallery_links, is_gallery_list

    # Provider discovery takes precedence over gallery-dl's thread extractors.
    scanners = [(name, scanner) for name, scanner in LINK_SCANNERS.items() if name in providers]
    seen = {}
    supported = []
    inputs = set(links)
    pending = []
    last_update = None

    def progress(force=False):
        nonlocal last_update
        now = monotonic()
        if force or last_update is None or now - last_update >= 0.2:
            emit("scan_progress", index, len(links), pages, len(seen), len(supported) + len(pending))
            last_update = now

    def publish():
        if pending:
            supported.extend(pending)
            emit("scan_links_batch", pending.copy())
            pending.clear()

    def resolve(url):
        if url in seen:
            return seen[url]
        source = extractor.find(url)
        seen[url] = source is not None
        if source is None:
            return False
        host = urlsplit(url).hostname
        site = link_site(host)
        enabled = site and LINK_NAMES[site] in providers
        if is_gallery_list(source) and (enabled or url in inputs):
            publish()
            progress(force=True)
            log(f"Finding galleries on {url}")
            options = []
            if enabled:
                settings = providers[LINK_NAMES[site]]
                options.append((("extractor",), "timeout", settings["timeout"] / 1000))
                if settings["index_interval"]:
                    options.append((("extractor",), "sleep-request", settings["index_interval"] / 1000))
            with config.apply(options):
                source.initialize()
            collect(gallery_links(source))
        else:
            pending.append(url)
        return True

    def collect(links):
        for url in links:
            tasks.wait_running()
            resolve(url)
            progress()
        publish()

    def log(message):
        emit("log", message)

    scanned = set()
    with ExitStack() as stack:
        page = None
        for index, url in enumerate(tasks.queued(links)):
            pages = 0
            progress()
            for name, scanner in scanners:
                if target_url := scanner.scan_target(url):
                    break
            else:
                if resolve(url):
                    continue
                scanner = None
                target_url = url
            if target_url in scanned:
                continue
            scanned.add(target_url)
            publish()
            progress(force=True)
            emit("log", f"Scanning {target_url}")
            if page is None:
                interactive = any(providers[name].get("chrome_verification") for name, _ in scanners)
                context = stack.enter_context(browser.browser_context(profile, headless=not interactive))
                page = context.pages[0]
                if interactive:
                    browser.minimize_window(context, page)
                browser.PageSession(page, emit, interactive=interactive)
            if scanner is None:
                collect(browser.page_links(page, url))
            else:
                settings = providers[name]
                browser.prepare_page(page, settings)
                for address, discovered in tasks.queued(scanner.pages(page, target_url, log, settings["index_interval"])):
                    collect(discovered)
                    pages += 1
                    progress(force=True)
                    log(f"Found {len(discovered)} post links on {address} - {len(supported)} supported so far")
        publish()
    log(f"Checked {len(seen)} unique links with gallery-dl")
    return supported


def search_forums(profile, providers, query, share_session=False):
    needs_window = any(PROVIDERS[name].visible or settings.get("chrome_verification")
                       for name, settings in providers.items())
    seen = set()
    with browser.search_page(profile, automatic=True, needs_window=needs_window) as page:
        if share_session:
            emit("session", page.context.storage_state())
        browser.PageSession(page, emit, interactive=needs_window)
        for name, settings in tasks.queued(providers.items()):
            emit("log", f"Searching {name}")
            provider = PROVIDERS[name]
            browser.prepare_page(page, settings)
            for number, entries in enumerate(tasks.queued(provider.forum_pages(page, query, settings, emit)), 1):
                batch = {url: title for url, title in entries if url not in seen}
                seen.update(batch)
                emit("forums", list(batch.items()))
                emit("log", f"{name} page {number} - {len(batch)} new results")


def main():
    job = json.loads(input())
    tasks.attach(job.pop("control"))
    root = Path(job.pop("root"))
    action = job.pop("action")
    if action in ("download", "download_links"):
        job["names"] = NameOptions(**job["names"])
    if action in ("scan_links", "check_links"):
        links = [url for url in job["links"] if url.startswith(("https://", "http://"))]
        if action == "scan_links":
            scan_links(Path(job["profile"]), links, job["providers"])
            emit("scanned")
        else:
            from .backend.gallery_dl import supports_url

            checked = []
            supported = {}
            for i, url in enumerate(tasks.queued(links), 1):
                if url not in supported:
                    supported[url] = supports_url(url)
                if supported[url]:
                    checked.append(url)
                emit("check_progress", i)
            emit("checked", checked)
        return
    if action == "download_links":
        from .backend.gallery_dl import download_batch

        logging.getLogger().addHandler(DownloadLogHandler(logging.WARNING))
        resolve_conflicts = job.pop("resolve_conflicts")
        links = map(json.loads, sys.stdin)
        raise SystemExit(download_batch(links, job["directories"], root / "download-locks", emit,
                                        resolve_conflicts, job["names"], job["providers"]))
    profile = Path(job.pop("profile"))
    if action in ("visit", "search_forums"):
        job["share_session"] = True
    if action == "search_forums":
        search_forums(profile, **job)
        return
    if action == "browser":
        browser.open_browser(profile, job["url"])
        return
    db = library(root)
    {"visit": visit, "download": download}[action](profile, db, **job)
    db.close()


if __name__ == "__main__":
    main()
