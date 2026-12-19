import hashlib
import json
import os
import subprocess
from importlib.metadata import version
from pathlib import Path
from tempfile import mkdtemp
from threading import Event
from urllib.request import urlopen

from PySide6.QtCore import QThreadPool, Signal, Slot
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from .progress import QueueRow


LATEST = "https://api.github.com/repos/electblake/ImageGopher/releases/latest"


def latest_release():
    with urlopen(LATEST, timeout=30) as response:
        return json.load(response)


CHUNK = 256 * 1024


def download_installer(asset, progress, running, stopped):
    path = Path(mkdtemp(prefix="ImageGopher-")) / asset["name"]
    digest = hashlib.sha256()
    with urlopen(asset["browser_download_url"], timeout=30) as response, path.open("wb") as output:
        while running.wait() and not stopped.is_set():
            chunk = response.read(CHUNK)
            if not chunk:
                break
            running.wait()
            if stopped.is_set():
                break
            output.write(chunk)
            digest.update(chunk)
            progress(output.tell())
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
    stopped = Signal()
    downloaded = Signal(object, str)

    def __init__(self, parent):
        super().__init__(parent)
        self.current = version("imagegopher")
        self.setWindowTitle("Check for updates")
        self.setMinimumWidth(550)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"ImageGopher\nVersion {self.current}"))
        self.status = QLabel()
        self.status.hide()
        layout.addWidget(self.status)
        self.queue = QueueRow(layout, self.pause, self.stop, None)
        self.progress = self.queue.bar
        self.running = Event()
        self.cancelled = Event()
        self.stopped.connect(self.finish)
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
        self.progressed.connect(self.report)
        self.downloaded.connect(self.show_download)

    def begin(self, message, total=0):
        self.running.set()
        self.cancelled.clear()
        self.check.setEnabled(False)
        self.download.setEnabled(False)
        self.install.setEnabled(False)
        self.status.hide()
        self.queue.begin(message, total)

    def pause(self, paused):
        self.queue.set_paused(paused)
        if paused:
            self.running.clear()
        else:
            self.running.set()

    def stop(self):
        self.cancelled.set()
        self.running.set()
        self.queue.setEnabled(False)

    @Slot()
    def finish(self):
        self.queue.finish()
        self.check.setEnabled(True)
        self.status.show()
        if self.cancelled.is_set():
            self.status.setText("Stopped")

    def reject(self):
        if not self.queue.isHidden():
            self.stop()
        super().reject()

    def start_check(self):
        self.begin("Checking GitHub")
        QThreadPool.globalInstance().start(self.fetch_release)

    def fetch_release(self):
        release = latest_release()
        self.running.wait()
        self.checked.emit(release)

    @Slot(dict)
    def show_release(self, release):
        self.finish()
        if self.cancelled.is_set():
            return
        latest = release["tag_name"].removeprefix("v")
        if tuple(map(int, latest.split("."))) <= tuple(map(int, self.current.split("."))):
            self.status.setText("ImageGopher is up to date.")
            return
        name = f"ImageGopher-{latest}-Setup.exe"
        self.asset = next(asset for asset in release["assets"] if asset["name"] == name)
        self.status.setText(f"ImageGopher {latest} is available.")
        self.download.setEnabled(True)

    def start_download(self):
        self.begin("Downloading update", (self.asset["size"] + CHUNK - 1) // CHUNK)
        QThreadPool.globalInstance().start(self.fetch_installer)

    def fetch_installer(self):
        path, digest = download_installer(self.asset, self.progressed.emit, self.running, self.cancelled)
        if self.cancelled.is_set():
            path.unlink()
            path.parent.rmdir()
            self.stopped.emit()
        else:
            self.downloaded.emit(path, digest)

    @Slot(int)
    def report(self, received):
        self.progress.report((received + CHUNK - 1) // CHUNK, f"{received / 1048576:.1f} MiB")

    @Slot(object, str)
    def show_download(self, path, digest):
        self.finish()
        if self.cancelled.is_set():
            return
        self.path = path
        self.status.setText(f"Downloaded {path.name}")
        self.install.setEnabled(digest == self.asset["digest"])

    def quit_and_install(self):
        install_after_exit(self.path)
        self.accept()
        self.parentWidget().close()
