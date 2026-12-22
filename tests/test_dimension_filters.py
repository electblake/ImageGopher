import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from imagegopher.app import Window
from imagegopher.thumbnails import SAVED_ROLE


class DimensionFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("imagegopher.app.ROOT", root))
        self.enterContext(patch("imagegopher.app.user_config_path", return_value=root))
        self.window = Window()
        self.addCleanup(self.window.close)
        self.width = self.window.width_filter
        self.height = self.window.height_filter
        self.grid = self.window.grid
        self.window.show()

    def add(self, width, height):
        self.window.add_image(dict(id=self.grid.count(), width=width, height=height,
                                   url="https://example.org/image", source="", title="",
                                   preview=b"", saved=None, origin="example.org"))

    def visible(self):
        return [i for i in range(self.grid.count()) if not self.grid.item(i).isHidden()]

    def test_height_bounds_are_inclusive_and_independent(self):
        for height in (329, 330, 3000, 3001):
            self.add(500, height)
        self.assertEqual(self.visible(), [0, 1, 2, 3])
        self.height.minimum.click()
        self.height.maximum.click()
        self.assertEqual(self.visible(), [1, 2])
        self.height.minimum.click()
        self.assertEqual(self.visible(), [0, 1, 2])
        self.height.maximum.click()
        self.height.minimum.click()
        self.assertEqual(self.visible(), [1, 2, 3])

    def test_width_and_height_filter_incoming_results_together(self):
        self.width.minimum.click()
        for width in (329, 330, 2940, 2941, 3000):
            self.add(width, 500)
        self.assertEqual(self.visible(), [1, 2, 3, 4])
        self.width.high.setValue(2940)
        self.assertEqual(self.width.slider.value(), (330, 2940))
        self.width.maximum.click()
        self.assertEqual(self.visible(), [1, 2])
        self.height.slider.setValue((501, 2000))
        self.height.minimum.click()
        self.assertEqual(self.visible(), [])
        self.add(2940, 501)
        self.add(2941, 501)
        self.assertEqual(self.visible(), [5])
        self.height.minimum.click()
        self.assertEqual(self.visible(), [1, 2, 5])

    def test_history_applies_active_filters(self):
        self.window.db.execute("INSERT INTO searches (id, query, provider) VALUES (1, 'test', 'test')")
        self.window.db.executemany("""
            INSERT INTO images (search_id, url, width, height, preview)
            VALUES (1, ?, ?, ?, X'')""", [
                ("https://example.org/a", 330, 3000),
                ("https://example.org/b", 329, 3000),
                ("https://example.org/c", 330, 3001),
            ])
        self.window.db.execute("UPDATE images SET saved='photo.png' WHERE width=330 AND height=3000")
        self.width.minimum.click()
        self.height.maximum.click()
        self.window.layout_mode.setCurrentText("Masonry")
        self.window.populate_history()
        rows = self.window.history_list
        restore = rows.itemWidget(rows.item(0)).findChildren(QPushButton)[0]
        restore.click()
        self.assertEqual(self.visible(), [0])
        self.assertTrue(self.grid.item(0).data(SAVED_ROLE))
        self.assertFalse(self.window.select_all.isEnabled())
        self.assertEqual(self.window.layout_mode.currentText(), "Masonry")
        self.width.minimum.click()
        self.assertEqual(self.visible(), [0, 1])

    def test_hidden_results_leave_selection(self):
        self.add(200, 500)
        self.add(400, 500)
        self.window.update_actions()
        self.window.select_all.click()
        self.width.minimum.click()
        self.assertEqual([item.data(Qt.UserRole) for item in self.grid.selectedItems()], [1])
        self.assertTrue(self.window.select_none.isEnabled())

    def test_keyboard_mouse_and_bulk_actions_skip_hidden_and_downloaded(self):
        w = self.window
        g = self.grid
        for width in (420, 200, 510, 700):
            self.add(width, 400)
        w.mark_saved(g.item(3), "saved.gif")
        self.width.minimum.click()
        w.path.setText(str(w.root))
        (w.profiles.profile / "Local State").touch()
        for mode in ("Grid", "Masonry"):
            w.layout_mode.setCurrentText(mode)
            self.app.processEvents()
            g.clearSelection()
            g.item(0).setSelected(True)
            w.invert_selection.click()
            self.assertEqual(g.selectedItems(), [g.item(2)])
            self.assertEqual(w.download.text(), "Download (1)")
            with patch.object(w, "start") as start:
                w.download.click()
                self.assertEqual(start.call_args.kwargs["ids"], [2])
            w.select_none.click()
            self.assertFalse(w.download.isEnabled())
            QTest.keyClick(g, Qt.Key_A, Qt.ControlModifier)
            self.assertEqual([item.data(Qt.UserRole) for item in g.selectedItems()], [0, 2])
            self.assertEqual(w.download.text(), "Download (2)")
            w.select_none.click()
            for row, modifier in ((0, Qt.NoModifier), (2, Qt.ShiftModifier)):
                QTest.mouseClick(g.viewport(), Qt.LeftButton, modifier, g.visualItemRect(g.item(row)).center())
            self.assertEqual([item.data(Qt.UserRole) for item in g.selectedItems()], [0, 2])
            w.invert_selection.click()
            self.assertFalse(g.selectedItems())
            w.select_all.click()
            self.assertEqual([item.data(Qt.UserRole) for item in g.selectedItems()], [0, 2])
