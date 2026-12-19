"""Chrome sessions, page indexing and downloads through Playwright."""
import os
import subprocess
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from math import ceil
from pathlib import Path
from time import monotonic, time
from urllib.parse import urljoin, urlsplit
from weakref import WeakKeyDictionary

from playwright.sync_api import Error, sync_playwright
from PySide6.QtCore import QMimeDatabase

EXTENSIONS = {f"image/{ext}": "." + ext for ext in
              ("png", "gif", "webp", "avif", "bmp", "tiff", "heic", "heif", "jxl")}
EXTENSIONS.update({"image/jpeg": ".jpg", "image/svg+xml": ".svg"})


def open_browser(profile, url):
    chrome = Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe"
    subprocess.run([str(chrome), f"--user-data-dir={profile}", "--no-first-run",
                    "--no-default-browser-check", "--disable-background-mode", url], check=True)


@contextmanager
def browser_context(profile, *, headless):
    profile = profile.resolve(strict=True)
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            profile, channel="chrome", headless=headless)
        yield context
        context.close()


def page_links(page, url):
    """Resolve links in the rendered document without following them."""
    wait_for_host(page, url)
    page.goto(url, wait_until="load")
    check_challenge(page)
    return anchor_links(page.locator("a[href]"))


def anchor_links(anchors):
    return anchors.evaluate_all("""anchors => {
        const links = new Set();
        for (const anchor of anchors) {
            const href = anchor.getAttribute("href").trim();
            if (!href || href.startsWith("#")) continue;
            if (anchor.protocol === "http:" || anchor.protocol === "https:") {
                links.add(anchor.href);
            }
        }
        return [...links];
    }""")


@contextmanager
def search_page(profile, automatic, needs_window):
    with browser_context(profile, headless=automatic and not needs_window) as context:
        # Opening another tab restores minimized Chrome on Windows.
        page = context.pages[0]
        if automatic and needs_window:
            minimize_window(context, page)
        yield page


def minimize_window(context, page):
    cdp = context.new_cdp_session(page)
    window = cdp.send("Browser.getWindowForTarget")
    cdp.send("Browser.setWindowBounds", {
        "windowId": window["windowId"], "bounds": {"windowState": "minimized"},
    })
    cdp.detach()


def browser_pid(page):
    session = page.context.browser.new_browser_cdp_session()
    processes = session.send("SystemInfo.getProcessInfo")["processInfo"]
    session.detach()
    return next(process["id"] for process in processes if process["type"] == "browser")


def storage_state(profile):
    with browser_context(profile, headless=True) as context:
        return context.storage_state()


def prepare_page(page, settings):
    page.set_default_timeout(settings["timeout"])


def retry_after_seconds(value):
    if value.isdigit():
        return int(value)
    return max(0, ceil(parsedate_to_datetime(value).timestamp() - time()))


def server_delay(response):
    if response.status in (429, 503) and "retry-after" in response.headers:
        return retry_after_seconds(response.headers["retry-after"])


# Only worker-owned pages have an event channel and a known Chrome window mode.
_sessions = WeakKeyDictionary()


class PageSession:
    """Track host cooldowns across providers sharing one worker's Chrome tab."""

    def __init__(self, page, emit, *, interactive, minimize=True):
        self.emit = emit
        self.interactive = interactive
        self.minimize = minimize
        self.deadlines = {}
        _sessions[page] = self
        page.on("response", self.observe)

    def observe(self, response):
        if response.status not in (429, 503) or response.request.resource_type not in ("document", "xhr", "fetch"):
            return
        delay = server_delay(response)
        if delay is not None:
            host = urlsplit(response.url).hostname
            self.deadlines[host] = max(self.deadlines.get(host, 0), monotonic() + delay)
            self.emit("log", f"{host} returned HTTP {response.status}. Retry-After: {delay} seconds.")


def wait_for_host(page, url):
    if page not in _sessions:
        return
    deadlines = _sessions[page].deadlines
    host = urlsplit(url).hostname
    # Chrome can receive another limit while Playwright is waiting.
    while host in deadlines:
        remaining = deadlines.pop(host) - monotonic()
        if remaining > 0:
            page.wait_for_timeout(ceil(remaining * 1000))


CHALLENGE = (
    '#challenge-running, #challenge-stage, #challenge-form, #captcha-form, '
    '#anomaly-modal, .anomaly-modal, h1:text-is("Verify you are human")'
)


def check_challenge(page):
    if page not in _sessions:
        return
    challenge = page.locator(CHALLENGE).filter(visible=True).first
    if not challenge.is_visible():
        return
    session = _sessions[page]
    host = urlsplit(page.url).hostname
    if session.interactive:
        session.emit("verification", browser_pid(page), host)
        challenge.wait_for(state="hidden", timeout=0)
        if session.minimize:
            minimize_window(page.context, page)
        session.emit("verified")
    else:
        session.emit("log", f"{host} is verifying this browser. Enable Chrome verification for manual prompts.")
        challenge.wait_for(state="hidden")
    page.wait_for_load_state("domcontentloaded")


def navigate(page, url):
    wait_for_host(page, url)
    response = page.goto(url, wait_until="domcontentloaded")
    check_challenge(page)
    return response


def load_page(page, url):
    navigate(page, url)
    page.wait_for_load_state("load")


def download_headers(agent, source, *, source_referer):
    headers = {"User-Agent": agent}
    if source_referer:
        headers["Referer"] = urljoin(source, "/")
    return headers


def preview_bytes(img):
    img.scroll_into_view_if_needed()
    img.evaluate("img => img.decode()")
    return img.screenshot(type="jpeg", quality=78)


def scripts(page):
    return page.locator("script:not([src])").evaluate_all(
        "nodes => nodes.map(n => n.textContent).join('\\n')")


def request_bytes(page, url, timeout, *, thumbnail=True, **options):
    wait_for_host(page, url)
    try:
        response = page.request.get(url, fail_on_status_code=True, timeout=timeout, **options)
    except Error as error:
        # With fail_on_status_code, Playwright reports the status on the first line.
        status = error.message.removeprefix("APIRequestContext.get: ").split(maxsplit=1)
        if thumbnail and status[:1] == ["404"]:
            return None
        raise
    body = response.body()
    response.dispose()
    return body


def tiles(page, items):
    page.evaluate("window.scrollTo(0, 0)")
    offset = 0
    while items.count() > offset:
        batch = items.all()
        yield from batch[offset:]
        offset = len(batch)
        wait_for_host(page, page.url)
        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        page.wait_for_timeout(1200)
        check_challenge(page)


def paced_results(page, results, interval):
    for result in results:
        yield result
        if interval:
            page.wait_for_timeout(interval)


def open_results(page, adapter, url, seen, settings):
    prepare_page(page, settings)
    results = adapter.open(page, url, seen, settings["timeout"])
    return paced_results(page, results, settings["index_interval"])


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
                video = job.allow_mp4 and mime == "video/mp4"
                if mime.startswith("image/") or video:
                    prefix = "video" if video else "image"
                    stem = job.names.clean(f"{prefix}-{job.key:06}")
                    extension = ".mp4" if video else EXTENSIONS[mime]
                    path = job.directory / (stem + extension)
                    number = 1
                    while job.resolve_conflicts and path.exists():
                        path = job.directory / f"{stem}.{number}{extension}"
                        number += 1
                    with path.open("xb") as output:
                        output.write(body)
                    event = ("saved", job.key, str(path))
                else:
                    event = ("skipped", job.key, f"Non-image response: {mime}", job.url)
                del body
            else:
                event = ("skipped", job.key, f"HTTP {response.status}", job.url)
            delay = server_delay(response)
            cooldown = (urlsplit(response.url).hostname, delay) if delay is not None else None
            response.dispose()
            result.set_result((event, cooldown))
        client.dispose()
