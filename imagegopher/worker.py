"""One process per browser visit or download batch."""
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict, deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import date
from importlib.metadata import version
from pathlib import Path
from queue import SimpleQueue
from time import monotonic, sleep
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import sync_playwright
from PySide6.QtCore import QMimeDatabase

from .bing import bing_results
from .library import (AUTOMATIC, BING, DUCK, ENABLED, FLICKR, GOOGLE, KAGI, WEB, YANDEX,
                      library, target)
from .provider_utils import preview_bytes, request_bytes, scripts
from .yandex import yandex_results

EXTENSIONS = {f"image/{ext}": "." + ext for ext in
              ("png", "gif", "webp", "avif", "bmp", "tiff", "heic", "heif", "jxl")}
EXTENSIONS.update({"image/jpeg": ".jpg", "image/svg+xml": ".svg"})


def kagi_results(page, seen):
    # Read the rendered results. Only previewing a new tile can advance the page.
    items = page.locator("._0_img-results .item[data-content_url]:not(.item_img_preview):visible")
    while True:
        batch = items.evaluate_all("""items => items.map(item => {
            const d = item.dataset;
            const url = new URL(d.content_url);
            url.hash = "";
            return [url.href, d.host_url, d.title, Number(d.width), Number(d.height)];
        })""")
        before = len(seen)
        for position, metadata in enumerate(batch):
            url = metadata[0]
            if url in seen or not url.startswith(("https://", "http://")):
                continue
            preview = items.nth(position).locator("img").first
            yield metadata, preview_bytes(preview)
        if len(seen) == before or items.count() == len(batch):
            return


class WebPage:
    selector = "img:visible"
    metadata = """img => [img.currentSrc, location.href, img.alt,
                           img.naturalWidth, img.naturalHeight,
                           img.closest('a[href]') !== null]"""

    @staticmethod
    def preview(item):
        return item


def tiles(page, items):
    page.evaluate("window.scrollTo(0, 0)")
    offset = 0
    while items.count() > offset:
        batch = items.all()
        yield from batch[offset:]
        offset = len(batch)
        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        page.wait_for_timeout(1200)


def dom_results(page, adapter):
    items = page.locator(adapter.selector)
    items.first.wait_for(state="visible")
    for item in tiles(page, items):
        preview = adapter.preview(item)
        preview.scroll_into_view_if_needed()
        preview.evaluate("img => img.decode()")
        yield item.evaluate(adapter.metadata), preview.screenshot(type="jpeg", quality=78)


def google_results(page):
    items = page.locator("[data-docid][data-lpage]:visible")
    pattern = r'"([\w-]+)",\["https?[^"]+",\d+,\d+\],(\["https?[^"]+",\d+,\d+\])'
    # The initial grid is embedded in scripts. Scrolling delivers more records via /search.
    batches = []
    decoder = json.JSONDecoder()

    def capture(response):
        if urlsplit(response.url).path == "/search" and response.request.resource_type in ("xhr", "fetch"):
            batches.append(response)

    page.on("response", capture)
    items.first.wait_for(state="visible")
    # Verification can navigate to a new document whose grid precedes its metadata scripts.
    page.wait_for_load_state("load")
    originals = dict(re.findall(pattern, scripts(page)))
    for tile in tiles(page, items):
        while batches:
            # Each appended tile's metadata is a JSON array encoded as a string.
            body = batches.pop(0).text()
            for match in re.finditer(r'"\[0,\\"[\w-]+\\",\[\\"https?://', body):
                record, _ = decoder.raw_decode(body, match.start())
                originals.update(re.findall(pattern, record))
        key = tile.get_attribute("data-docid")
        url, height, width = json.loads(originals[key])
        img = tile.locator("img").first
        thumbnail = preview_bytes(img)
        source = tile.get_attribute("data-lpage")
        yield (url, source, img.get_attribute("alt"), width, height), thumbnail


def flickr_results(page, url, seen, timeout):
    marker = '"main":{"search-photos-lite-models":'
    decoder = json.JSONDecoder()
    number = 1
    while True:
        address = url if number == 1 else f"{url}&page={number}"
        page.goto(address, wait_until="domcontentloaded")
        script = scripts(page)
        models, _ = decoder.raw_decode(script, script.index(marker) + len(marker))
        photos = models[0]["data"]["photos"]["data"]
        # Flickr pads earlier pages with nulls in the embedded collection.
        for entry in photos["_data"]:
            if entry is None:
                continue
            photo = entry["data"]
            sizes = [size["data"] for size in photo["sizes"]["data"].values()]
            largest = max(sizes, key=lambda size: size["width"] * size["height"])
            image = urljoin(page.url, largest["url"])
            if image in seen:
                continue
            source = f"https://www.flickr.com/photos/{photo['ownerNsid']}/{photo['id']}/"
            metadata = (image, source, photo["title"], largest["width"], largest["height"])
            preview = min(sizes, key=lambda size: abs(max(size["width"], size["height"]) - 320))
            yield metadata, request_bytes(page, urljoin(page.url, preview["url"]), timeout)
        if photos["fetchedEnd"] or len(photos["_data"]) >= photos["totalItems"]:
            return
        number += 1


def duck_image_batch(response):
    parsed = urlsplit(response.url)
    return (parsed.hostname == "duckduckgo.com" and parsed.path == "/i.js"
            and response.status == 200)


def duck_results(page, seen, timeout, batch):
    while True:
        for result in batch["results"]:
            url = result["image"]
            if url in seen or not url.startswith(("https://", "http://")):
                continue
            metadata = (url, result["url"], result["title"], result["width"], result["height"])
            yield metadata, request_bytes(page, result["thumbnail"], timeout)
        if "next" not in batch:
            return
        # The next link alone lacks the parameters added by the live results page.
        with page.expect_response(duck_image_batch, timeout=timeout) as following:
            page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        batch = following.value.json()


def emit(*values):
    print(json.dumps(values), flush=True)


def paced_results(page, results, interval):
    for result in results:
        yield result
        if interval:
            page.wait_for_timeout(interval)


def index(db, page, provider, site, limit, results, seen, collection, search, settings):
    before = len(seen)
    for metadata, thumbnail in paced_results(page, results, settings["index_interval"]):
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


def open_browser(profile, url):
    chrome = Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe"
    subprocess.run([str(chrome), f"--user-data-dir={profile}", "--no-first-run",
                    "--no-default-browser-check", "--disable-background-mode", url], check=True)


def browser_context(playwright, profile, *, headless):
    profile = (profile / "Local State").resolve(strict=True).parent
    return playwright.chromium.launch_persistent_context(
        profile, channel="chrome", headless=headless)


class Provider:
    visible = False
    source_referer = False

    def open(self, page, url, seen, timeout):
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_load_state("load")
        return self.results(page, seen)

    def headers(self, agent, source):
        headers = {"User-Agent": agent}
        if self.source_referer:
            headers["Referer"] = urljoin(source, "/")
        return headers


class Kagi(Provider):
    source_referer = True
    results = staticmethod(kagi_results)


class Google(Provider):
    visible = True

    def open(self, page, url, seen, timeout):
        page.goto(url, wait_until="domcontentloaded")
        return google_results(page)


class Flickr(Provider):
    source_referer = True
    open = staticmethod(flickr_results)


class Bing(Provider):
    source_referer = True
    open = staticmethod(bing_results)


class Yandex(Provider):
    visible = True
    source_referer = True
    open = staticmethod(yandex_results)


class Web(Provider):
    def results(self, page, seen):
        return dom_results(page, WebPage)


class DuckDuckGo(Provider):
    visible = True
    source_referer = True

    def open(self, page, url, seen, timeout):
        # The first batch can arrive before DOMContentLoaded or after verification.
        with page.expect_response(duck_image_batch, timeout=timeout) as first:
            page.goto(url, wait_until="domcontentloaded")
        return duck_results(page, seen, timeout, first.value.json())


PROVIDERS = {
    KAGI: Kagi(),
    GOOGLE: Google(),
    FLICKR: Flickr(),
    DUCK: DuckDuckGo(),
    BING: Bing(),
    YANDEX: Yandex(),
    WEB: Web(),
}


def visit(playwright, profile, db, jobs, query, limit, providers):
    multiple = len(jobs) > 1
    automatic = multiple or jobs[0][0] in AUTOMATIC
    needs_window = any(PROVIDERS[name].visible for name, _ in jobs)
    context = browser_context(playwright, profile, headless=automatic and not needs_window)
    # Opening another tab restores minimized Chrome on Windows.
    page = context.pages[0]
    if automatic and needs_window:
        cdp = context.new_cdp_session(page)
        window = cdp.send("Browser.getWindowForTarget")
        cdp.send("Browser.setWindowBounds", {
            "windowId": window["windowId"], "bounds": {"windowState": "minimized"},
        })
        cdp.detach()
    seen = set()
    search = None
    for provider, term in jobs:
        site, url = target(provider, term)
        settings = providers[site]
        page.set_default_timeout(settings["timeout"])
        adapter = PROVIDERS[provider]
        emit("provider", site)
        if provider in AUTOMATIC:
            emit("indexing", provider)
        if adapter.visible:
            emit("log", f"If {provider} needs verification, restore Chrome from the taskbar to complete it.")
        results = adapter.open(page, url, seen, settings["timeout"])
        if not automatic:
            emit("ready")
            if input() == "cancel":
                context.close()
                return
        collection = (ENABLED, query, "") if multiple else (provider, term, site)
        search = index(db, page, provider, site, limit, results, seen, collection, search, settings)
    context.close()
    emit("indexed", len(seen))


def download_directory(base, folder_format, query, site, today):
    # Only separators in the format create subfolders, even for URL queries.
    tokens = {"query": query, "site": site, "date": today}

    def expand(match):
        return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", tokens[match[1]]).rstrip(" .")

    name = re.sub(r"\{(query|site|date)\}", expand, folder_format)
    return base / (base / name).resolve().relative_to(base)


@dataclass(frozen=True)
class Download:
    key: int
    url: str
    directory: Path
    headers: dict
    timeout: int
    host: str
    intervals: dict


def download_thread(inbox, state):
    # Playwright's synchronous API and its event loop belong to this thread.
    with sync_playwright() as playwright:
        client = playwright.request.new_context(storage_state=state)
        mime_types = QMimeDatabase()
        while (task := inbox.get()) is not None:
            job, result = task
            response = client.get(job.url, headers=job.headers, timeout=job.timeout)
            if response.ok:
                body = response.body()
                mime = mime_types.mimeTypeForData(body).name()
                if mime.startswith("image/"):
                    path = job.directory / (f"image-{job.key:06}" + EXTENSIONS[mime])
                    with path.open("xb") as output:
                        output.write(body)
                    event = ("saved", job.key, str(path))
                else:
                    event = ("skipped", job.key, f"Non-image response: {mime}", job.url)
                del body
            else:
                event = ("skipped", job.key, f"HTTP {response.status}", job.url)
            response.dispose()
            result.set_result(event)
        client.dispose()


def next_download(pending, hosts, threads_per_host, busy, deadlines):
    now = monotonic()
    wake = None
    for group, queue in pending.items():
        job = queue[0]
        if hosts[job.host] >= threads_per_host or busy.intersection(job.intervals):
            continue
        ready = max((deadlines.get(k, 0) for k in job.intervals), default=0)
        if ready <= now:
            queue.popleft()
            if not queue:
                del pending[group]
            return job, None
        wake = ready if wake is None else min(wake, ready)
    return None, wake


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
    workers = set()
    started = 0
    with ThreadPoolExecutor(max_workers=threads) as pool, ExitStack() as shutdown:
        while pending or active:
            wake = None
            if len(active) < threads:
                job, wake = next_download(pending, hosts, threads_per_host, busy, deadlines)
                if job is not None:
                    if idle:
                        inbox = idle.pop()
                    else:
                        inbox = SimpleQueue()
                        shutdown.callback(inbox.put, None)
                        workers.add(pool.submit(download_thread, inbox, state))
                    result = Future()
                    active[result] = (job, inbox)
                    hosts[job.host] += 1
                    busy.update(job.intervals)
                    started += 1
                    emit("log", f"Downloading {started}/{len(jobs)}  {job.url}")
                    inbox.put((job, result))
                    continue
            timeout = None if wake is None else max(0, wake - monotonic())
            if not active:
                emit("log", f"Waiting {timeout:.1f} s for the next download interval")
                sleep(timeout)
                continue
            # Wait on the thread lifetimes too, so a failed request surfaces immediately.
            done, _ = wait(workers.union(active), timeout=timeout, return_when=FIRST_COMPLETED)
            for future in done:
                event = future.result()
                job, inbox = active.pop(future)
                idle.append(inbox)
                hosts[job.host] -= 1
                busy.difference_update(job.intervals)
                for key, interval in job.intervals.items():
                    deadlines[key] = monotonic() + interval
                if event[0] == "saved":
                    db.execute("UPDATE images SET saved=? WHERE id=?", (event[2], job.key))
                    db.commit()
                emit(*event)
    for worker in workers:
        worker.result()


def download(playwright, profile, db, search, ids, folder, folder_format, providers, threads, threads_per_host):
    base = Path(folder).resolve()
    today = date.today().isoformat()
    directories = set()
    context = browser_context(playwright, profile, headless=True)
    state = context.storage_state()
    context.close()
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
        directory = download_directory(base, folder_format, image["query"], image["site"], today)
        if directory not in directories:
            emit("log", f"Preparing {directory}")
            directory.mkdir(parents=True, exist_ok=True)
            directories.add(directory)
            emit("directory", str(directory))
        headers = PROVIDERS[image["provider"]].headers(agent, image["source"])
        host = urlsplit(image["url"]).hostname
        wikimedia = host == "wikimedia.org" or host.endswith(".wikimedia.org")
        site = image["site"]
        settings = providers[site]
        intervals = {}
        if settings["download_interval"]:
            intervals[site] = settings["download_interval"] / 1000
        if wikimedia:
            intervals["Wikimedia"] = 10
        jobs.append(Download(key, image["url"], directory, headers, settings["timeout"], host, intervals))
    run_downloads(db, jobs, state, threads, threads_per_host)
    emit("downloaded", os.path.commonpath(directories))


def main():
    job = json.loads(input())
    root = Path(job.pop("root"))
    profile = Path(job.pop("profile"))
    if job["action"] == "browser":
        open_browser(profile, job["url"])
        return
    db = library(root)
    with sync_playwright() as playwright:
        {"visit": visit, "download": download}[job.pop("action")](playwright, profile, db, **job)
    db.close()


if __name__ == "__main__":
    main()
