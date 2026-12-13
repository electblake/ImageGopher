import hashlib
import json
import os
import subprocess
from importlib.metadata import version
from pathlib import Path
from tempfile import mkdtemp
from urllib.request import urlopen

from PySide6.QtCore import QThreadPool, Signal, Slot
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout,
)


LATEST = "https://api.github.com/repos/electblake/ImageGopher/releases/latest"


def latest_release():
    with urlopen(LATEST, timeout=30) as response:
        return json.load(response)


def download_installer(asset, progress):
    path = Path(mkdtemp(prefix="ImageGopher-")) / asset["name"]
    digest = hashlib.sha256()
    with urlopen(asset["browser_download_url"], timeout=30) as response, path.open("wb") as output:
        while chunk := response.read(256 * 1024):
            output.write(chunk)
            digest.update(chunk)
            progress(output.tell() * 100 // asset["size"])
    return path, "sha256:" + digest.hexdigest()


def install_after_exit(path):
    # The GUI can already be gone by the time PowerShell starts.
    script = (
        f"Get-Process | Where-Object Id -eq {os.getpid()} | Wait-Process; "
        "Start-Process -FilePath $env:IMAGEGOPHER_SETUP"
    )
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        cwd=path.parent, env=dict(os.environ, IMAGEGOPHER_SETUP=str(path)),
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


class UpdateDialog(QDialog):
    checked = Signal(dict)
    progressed = Signal(int)
    downloaded = Signal(object, str)

    def __init__(self, parent):
        super().__init__(parent)
        self.current = version("imagegopher")
        self.setWindowTitle("Check for updates")
        self.setMinimumWidth(550)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"ImageGopher\nVersion {self.current}"))
        self.status = QLabel("Check GitHub for the latest release.")
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.check = QPushButton("Check for new releases")
        self.download = QPushButton("Download update")
        self.install = QPushButton("Quit and install")
        for button in (self.check, self.download, self.install):
            buttons.addWidget(button, 1)
        self.download.setEnabled(False)
        self.install.setEnabled(False)
        self.check.clicked.connect(self.start_check)
        self.download.clicked.connect(self.start_download)
        self.install.clicked.connect(self.quit_and_install)
        self.checked.connect(self.show_release)
        self.progressed.connect(self.progress.setValue)
        self.downloaded.connect(self.show_download)

    def start_check(self):
        self.check.setEnabled(False)
        self.download.setEnabled(False)
        self.install.setEnabled(False)
        self.status.setText("Checking GitHub for the latest release…")
        self.progress.setRange(0, 0)
        QThreadPool.globalInstance().start(lambda: self.checked.emit(latest_release()))

    @Slot(dict)
    def show_release(self, release):
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.check.setEnabled(True)
        latest = release["tag_name"].removeprefix("v")
        if tuple(map(int, latest.split("."))) <= tuple(map(int, self.current.split("."))):
            self.status.setText("ImageGopher is up to date.")
            return
        name = f"ImageGopher-{latest}-Setup.exe"
        self.asset = next(asset for asset in release["assets"] if asset["name"] == name)
        self.status.setText(f"ImageGopher {latest} is available.")
        self.download.setEnabled(True)

    def start_download(self):
        self.check.setEnabled(False)
        self.download.setEnabled(False)
        self.status.setText("Downloading update…")
        QThreadPool.globalInstance().start(self.fetch_installer)

    def fetch_installer(self):
        self.downloaded.emit(*download_installer(self.asset, self.progressed.emit))

    @Slot(object, str)
    def show_download(self, path, digest):
        self.path = path
        self.check.setEnabled(True)
        self.status.setText(f"Downloaded {path.name}")
        self.install.setEnabled(digest == self.asset["digest"])

    def quit_and_install(self):
        install_after_exit(self.path)
        self.accept()
        self.parentWidget().close()
