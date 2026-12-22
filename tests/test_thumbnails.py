import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import sync_playwright
from PySide6.QtCore import QBuffer, QIODevice, Qt, QUrl
from PySide6.QtGui import QColor, QPalette, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QListWidget

from imagegopher.app import Window
from imagegopher.provider.web import WebPage
from imagegopher.thumbnails import SAVED_ROLE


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
        self.window.layout_mode.setCurrentText("Masonry")
        self.window.web_mode = True
        db = self.window.db
        db.execute("INSERT INTO searches (id, query, provider) VALUES (1, 'example', 'Web page')")
        db.executemany("""
            INSERT INTO images (search_id, url, source, width, height, preview, linked)
            VALUES (1, ?, 'https://example.org/', 500, 500, X'', ?)""",
            [(f"https://example.org/{i}", flag) for i, flag in enumerate(linked)])
        self.window.populate_history()
        rows = self.window.history_list
        restore = rows.itemWidget(rows.item(0)).findChildren(QPushButton)[0]
        restore.click()
        self.grid.selectAll()
        self.window.only_links.click()
        self.assertEqual(self.grid.selectedItems(), [self.grid.item(1)])
        self.assertTrue(self.window.select_none.isEnabled())
        restore.click()
        self.assertEqual(self.window.layout_mode.currentText(), "Masonry")
        self.app.processEvents()
        self.assertEqual(self.grid.visualItemRect(self.grid.item(1)).topLeft().manhattanLength(), 0)
        self.assertEqual([self.grid.item(i).isHidden() for i in range(3)], [True, False, True])
        self.window.only_links.click()
        self.assertFalse(any(self.grid.item(i).isHidden() for i in range(3)))

    def add(self, width=120, height=90, *, saved=None, linked=False):
        preview = QBuffer()
        if width:
            pixmap = QPixmap(width, height)
            pixmap.fill(QColor("#398073"))
            preview.open(QIODevice.WriteOnly)
            pixmap.save(preview, "PNG")
        i = self.grid.count()
        self.window.add_image(dict(id=i, url=f"https://example.org/{i}", source=f"https://source.org/{i}",
                                   title="Title", preview=bytes(preview.data()), width=width, height=height,
                                   linked=linked, saved=saved, origin="example.org"))
        return self.grid.item(i)

    def selected(self):
        return {item.data(Qt.UserRole) for item in self.grid.selectedItems()}

    def click(self, i, modifiers=Qt.NoModifier):
        item = self.grid.item(i)
        self.grid.scrollToItem(item)
        pos = self.grid.visualItemRect(item).center()
        self.assertEqual(self.grid.itemAt(pos), item)
        QTest.mouseClick(self.grid.viewport(), Qt.LeftButton, modifiers, pos)

    def test_selection_and_saved_state(self):
        w = self.window
        g = self.grid
        for mode in ("Grid", "Masonry"):
            w.layout_mode.setCurrentText(mode)
            for width in (120, 0):
                g.clear()
                item = self.add(width)
                label = item.text()
                self.app.processEvents()

                def render():
                    return g.viewport().grab(g.visualItemRect(item)).toImage()

                def color(image, right, top):
                    scale = image.devicePixelRatio()
                    return image.pixelColor(image.width() - round(right * scale), round(top * scale))

                original = render()
                pal = g.palette()
                pal.setCurrentColorGroup(QPalette.Active)
                self.assertEqual(color(original, 21, 10), pal.base().color())
                item.setSelected(True)
                selected = render()
                self.assertEqual(color(selected, 50, 1), pal.highlight().color())
                self.assertEqual(color(selected, 50, 4), color(original, 50, 4))
                self.assertEqual(color(selected, 24, 13), pal.base().color())
                self.assertEqual(w.download.text(), "Download (1)")
                item.setSelected(False)
                self.assertEqual(render(), original)
                item.setSelected(True)
                w.mark_saved(item, "saved.jpg")
                self.assertFalse(item.isSelected())
                self.assertFalse(item.flags() & Qt.ItemIsSelectable)
                self.assertTrue(item.data(SAVED_ROLE))
                self.assertEqual(item.text(), label)
                self.assertTrue(item.toolTip().endswith("saved.jpg"))
                self.assertEqual(w.download.text(), "Download")
                self.assertFalse(w.select_all.isEnabled())
                saved = render()
                self.assertEqual(color(saved, 50, 1), color(original, 50, 1))
                self.assertEqual(color(saved, 21, 10), pal.highlight().color())
                scale = saved.devicePixelRatio()
                check = {saved.pixelColor(saved.width() - x, y).rgb()
                         for x in range(round(11 * scale), round(23 * scale))
                         for y in range(round(13 * scale), round(22 * scale))}
                self.assertIn(pal.highlightedText().color().rgb(), check)
                g.selectAll()
                self.assertEqual(self.selected(), set())

    def test_grid_and_masonry_geometry(self):
        g = self.grid
        self.assertEqual(self.window.layout_mode.currentText(), "Grid")
        self.assertEqual(g.selectionMode(), QListWidget.ExtendedSelection)
        g.doItemsLayout()
        items = [self.add(*size) for size in [(80, 120), (160, 80), (90, 90), (0, 0)] * 4]
        items[1].setSelected(True)
        self.window.mark_saved(items[2], "done.jpg")
        for mode in ("Grid", "Masonry", "Grid"):
            self.window.layout_mode.setCurrentText(mode)
            for width in (290, 680, 910):
                g.setFixedWidth(width)
                QTest.qWait(50)
                g.verticalScrollBar().setValue(0)
                viewport = g.viewport().width()
                columns = max(1, round((viewport + 6) / 214))
                tile_width = (viewport + 6) // columns - 6
                heights = [0] * columns
                for i, item in enumerate(items):
                    rect = g.visualItemRect(item)
                    col = heights.index(min(heights))
                    self.assertEqual((rect.x(), rect.y(), rect.width()),
                                     (col * (tile_width + 6), heights[col], tile_width))
                    preview = tile_width * 3 // 4
                    if mode == "Masonry" and i % 4 != 3:
                        preview = round(tile_width * (1.5, 0.5, 1)[i % 4])
                    self.assertEqual(rect.height(), preview + 2 * g.fontMetrics().height() + 8)
                    heights[col] += rect.height() + 6
                    self.assertEqual(g.indexAt(rect.center()).row(), i)
                g.scrollToItem(items[-1])
                self.assertTrue(g.viewport().rect().intersects(g.visualItemRect(items[-1])))
                self.assertEqual(self.selected(), {1})
                self.assertTrue(items[2].data(SAVED_ROLE))
                self.assertEqual([g.item(i) for i in range(g.count())], items)
        self.window.width_filter.minimum.click()
        QTest.qWait(50)
        self.assertEqual(g.verticalScrollBar().maximum(), 0)
        self.assertFalse(g.indexAt(g.viewport().rect().center()).isValid())
        self.assertEqual(self.selected(), set())

    def test_gestures_and_bulk_selection(self):
        w = self.window
        g = self.grid
        self.assertFalse(w.select_mode.isChecked())
        self.assertEqual([b.text() for b in (w.select_all, w.select_none, w.invert_selection)],
                         ["Select All", "Select None", "Invert Selection"])
        for button in (w.select_all, w.select_none, w.invert_selection):
            self.assertFalse(button.isEnabled())
        for i in range(6):
            self.add(120, 60 + i * 7)
        w.update_actions()
        for mode in ("Grid", "Masonry"):
            w.layout_mode.setCurrentText(mode)
            QTest.qWait(50)
            self.click(1)
            self.click(0)
            self.assertEqual(self.selected(), {0})
            self.click(2, Qt.ControlModifier)
            self.assertEqual(self.selected(), {0, 2})
            self.click(0, Qt.ControlModifier)
            self.assertEqual(self.selected(), {2})
            self.click(1)
            self.click(4, Qt.ShiftModifier)
            self.assertEqual(self.selected(), {1, 2, 3, 4})
            w.select_mode.click()
            self.assertEqual(self.selected(), {1, 2, 3, 4})
            self.click(1)
            self.click(0)
            self.assertEqual(self.selected(), {0, 2, 3, 4})
            w.select_mode.click()
            w.invert_selection.click()
            self.assertEqual(self.selected(), {1, 5})
            w.select_all.click()
            self.assertEqual(self.selected(), set(range(6)))
            w.invert_selection.click()
            self.assertEqual(self.selected(), set())
            w.invert_selection.click()
            self.assertEqual(self.selected(), set(range(6)))
            w.select_none.click()
            self.assertEqual(self.selected(), set())
            with patch("imagegopher.app.QDesktopServices.openUrl") as open_url:
                self.click(1)
                QTest.mouseDClick(g.viewport(), Qt.LeftButton, Qt.NoModifier, g.visualItemRect(g.item(1)).center())
                open_url.assert_called_once_with(QUrl("https://source.org/1"))

    def test_live_results_preserve_layout_and_selection(self):
        w = self.window
        w.layout_mode.setCurrentText("Masonry")
        w.result_web = True
        w.only_links.setChecked(True)
        first = self.add(linked=True)
        first.setSelected(True)
        self.app.processEvents()
        hidden = self.add(linked=False)
        last = self.add(linked=True)
        self.app.processEvents()
        self.assertTrue(hidden.isHidden())
        self.assertEqual(self.grid.visualItemRect(last).left(), self.grid.visualItemRect(first).width() + 6)
        self.assertEqual(w.layout_mode.currentText(), "Masonry")
        self.assertEqual(self.selected(), {0})
        w.invert_selection.click()
        self.assertEqual(self.selected(), {2})
        w.layout_mode.setCurrentText("Grid")
        self.assertEqual(self.selected(), {2})
        self.assertEqual(last.data(Qt.UserRole + 1), "https://source.org/2")
        self.assertEqual(last.data(Qt.UserRole + 2), (120, 90))
        self.assertTrue(last.data(Qt.UserRole + 3))

    def test_live_saved_event_is_scoped_to_search(self):
        w = self.window
        item = self.add()
        skipped = self.add()
        other = self.add()
        w.search = 1
        w.grid.selectAll()
        with patch.object(w.transfer, "process") as process:
            w.start_download()
            process.canReadLine.side_effect = [True, True, False, True, False]
            process.readLine.side_effect = [json.dumps(event).encode() for event in (
                ["saved", 0, "one.jpg"], ["skipped", 1, "HTTP 404", "url"], ["saved", 2, "two.jpg"])]
            w.transfer.events(process)
            self.assertEqual(self.selected(), {1, 2})
            self.assertTrue(item.data(SAVED_ROLE))
            self.assertFalse(skipped.data(SAVED_ROLE))
            w.search = 2
            w.transfer.events(process)
            self.assertFalse(other.data(SAVED_ROLE))
            w.transfer.worker_finished(0)
