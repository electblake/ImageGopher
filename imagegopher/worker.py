"""One process per browser visit or download batch."""
import json
import os
import re
import subprocess
import sys
from datetime import date
from importlib.metadata import version
from time import monotonic, sleep
from urllib.parse import urljoin, urlsplit
from pathlib import Path

from playwright.sync_api import sync_playwright

from .library import AUTOMATIC, DUCK, ENABLED, FLICKR, GOOGLE, KAGI, WEB, library, session, target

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
            preview.scroll_into_view_if_needed()
            preview.evaluate("img => img.decode()")
            yield metadata, preview.screenshot(type="jpeg", quality=78)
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


def tiles(page, selector):
    items = page.locator(selector)
    items.first.wait_for(state="visible", timeout=120000)
    page.evaluate("window.scrollTo(0, 0)")
    offset = 0
    while items.count() > offset:
        batch = items.all()
        yield from batch[offset:]
        offset = len(batch)
        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        page.wait_for_timeout(1200)


def dom_results(page, adapter):
    for item in tiles(page, adapter.selector):
        preview = adapter.preview(item)
        preview.scroll_into_view_if_needed()
        preview.evaluate("img => img.decode()")
        yield item.evaluate(adapter.metadata), preview.screenshot(type="jpeg", quality=78)


def scripts(page):
    return page.locator("script:not([src])").evaluate_all(
        "nodes => nodes.map(n => n.textContent).join('\\n')")


def google_results(page):
    selector = "[data-docid][data-lpage]:visible"
    pattern = r'"([\w-]+)",\["https?[^"]+",\d+,\d+\],(\["https?[^"]+",\d+,\d+\])'
    # The initial grid is embedded in scripts. Scrolling delivers more records via /search.
    batches = []
    decoder = json.JSONDecoder()

    def capture(response):
        if urlsplit(response.url).path == "/search" and response.request.resource_type in ("xhr", "fetch"):
            batches.append(response)

    page.on("response", capture)
    originals = dict(re.findall(pattern, scripts(page)))
    for tile in tiles(page, selector):
        while batches:
            # Each appended tile's metadata is a JSON array encoded as a string.
            body = batches.pop(0).text()
            for match in re.finditer(r'"\[0,\\"[\w-]+\\",\[\\"https?://', body):
                record, _ = decoder.raw_decode(body, match.start())
                originals.update(re.findall(pattern, record))
        key = tile.get_attribute("data-docid")
        url, height, width = json.loads(originals[key])
        img = tile.locator("img").first
        img.scroll_into_view_if_needed()
        img.evaluate("img => img.decode()")
        source = tile.get_attribute("data-lpage")
        yield (url, source, img.get_attribute("alt"), width, height), img.screenshot(type="jpeg")


def flickr_results(page):
    photos = page.locator(".photo-list-photo-view:has(a.overlay)")
    photos.first.wait_for()
    sizes = {}
    for record in re.findall(r'\{"displayUrl":"[^"]+","width":\d+,"height":\d+,"url":"[^"]+"\}', scripts(page)):
        size = json.loads(record)
        key = size["url"].split("/")[-1].split("_")[0]
        if key not in sizes or size["width"] > sizes[key]["width"]:
            sizes[key] = size
    for photo in photos.all():
        link = photo.locator("a.overlay")
        source = link.evaluate("a => a.href")
        size = sizes[urlsplit(source).path.rstrip("/").split("/")[-1]]
        metadata = (urljoin(page.url, size["url"]), source, link.get_attribute("aria-label"),
                    size["width"], size["height"])
        img = photo.locator(".photo-list-photo-container > img")
        img.scroll_into_view_if_needed()
        img.evaluate("img => img.decode()")
        yield metadata, img.screenshot(type="jpeg")


def duck_results(page, responses):
    page.wait_for_timeout(250)
    for response in responses:
        for result in response.json()["results"]:
            thumb = page.request.get(result["thumbnail"], fail_on_status_code=True)
            yield (result["image"], result["url"], result["title"],
                   result["width"], result["height"]), thumb.body()
            thumb.dispose()
        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        page.wait_for_timeout(1200)


def emit(*values):
    print(json.dumps(values), flush=True)


def index(db, page, provider, site, limit, responses, seen, collection, search):
    before = len(seen)
    results = {
        KAGI: lambda: kagi_results(page, seen),
        WEB: lambda: dom_results(page, WebPage),
        GOOGLE: lambda: google_results(page),
        FLICKR: lambda: flickr_results(page),
        DUCK: lambda: duck_results(page, responses),
    }[provider]()
    for metadata, thumbnail in results:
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


def open_browser(root):
    chrome = Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe"
    profile = session(root).parent
    subprocess.run([str(chrome), f"--user-data-dir={profile}", "--no-first-run",
                    "--no-default-browser-check", "--disable-background-mode", "about:blank"], check=True)


def browser_context(playwright, root, *, headless):
    profile = session(root).resolve(strict=True).parent
    return playwright.chromium.launch_persistent_context(
        profile, channel="chrome", headless=headless)


def open_results(page, provider, site, url, automatic):
    responses = []
    if provider == DUCK:
        def capture(response):
            parsed = urlsplit(response.url)
            if parsed.hostname == site and parsed.path == "/i.js" and response.status == 200:
                responses.append(response)
        page.on("response", capture)
    emit("provider", site)
    page.goto(url, wait_until="domcontentloaded", timeout=120000)
    if automatic:
        if provider in AUTOMATIC:
            emit("indexing", provider)
        page.wait_for_load_state("load")
    else:
        emit("ready")
        if input() == "cancel":
            return None
    return responses


def visit(playwright, root, db, jobs, query, limit):
    multiple = len(jobs) > 1
    automatic = multiple or jobs[0][0] in AUTOMATIC
    context = browser_context(playwright, root, headless=automatic)
    seen = set()
    search = None
    for position, (provider, term) in enumerate(jobs):
        site, url = target(provider, term)
        page = context.pages[0] if position == 0 else context.new_page()
        responses = open_results(page, provider, site, url, automatic)
        if responses is None:
            context.close()
            return
        collection = (ENABLED, query, "") if multiple else (provider, term, site)
        search = index(db, page, provider, site, limit, responses, seen, collection, search)
        if position:
            page.close()
    context.close()
    emit("indexed", len(seen))


def download_directory(base, folder_format, query, site, today):
    # Only separators in the format create subfolders, even for URL queries.
    tokens = {"query": query, "site": site, "date": today}

    def expand(match):
        return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", tokens[match[1]]).rstrip(" .")

    name = re.sub(r"\{(query|site|date)\}", expand, folder_format)
    return base / (base / name).resolve().relative_to(base)


def download(playwright, root, db, search, ids, folder, folder_format):
    base = Path(folder).resolve()
    today = date.today().isoformat()
    directories = set()
    context = browser_context(playwright, root, headless=True)
    client = context.request
    agent = f"ImageGopher/{version('imagegopher')} (desktop image downloader)"
    next_wikimedia = 0
    for position, key in enumerate(ids, 1):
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
        headers = {"User-Agent": agent}
        if image["provider"] == KAGI:
            headers["Referer"] = urljoin(image["source"], "/")
        host = urlsplit(image["url"]).hostname
        wikimedia = host == "wikimedia.org" or host.endswith(".wikimedia.org")
        if wikimedia and next_wikimedia > monotonic():
            emit("log", "Waiting between Wikimedia downloads…")
            sleep(max(0, next_wikimedia - monotonic()))
        emit("log", f"Downloading {position}/{len(ids)}  {image['url']}")
        response = client.get(image["url"], headers=headers, timeout=120000)
        if wikimedia:
            next_wikimedia = monotonic() + 10
        if not response.ok:
            emit("skipped", key, response.status, image["url"])
            response.dispose()
            continue
        mime = response.headers["content-type"].partition(";")[0].lower()
        path = directory / (f"image-{key:06}" + EXTENSIONS[mime])
        body = response.body()
        response.dispose()
        with path.open("xb") as output:
            output.write(body)
        db.execute("UPDATE images SET saved=? WHERE id=?", (str(path), key))
        db.commit()
        emit("saved", key, str(path))
    context.close()
    emit("downloaded", os.path.commonpath(directories))


def main():
    job = json.loads(input())
    root = Path(job.pop("root"))
    if job["action"] == "browser":
        open_browser(root)
        return
    db = library(root)
    with sync_playwright() as playwright:
        {"visit": visit, "download": download}[job.pop("action")](playwright, root, db, **job)
    db.close()


if __name__ == "__main__":
    main()
