import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox

from imagegopher.app import Window
from imagegopher.backend import browser
from imagegopher.backend.gallery_dl import check_links
from imagegopher.provider import IMAGEFAP, SITES, VIPER
from imagegopher.provider.registry import PROVIDERS
from imagegopher.worker import scan_links, search_forums


class ImageFapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_page_size_persists_in_provider_settings(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("imagegopher.app.ROOT", root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=root))
        site = "www.imagefap.com"
        window = Window()
        window.add_site(site)
        window.edit_provider(site)
        sizes = window.provider_tabs[site].findChild(QComboBox)
        self.assertEqual([sizes.itemText(i) for i in range(sizes.count())], ["10", "25", "50", "100", "150"])
        self.assertEqual(sizes.currentText(), "150")
        sizes.setCurrentText("50")
        window.settings.sync()
        window.close()
        reopened = Window()
        self.addCleanup(reopened.close)
        reopened.edit_provider(site)
        self.assertEqual(reopened.provider_tabs[site].findChild(QComboBox).currentText(), "50")
        self.assertEqual(reopened.provider_settings(site)["perpage"], 50)

    def test_combined_search_stops_on_first_unmatched_page(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        tab = window.forums
        window.tabs.setCurrentWidget(tab)
        for host in ("www.imagefap.com", "viper.to"):
            window.add_site(host)
            window.added_sites[host].jobs["Forums"].setCheckState(Qt.Checked)
        self.assertNotIn("www.imagefap.com", window.selected_hosts())
        window.settings.setValue("providers/www.imagefap.com/perpage", 10)
        window.settings.setValue("providers/www.imagefap.com/index_interval", 0)
        query = "A & B"
        tab.query.setText(f'"{query}"')
        tab.excluded_words.clear()
        tab.filter_titles.setChecked(False)
        pages = []

        def render(route):
            params = parse_qs(urlsplit(route.request.url).query, keep_blank_values=True)
            pages.append(params)
            number = int(params["page"][0])
            title = "a &amp; b pictures" if number == 1 else "Other"
            route.fulfill(content_type="text/html", body=f"""
                <select name="perpage"><option>10</option></select>
                <div class="gallerylist">
                  <a class="gal_title expp" href="/gallery.php?gid={number}"><b>{title}</b></a>
                  <a class="gal_title" href="/profile/user">A &amp; B</a>
                  <a href="/photo/123">Photo</a>
                  <a class="gal_title" href="/gallery.php?gid={number+1}">Other</a>
                </div>
                <a class="link3" href="?search=%22A+%26+B%22&amp;page={number+1}&amp;perpage=10">:: next ::</a>""")

        thread = ("https://viper.to/threads/123", "A & B thread")
        with browser.browser_context(window.profiles.profile, headless=True) as context:
            context.route(SITES[IMAGEFAP] + "gallery.php*", render)
            window.refresh_session()
            with (patch.object(window.discovery, "start_worker") as start,
                  patch.object(browser, "browser_context") as session,
                  patch.object(PROVIDERS[VIPER], "forum_pages", return_value=[[thread]])):
                session.return_value.__enter__.return_value = context
                tab.search.click()
                for name in (IMAGEFAP, VIPER):
                    job = start.call_args.args[1].copy()
                    job.pop("action")
                    self.assertEqual(list(job["providers"]), [name])
                    with patch("imagegopher.worker.emit") as emit:
                        search_forums(**job)
                    process = Mock()
                    process.canReadLine.side_effect = [True] * emit.call_count + [False]
                    process.readLine.side_effect = [json.dumps(event.args).encode() for event in emit.call_args_list]
                    window.discovery.events(process)
                    window.discovery.worker_finished(0)
        self.assertEqual([params["page"] for params in pages], [["1"], ["2"]])
        self.assertEqual(pages[0], {"type": ["1"], "userid": [""], "gen": ["0"], "search": ['"A & B"'],
                                    "page": ["1"], "perpage": ["10"]})
        self.assertEqual(pages[1]["search"], ['"A & B"'])
        galleries = [SITES[IMAGEFAP] + f"gallery.php?gid={n}" for n in (1, 2, 3)]
        self.assertEqual(tab.selected(), [*galleries, thread[0]])
        self.assertEqual(check_links(galleries), galleries)
        tab.filter_titles.click()
        tab.send.click()
        self.assertEqual(window.links.inputs, [galleries[0], thread[0]])
        self.assertEqual(window.db.execute("SELECT count(*) FROM scans").fetchone()[0], 1)

    def test_gallery_dl_queues_galleries_from_an_organizer(self):
        with patch("gallery_dl.extractor.imagefap.ImagefapFolderExtractor.galleries",
                   return_value=[("123", "Gallery", "Folder")]):
            self.assertEqual(scan_links(Path(), [SITES[IMAGEFAP] + "organizer/456"], {}),
                             [SITES[IMAGEFAP] + "gallery/123"])
