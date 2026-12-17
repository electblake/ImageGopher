import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

from imagegopher.backend import browser
from imagegopher.provider import BING, DUCK, SCROLLLER
from imagegopher.provider.google import needs_verification, wait_for_verification
from imagegopher.provider.registry import PROVIDERS


class BrowserSessionTests(unittest.TestCase):
    def page(self):
        profile = Path(self.enterContext(TemporaryDirectory()))
        context = self.enterContext(browser.browser_context(profile, headless=True))
        return context.pages[0]

    def test_bing_challenge_on_second_page(self):
        page = self.page()
        events = []
        url = "https://www.bing.com/images/search"

        def render(route):
            if route.request.url == url:
                body = '<div class="dgControl" data-nexturl="/next"></div>'
            else:
                body = '<form id="challenge-form">Verify</form>'
            route.fulfill(content_type="text/html", body=body)

        def emit(*event):
            events.append(event)
            if event[0] == "verification":
                page.evaluate("""setTimeout(() => {
                    document.body.innerHTML = '<div class="dgControl"></div>';
                }, 150)""")

        page.route("**/*", render)
        browser.PageSession(page, emit, interactive=True)
        with patch.object(browser, "minimize_window") as minimize:
            self.assertEqual(list(PROVIDERS[BING].open(page, url, set(), 5000)), [])
            minimize.assert_called_once_with(page.context, page)
        self.assertEqual(events[0], ("verification", browser.browser_pid(page), "www.bing.com"))
        self.assertEqual(events[1:], [("verified",)])

    def test_duck_batch_during_manual_verification(self):
        page = self.page()
        page.route("**/*", lambda route: route.fulfill(
            content_type="text/html", body='<div id="anomaly-modal">Verify</div>'))
        page.route("**/i.js", lambda route: route.fulfill(json={"results": []}))

        def emit(kind, *data):
            if kind == "verification":
                page.evaluate("""async () => {
                    await fetch('/i.js');
                    document.body.replaceChildren();
                }""")

        browser.PageSession(page, emit, interactive=True, minimize=False)
        self.assertEqual(list(PROVIDERS[DUCK].open(page, "https://duckduckgo.com/", set(), 5000)), [])

    def test_google_consent_navigation_resumes_on_grid(self):
        page = self.page()
        page.route("**/*", lambda route: route.fulfill(
            content_type="text/html", body='<div data-docid="1" data-lpage="source">Result</div>'))
        page.goto("https://consent.google.com/")
        self.assertTrue(needs_verification(page))
        page.evaluate("setTimeout(() => location.href = 'https://www.google.com/search', 100)")
        wait_for_verification(page)
        self.assertFalse(needs_verification(page))

    def test_google_results_take_priority_over_remaining_captcha_widget(self):
        page = self.page()
        page.set_content('<div id="recaptcha">Verify</div>')
        self.assertTrue(needs_verification(page))
        page.evaluate("""() => {
            setTimeout(() => document.body.insertAdjacentHTML('beforeend',
                '<div data-docid="1" data-lpage="source">Result</div>'), 100);
            setTimeout(() => document.querySelector('#recaptcha').remove(), 1500);
        }""")
        wait_for_verification(page)
        self.assertTrue(page.locator("#recaptcha").is_visible())

    def test_document_limit_applies_to_next_navigation_only(self):
        page = self.page()
        emit = Mock()
        browser.PageSession(page, emit, interactive=False)

        def render(route):
            if route.request.url.endswith("/limited"):
                route.fulfill(status=429, headers={"Retry-After": "8"}, content_type="text/html",
                              body="<title>Too Many Requests</title>")
            else:
                route.fulfill(content_type="text/html", body="<title>Results</title>")

        page.route("**/*", render)
        with patch.object(browser, "monotonic", return_value=10), patch.object(page, "wait_for_timeout") as wait:
            browser.navigate(page, "https://example.org/limited")
            wait.assert_not_called()
            browser.navigate(page, "https://example.org/next")
            wait.assert_called_once_with(8000)
            browser.navigate(page, "https://example.org/last")
            wait.assert_called_once()

    def test_scrolller_ignores_hidden_verification_markup(self):
        page = self.page()
        page.route("**/*", lambda route: route.fulfill(
            content_type="text/html", body="""<form hidden id="captcha-form"></form>
            <script>setTimeout(() => document.body.innerHTML = 'No results found.', 250)</script>"""))
        emit = Mock()
        with patch.object(browser, "minimize_window"):
            batches = list(PROVIDERS[SCROLLLER].forum_pages(page, "art", {"quote_queries": False}, emit))
        self.assertEqual(batches, [[]])
        emit.assert_not_called()

    def test_manual_wait_only_for_visible_interstitial(self):
        page = Mock(url="https://example.org/search")
        challenge = page.locator.return_value.filter.return_value.first
        emit = Mock()
        browser.PageSession(page, emit, interactive=True, minimize=False)
        challenge.is_visible.return_value = False
        browser.check_challenge(page)
        emit.assert_not_called()
        challenge.is_visible.return_value = True
        with patch.object(browser, "browser_pid", return_value=45):
            browser.check_challenge(page)
        challenge.wait_for.assert_called_once_with(state="hidden", timeout=0)
        self.assertEqual(emit.call_args_list, [call("verification", 45, "example.org"), call("verified")])

    def test_headless_verification_keeps_timeout(self):
        page = Mock(url="https://example.org/search")
        challenge = page.locator.return_value.filter.return_value.first
        challenge.is_visible.return_value = True
        emit = Mock()
        browser.PageSession(page, emit, interactive=False)
        browser.check_challenge(page)
        challenge.wait_for.assert_called_once_with(state="hidden")
        self.assertEqual(emit.call_args.args[0], "log")

    def test_cooldown_is_host_scoped_and_includes_elapsed_time(self):
        page = Mock()
        session = browser.PageSession(page, Mock(), interactive=False)
        url = "https://example.org/search"
        with patch.object(browser, "monotonic", return_value=10) as clock:
            for status, delay in [(429, "10"), (503, "2"), (200, "60")]:
                session.observe(Mock(request=Mock(resource_type="fetch"), status=status, url=url,
                                     headers={"retry-after": delay}))
            clock.return_value = 13
            browser.wait_for_host(page, "https://other.example.org/")
            page.wait_for_timeout.assert_not_called()
            browser.wait_for_host(page, "https://example.org/page/2")
            page.wait_for_timeout.assert_called_once_with(7000)
            clock.return_value = 22
            browser.wait_for_host(page, url)
            page.wait_for_timeout.assert_called_once()
