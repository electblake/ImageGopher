import shutil
import subprocess
from importlib.metadata import version

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QGridLayout, QLabel, QVBoxLayout


REPOSITORY = "https://github.com/electblake/ImageGopher"
PACKAGES = (
    ("gallery-dl", "Mike Fährmann", "GPL-2.0-only", "mikf/gallery-dl"),
    ("yt-dlp", "pukkandan and contributors", "Unlicense", "yt-dlp/yt-dlp"),
    ("playwright", "Microsoft Corporation", "Apache-2.0", "microsoft/playwright-python"),
    ("PySide6", "Qt for Python Team", "LGPL-3.0 or GPL-2.0 or GPL-3.0", "qtproject/pyside-pyside-setup"),
    ("qt-themes", "Beat Reichenbach", "MIT", "beatreichenbach/qt-themes"),
    ("superqt", "superqt community", "BSD-3-Clause", "pyapp-kit/superqt"),
    ("tldextract", "John Kurkowski", "BSD-3-Clause", "john-kurkowski/tldextract"),
    ("tqdm", "tqdm contributors", "MPL-2.0 and MIT", "tqdm/tqdm"),
    ("platformdirs", "platformdirs developers", "MIT", "tox-dev/platformdirs"),
    ("filelock", "Bernát Gábor and contributors", "MIT", "tox-dev/filelock"),
)


def components():
    for name, author, license_name, repo in PACKAGES:
        yield name, version(name), author, license_name, repo

    # yt-dlp uses the external FFmpeg build available on PATH.
    if executable := shutil.which("ffmpeg"):
        output = subprocess.check_output(
            [executable, "-version"], text=True, creationflags=subprocess.CREATE_NO_WINDOW
        )
        flags = output.split()
        family = "GPL" if "--enable-gpl" in flags else "LGPL"
        revision = "3.0" if "--enable-version3" in flags else {"GPL": "2.0", "LGPL": "2.1"}[family]
        license_name = f"{family}-{revision}-or-later"
        if "--enable-nonfree" in flags:
            license_name = "Nonfree, unredistributable"
        yield "FFmpeg", flags[2], "FFmpeg developers", license_name, "FFmpeg/FFmpeg"


def links(html):
    label = QLabel(html)
    label.setOpenExternalLinks(True)
    return label


class AboutDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("About ImageGopher")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.addWidget(QLabel(f"<h2>ImageGopher</h2>Version {version('imagegopher')}"))
        layout.addWidget(links(
            f'<a href="{REPOSITORY}">GitHub</a> &nbsp; '
            f'<a href="{REPOSITORY}/releases">Releases</a>'
        ))
        layout.addSpacing(12)
        grid = QGridLayout()
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(8)
        layout.addLayout(grid)
        for column, title in enumerate(("Project", "Version", "Author", "License")):
            grid.addWidget(QLabel(f"<b>{title}</b>"), 0, column)
        for row, (name, release, author, license_name, repo) in enumerate(components(), 1):
            grid.addWidget(links(f'<a href="https://github.com/{repo}">{name}</a>'), row, 0)
            for column, value in enumerate((release, author, license_name), 1):
                grid.addWidget(QLabel(value), row, column)
        layout.addSpacing(12)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
