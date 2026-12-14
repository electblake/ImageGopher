import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import sync_playwright
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from imagegopher.app import Window
from imagegopher.provider.web import WebPage


class ThumbnailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("imagegopher.app.ROOT", root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=root))
        self.window = Window()
        self.addCleanup(self.window.close)
        self.grid = self.window.grid
        self.window.show()

    def test_only_links(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome")
            page = browser.new_page()
            page.set_content("""
                <img src="a">
                <a href="/full"><span><img src="b"></span></a>
                <a><img src="c"></a>
            """)
            linked = [img.evaluate(WebPage.metadata)[-1] for img in page.locator("img").all()]
            browser.close()
        self.assertEqual(linked, [False, True, False])
        self.window.web_mode = True
        db = self.window.db
        db.execute("INSERT INTO searches (id, provider) VALUES (1, 'Web page')")
        db.executemany("""
            INSERT INTO images (search_id, url, source, width, height, preview, linked)
            VALUES (1, ?, 'https://example.org/', 500, 500, X'', ?)""",
            [(f"https://example.org/{i}", flag) for i, flag in enumerate(linked)])
        self.window.history.addItem("example", 1)
        self.window.history.setCurrentIndex(0)
        self.window.load_history.click()
        self.grid.selectAll()
        self.window.only_links.click()
        self.assertEqual(self.grid.selectedItems(), [self.grid.item(1)])
        self.assertTrue(self.window.all_selected)
        self.window.load_search(0)
        self.assertEqual([self.grid.item(i).isHidden() for i in range(3)], [True, False, True])
        self.window.only_links.click()
        self.assertFalse(any(self.grid.item(i).isHidden() for i in range(3)))

    def test_selection_and_saved_state(self):
        self.window.add_image(dict(id=1, url="https://example.org/a", source="", title="",
                                   preview=b"", width=500, height=500, linked=False, saved=None))
        item = self.grid.item(0)
        label = item.text()
        self.app.processEvents()

        def render():
            return self.grid.viewport().grab(self.grid.visualItemRect(item)).toImage()

        original = render()
        item.setSelected(True)
        selected = render()
        scale = selected.devicePixelRatio()
        self.assertEqual(selected.pixelColor(selected.width() // 2, round(2 * scale)).name(), "#0054b4")

        def badge_color(right, top):
            return selected.pixelColor(selected.width() - round(right * scale), round(top * scale)).name()

        self.assertEqual(badge_color(16, 10), "#0054b4")
        self.assertEqual(badge_color(15, 16), "#ffffff")
        self.assertEqual(item.text(), label)
        item.setSelected(False)
        self.assertEqual(render(), original)
        item.setSelected(True)
        self.window.mark_saved(item, "saved.jpg")
        self.assertFalse(item.isSelected())
        self.assertFalse(item.flags() & Qt.ItemIsSelectable)
        self.assertEqual(item.text(), "\u2713  " + label)
