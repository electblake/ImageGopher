import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtWidgets import QApplication, QComboBox

from imagegopher.app import Window
from imagegopher.backend import browser
from imagegopher.links import ForumsTab
from imagegopher.provider import FAMOUSBOARD, SITES, VIPER
from imagegopher.provider.registry import PROVIDERS
from imagegopher.worker import search_forums


class ForumTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_search_submits_form_and_follows_session_pager(self):
        self.check_search_without_challenge(VIPER)

    def test_famousboard_session_without_challenge(self):
        self.check_search_without_challenge(FAMOUSBOARD)

    def check_search_without_challenge(self, provider):
        site = SITES[provider]
        root = Path(self.enterContext(TemporaryDirectory()))
        context = self.enterContext(browser.browser_context(root, headless=True))
        submitted = []
        pages = {
            "search.php": """
                <form id="searchform" method="post" action="search.php?do=process">
                <input type="hidden" name="token" value="session">
                <input type="checkbox" name="type[]" value="3" checked>
                <label><input type="checkbox" name="type[]" value="1">Posts</label>
                <input id="keyword" name="query">
                <select name="titleonly"><option>All</option><option value="1">Search Titles Only</option></select>
                <input type="submit" name="dosearch" value="Search Now"></form>""",
            "search.php?do=process": '<meta http-equiv="refresh" content="0;url=search.php?searchid=712">',
            "search.php?searchid=712": """
                <h3 class="searchtitle"><a id="thread_title_1" href="threads/1-A?s=private">A</a></h3>
                <div class="pagination"><a rel="next" href="threads/1-A/page2">Next thread page</a></div>
                <div class="pagination"><a rel="next" href="search.php?searchid=712&page=2">Next</a></div>""",
            "search.php?searchid=712&page=2": """
                <h3 class="searchtitle"><a id="thread_title_1" href="threads/1-A">A</a></h3>
                <h3 class="searchtitle"><a id="thread_title_2" href="threads/2-B?highlight=B">B</a></h3>""",
        }

        def render(route):
            if route.request.method == "POST":
                submitted.append(parse_qs(route.request.post_data))
            route.fulfill(content_type="text/html", body=pages[route.request.url.removeprefix(site)])

        context.route(site + "search.php*", render)
        emit = Mock()
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        settings = window.provider_settings(urlsplit(site).hostname)
        pages = list(PROVIDERS[provider].forum_pages(context.pages[0], "Christina Hendricks", settings, emit))
        emit.assert_not_called()
        keyword = "Christina Hendricks" if provider == FAMOUSBOARD else '"Christina Hendricks"'
        self.assertEqual(submitted, [{"token": ["session"], "type[]": ["1"], "query": [keyword],
                                      "titleonly": ["1"], "dosearch": ["Search Now"]}])
        self.assertEqual(len(pages), 2)
        self.assertEqual(pages[1], [[site + "threads/1-A", "A"], [site + "threads/2-B", "B"]])

    def test_famousboard_waits_for_user_submission_in_same_page(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        context = self.enterContext(browser.browser_context(root, headless=True))
        page = context.pages[0]
        submitted = []

        def render(route):
            if route.request.method == "POST":
                submitted.append(parse_qs(route.request.post_data))
                route.fulfill(content_type="text/html", body='<meta http-equiv="refresh" content="0;url=?searchid=42">')
            elif "searchid=" in route.request.url:
                route.fulfill(content_type="text/html", body="""
                    <h3 class="searchtitle"><a id="thread_title_221" href="/threads/221-Keira-Knightley">
                    Keira Knightley</a></h3>""")
            else:
                route.fulfill(content_type="text/html", body="""
                    <form id="searchform" method="post" action="?do=process">
                    <label><input type="checkbox" name="type[]" value="1">Posts</label>
                    <input id="keyword" name="query">
                    <select name="titleonly"><option value="1">Search Titles Only</option></select>
                    <div style="height:1500px"></div>
                    <div class="g-recaptcha">Human Verification</div>
                    <button name="dosearch">Search Now</button></form>""")

        context.route("https://www.famousboard.com/search.php*", render)

        def user_action(event, *args):
            if event == "forum_verification":
                self.assertEqual(submitted, [])
                self.assertTrue(page.locator(".g-recaptcha").evaluate("el => el.getBoundingClientRect().bottom < innerHeight"))
                page.get_by_role("button", name="Search Now").click()

        emit = Mock(side_effect=user_action)
        self.assertTrue(PROVIDERS[FAMOUSBOARD].visible)
        with (patch.object(browser, "browser_pid", return_value=456),
              patch.object(browser, "minimize_window") as minimize):
            threads, = PROVIDERS[FAMOUSBOARD].forum_pages(page, "Keira Knightley", {"quote_queries": True}, emit)
        minimize.assert_called_once_with(context, page)
        self.assertEqual(emit.call_args_list, [call("forum_verification", 456), call("forum_submitted")])
        self.assertEqual(submitted, [{"type[]": ["1"], "query": ['"Keira Knightley"'], "titleonly": ["1"]}])
        self.assertEqual(threads, [["https://www.famousboard.com/threads/221-Keira-Knightley", "Keira Knightley"]])

    def test_one_query_searches_all_enabled_forums_and_combines_history(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        tab = window.forums
        window.tabs.setCurrentWidget(tab)
        self.assertIsNone(tab.findChild(QComboBox))
        (window.profiles.profile / "Local State").touch()
        window.added_sites["kagi.com"].jobs["Search"].setCheckState(Qt.Checked)
        tab.query.setText("Keira Knightley")
        self.assertFalse(tab.search.isEnabled())
        for host in ("viper.to", "www.famousboard.com"):
            window.add_site(host)
            window.added_sites[host].jobs["Forums"].setCheckState(Qt.Checked)
        window.settings.setValue("providers/viper.to/timeout", 30000)
        window.settings.setValue("providers/www.famousboard.com/timeout", 45000)
        first = ("https://viper.to/threads/1", "Keira Knightley")
        second = ("https://www.famousboard.com/threads/2", "Keira Knightley")
        with patch.object(window.discovery, "start_worker") as start:
            tab.search.click()
            for name, timeout, results in [(VIPER, 30000, [first]), (FAMOUSBOARD, 45000, [first, second])]:
                job = start.call_args.args[1].copy()
                self.assertEqual(job.pop("action"), "search_forums")
                self.assertEqual(list(job["providers"]), [name])
                with (patch.object(browser, "search_page") as session,
                      patch.object(PROVIDERS[name], "forum_pages", return_value=[results]) as search,
                      patch("imagegopher.worker.emit") as emit):
                    search_forums(**job)
                    page = session.return_value.__enter__.return_value
                    page.set_default_timeout.assert_called_once_with(timeout)
                    search.assert_called_once_with(page, "Keira Knightley", job["providers"][name], emit)
                process = Mock()
                process.canReadLine.side_effect = [True] * emit.call_count + [False]
                process.readLine.side_effect = [json.dumps(event.args).encode() for event in emit.call_args_list]
                window.discovery.events(process)
                window.discovery.worker_finished(0)
            self.assertEqual(start.call_count, 2)
        self.assertEqual(tab.selected(), [first[0], second[0]])
        scan, = window.db.execute("SELECT * FROM scans").fetchall()
        self.assertEqual(json.loads(scan["inputs"]), ["viper.to", "www.famousboard.com"])
        tab.query.clear()
        window.load_scan(scan["id"])
        tab.send.click()
        self.assertEqual(window.links.inputs, [first[0], second[0]])
        window.added_sites["viper.to"].jobs["Forums"].setCheckState(Qt.Unchecked)
        with patch.object(window, "start") as start:
            tab.search.click()
            self.assertEqual(list(start.call_args.kwargs["providers"]), [FAMOUSBOARD])
        window.remove_site("www.famousboard.com")
        self.assertFalse(tab.search.isEnabled())

    def test_browser_prompts(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        for start, end, instruction in (("scrolller_verification", "scrolller_verified", "Scrolller"),
                                        ("reddit_login", "verified", "Sign in to Reddit")):
            with self.subTest(start=start):
                process = Mock()
                process.canReadLine.side_effect = [True, False, True, False]
                process.readLine.side_effect = [json.dumps([start, 456]).encode(), json.dumps([end]).encode()]
                with patch("imagegopher.app.foreground_chrome") as foreground:
                    window.discovery.events(process)
                    foreground.assert_not_called()
                    self.assertTrue(window.verification.isVisible())
                    self.assertIn(instruction, window.verification.instruction.text())
                    window.verification.show_chrome.click()
                    foreground.assert_called_once_with(456)
                window.discovery.events(process)
                self.assertFalse(window.verification.isVisible())

    def test_famousboard_prompt(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        process = Mock()
        process.canReadLine.side_effect = [True, False, True, False]
        process.readLine.side_effect = [b'["forum_verification", 456]', b'["forum_submitted"]']
        with patch("imagegopher.app.foreground_chrome") as foreground:
            window.discovery.events(process)
            foreground.assert_not_called()
            self.assertTrue(window.verification.isVisible())
            self.assertIn("Search Now", window.verification.instruction.text())
            window.verification.show_chrome.click()
            foreground.assert_called_once_with(456)
        window.discovery.events(process)
        self.assertFalse(window.verification.isVisible())

    def test_invert_hosts_and_visible_forum_results(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "settings.ini"
        tab = ForumsTab(QSettings(str(path), QSettings.IniFormat))
        self.addCleanup(tab.close)
        tab.query.setText("Sandra")
        tab.show_results([("https://example.org/1", "Sandra"), ("https://example.org/2", "Sam"),
                          ("https://example.net/3", "Sandra")])
        tab.host_filters["example.net"].click()
        tab.results.invert_selection.click()
        self.assertFalse(tab.send.isEnabled())
        tab.host_bar.invert_selection.click()
        self.assertEqual(tab.selected(), ["https://example.net/3"])
        self.assertEqual(tab.summary.text(), "1 checked - 1 of 3 results")
        tab.host_bar.invert_selection.click()
        tab.filter_titles.click()
        self.assertEqual(tab.selected(), ["https://example.org/2"])
        tab.results.invert_selection.click()
        self.assertEqual(tab.selected(), ["https://example.org/1"])

    def test_shared_bulk_actions_are_scoped_to_hosts_and_visible_results(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        urls = ["https://example.org/1", "https://example.net/2"]
        for tab in (window.links, window.forums):
            for group in (tab.host_bar, tab.results):
                controls = (group.select_all, group.select_none, group.invert_selection)
                self.assertEqual([b.text() for b in controls], ["Select All", "Select None", "Invert Selection"])
                for button in controls:
                    button.click()
                    self.assertEqual(group.selection_count.text(), "(0/0)")
            if tab is window.links:
                tab.show_scanned(urls)
            else:
                tab.show_results([(url, "Photo") for url in urls])
            for group in (tab.host_bar, tab.results):
                group.select_none.click()
                self.assertEqual(tab.selected(), [])
                group.invert_selection.click()
                self.assertEqual(tab.selected(), urls)
                group.invert_selection.click()
                self.assertEqual(tab.selected(), [])
                group.select_all.click()
                self.assertEqual(tab.selected(), urls)
                if group is tab.host_bar:
                    group.boxes["example.org"].click()
                else:
                    group.item(0, 0).setCheckState(Qt.Unchecked)
                self.assertEqual(tab.selected(), urls[1:])
                group.invert_selection.click()
                self.assertEqual(tab.selected(), urls[:1])
                self.assertEqual(group.selection_count.text(), "(1/2)")
                group.select_all.click()
        self.assertEqual(window.links.selected(), urls)

    def test_bulk_result_selection_preserves_filtered_forum_rows(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "settings.ini"
        tab = ForumsTab(QSettings(str(path), QSettings.IniFormat))
        self.addCleanup(tab.close)
        tab.query.setText("Sandra")
        tab.show_results([("https://example.org/1", "Sandra"), ("https://example.com/2", "Sam"),
                          ("https://example.net/3", "Sandra"), ("https://example.org/4", "Sandra fake")])
        tab.host_filters["example.net"].click()
        tab.results.select_none.click()
        self.assertFalse(tab.send.isEnabled())
        self.assertEqual(tab.summary.text(), "0 checked - 1 of 4 results")
        tab.filter_titles.click()
        self.assertEqual(tab.selected(), ["https://example.com/2"])
        tab.results.select_none.click()
        tab.filter_titles.click()
        tab.results.select_all.click()
        self.assertTrue(tab.send.isEnabled())
        tab.host_bar.select_all.click()
        tab.filter_titles.click()
        tab.excluded_words.clear()
        self.assertEqual(tab.selected(), ["https://example.org/1", "https://example.net/3", "https://example.org/4"])

    def test_host_filters_combine_with_titles_and_incoming_results(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "settings.ini"
        tab = ForumsTab(QSettings(str(path), QSettings.IniFormat))
        self.addCleanup(tab.close)
        tab.query.setText("Sandra")
        tab.show_results([("https://www.example.org/1", "Sandra"), ("https://example.com/2", "Sam")])
        tab.results.item(0, 0).setCheckState(Qt.Unchecked)
        tab.host_filters["example.org"].click()
        self.assertFalse(tab.send.isEnabled())
        tab.append_results([("https://example.org/3", "Sandra"), ("https://example.net/4", "Sandra"),
                            ("https://example.net/5", "Sandra fake")])
        self.assertEqual(tab.host_filters["example.org"].text(), "example.org (2)")
        self.assertEqual(tab.host_bar.selection_count.text(), "(2/3)")
        self.assertEqual(tab.results.selection_count.text(), "(1/1)")
        self.assertEqual(tab.summary.text(), "1 checked - 1 of 5 results")
        tab.filter_titles.click()
        self.assertEqual(tab.results.selection_count.text(), "(2/2)")
        sent = []
        tab.send_requested.connect(sent.extend)
        tab.send.click()
        self.assertEqual(sent, ["https://example.com/2", "https://example.net/4"])
        tab.host_bar.select_none.click()
        self.assertFalse(tab.send.isEnabled())
        self.assertEqual(tab.summary.text(), "0 checked - 0 of 5 results")
        self.assertEqual(tab.results.selection_count.text(), "(0/0)")
        tab.host_bar.select_all.click()
        self.assertEqual(tab.host_bar.selection_count.text(), "(3/3)")
        self.assertEqual(tab.results.selection_count.text(), "(3/4)")
        self.assertTrue(tab.send.isEnabled())
        self.assertEqual(tab.selected(), ["https://example.com/2", "https://example.org/3", "https://example.net/4"])
        tab.query.clear()
        self.assertTrue(tab.host_bar.isHidden())
        self.assertEqual(tab.host_filters, {})

    def test_title_exclusions_match_partial_titles_as_typed(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "settings.ini"
        tab = ForumsTab(QSettings(str(path), QSettings.IniFormat))
        self.addCleanup(tab.close)
        tab.query.setText("Elisabeth Moss")
        tab.show_results([("0", "Elisabeth Moss"), ("1", "Nails - Elisabeth Moss")])
        self.assertEqual(tab.selected(), ["0", "1"])
        tab.excluded_words.insert(";nail")
        self.assertEqual(tab.selected(), ["0"])
        tab.excluded_words.insert(";")
        tab.append_results([("2", "Elisabeth Moss NAILS")])
        self.assertEqual(tab.summary.text(), "1 checked - 1 of 3 results")
        tab.excluded_words.clear()
        self.assertEqual(tab.selected(), ["0", "1", "2"])

    def test_title_exclusions_apply_and_persist_on_edit(self):
        directory = self.enterContext(TemporaryDirectory())
        path = str(Path(directory) / "settings.ini")
        settings = QSettings(path, QSettings.IniFormat)
        tab = ForumsTab(settings)
        self.addCleanup(tab.close)
        tab.query.setText("Sandra")
        titles = ["Sandra", "Sandra (FAKE)", "Sandra&Sam", "Sandra and Sam",
                  "Sandra tribute", "Sandra + others", "Sam"]
        entries = [(str(i), title) for i, title in enumerate(titles)]
        tab.show_results(entries)
        self.assertEqual(tab.selected(), ["0"])
        tab.excluded_words.setText(" sam ; ; tribute;")
        self.assertEqual(tab.selected(), ["0", "1", "5"])
        tab.append_results([("7", "Sandra fake")])
        self.assertEqual(tab.selected(), ["0", "1", "5", "7"])
        tab.filter_titles.click()
        self.assertEqual(tab.selected(), ["0", "1", "5", "7"])
        settings.sync()
        restored = ForumsTab(QSettings(path, QSettings.IniFormat))
        self.assertEqual(restored.excluded_words.text(), " sam ; ; tribute;")
        restored.show_results(entries)
        self.assertEqual(restored.selected(), ["0", "1", "5"])
        tab.excluded_words.clear()
        self.assertEqual(tab.selected(), list("01234567"))
        settings.sync()
        cleared = ForumsTab(QSettings(path, QSettings.IniFormat))
        self.assertEqual(cleared.excluded_words.text(), "")

    def test_send_sets_query_only_for_a_new_links_collection(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        tab = window.forums
        tab.query.setText("Spring")
        tab.show_results([("https://example.org/first", "Spring")])
        self.assertEqual(window.links.query.text(), "")
        tab.send.click()
        self.assertEqual(window.links.query.text(), "Spring")
        tab.query.setText("Summer")
        tab.show_results([("https://example.org/second", "Summer")])
        tab.send.click()
        self.assertEqual(window.links.inputs, ["https://example.org/first", "https://example.org/second"])
        self.assertEqual(window.links.query.text(), "Spring")
        self.assertEqual(tab.query.text(), "Summer")

    def test_forum_filter_selection_history_and_shared_query(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        tab = window.forums
        window.tabs.setCurrentWidget(tab)
        window.add_site("viper.to")
        (window.profiles.profile / "Local State").touch()
        window.query.setText('"Keira Knightley"')
        self.assertFalse(tab.search.isEnabled())
        window.added_sites["viper.to"].jobs["Forums"].setCheckState(Qt.Checked)
        with patch.object(window.discovery, "start_worker") as start:
            tab.search.click()
            self.assertEqual(start.call_args.args[1]["query"], "Keira Knightley")
            self.assertEqual(list(start.call_args.args[1]["providers"]), [VIPER])
        urls = [f"https://www.viper.to/threads/{i}" for i in range(3)]
        threads = list(zip(urls, ["KEIRA KNIGHTLEY", "Other", "New Keira Knightley photos"]))
        process = Mock()
        process.canReadLine.side_effect = [True, False]
        process.readLine.return_value = json.dumps(["forums", threads]).encode()
        window.discovery.events(process)
        window.discovery.worker_finished(0)
        self.assertEqual(tab.selected(), [urls[0], urls[2]])
        tab.filter_titles.click()
        self.assertEqual(tab.selected(), urls)
        tab.filter_titles.click()
        self.assertEqual([tab.results.horizontalHeaderItem(i).text() for i in range(tab.results.columnCount())],
                         ["", "Host", "Title", "Open"])
        self.assertEqual(tab.results.item(2, 1).text(), "viper.to")
        self.assertEqual(tab.results.item(2, 3).text(), "Open")
        with patch("imagegopher.links.QDesktopServices") as desktop:
            tab.results.cellClicked.emit(2, 3)
            desktop.openUrl.assert_called_once_with(QUrl(urls[2]))
        self.assertEqual(tab.results.item(0, 2).text(), "KEIRA KNIGHTLEY")
        self.assertEqual(tab.results.item(0, 0).checkState(), Qt.Checked)
        tab.results.item(0, 0).setCheckState(Qt.Unchecked)
        tab.filter_titles.click()
        self.assertEqual(tab.selected(), urls[1:])
        tab.filter_titles.click()
        tab.results.item(2, 0).setCheckState(Qt.Unchecked)
        self.assertFalse(tab.send.isEnabled())
        tab.results.item(2, 0).setCheckState(Qt.Checked)
        self.assertTrue(tab.send.isEnabled())
        window.links.input.setPlainText("https://example.org/")
        tab.send.click()
        self.assertIs(window.tabs.currentWidget(), window.links)
        self.assertEqual(window.links.inputs, ["https://example.org/", urls[2]])
        window.links.query.setText("Another")
        self.assertEqual(tab.query.text(), "Another")
        self.assertFalse(tab.send.isEnabled())
        window.tabs.setCurrentWidget(tab)
        window.load_scan(window.db.execute("SELECT id FROM scans").fetchone()[0])
        self.assertEqual(tab.selected(), [urls[0], urls[2]])
        self.assertEqual(window.links.query.text(), "Another")
