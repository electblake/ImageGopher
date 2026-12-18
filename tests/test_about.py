import unittest
from importlib.metadata import version
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel

from imagegopher.about import PACKAGES, components
from imagegopher.app import Window


class AboutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_help_about(self):
        window = Window(no_profile=True)
        self.addCleanup(window.close)
        menu = window.menuBar().actions()[-1].menu()
        self.assertEqual(menu.title(), "&Help")
        action = next(action for action in menu.actions() if action.text() == "About")
        labels = []

        def read_dialog():
            dialog = self.app.activeModalWidget()
            labels.extend(dialog.findChildren(QLabel))
            dialog.close()

        QTimer.singleShot(0, read_dialog)
        with patch("imagegopher.about.shutil.which", return_value=None):
            action.trigger()
        text = "\n".join(label.text() for label in labels)
        links = "\n".join(label.text() for label in labels if label.openExternalLinks())
        self.assertIn("ImageGopher", text)
        self.assertIn(window.updates.current, text)
        self.assertIn('href="https://github.com/electblake/ImageGopher"', links)
        self.assertIn('href="https://github.com/electblake/ImageGopher/releases"', links)
        for name, author, license_name, repo in PACKAGES:
            self.assertIn(f'href="https://github.com/{repo}">{name}</a>', links)
            for value in (version(name), author, license_name):
                self.assertIn(value, text)
        self.assertNotIn("FFmpeg", text)

    def test_ffmpeg_build(self):
        output = "ffmpeg version n8.0\nconfiguration: --enable-gpl --enable-version3"
        with patch("imagegopher.about.shutil.which", return_value="ffmpeg.exe"), \
             patch("imagegopher.about.subprocess.check_output", return_value=output):
            self.assertEqual(list(components())[-1], (
                "FFmpeg", "n8.0", "FFmpeg developers", "GPL-3.0-or-later", "FFmpeg/FFmpeg"
            ))
