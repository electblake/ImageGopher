import codecs
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

from platformdirs import user_config_path
from PySide6.QtCore import QProcess, QSettings, QSignalBlocker, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QPainter, QPen, QActionGroup, QDesktopServices, QIcon, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QStyle, QStyledItemDelegate,
    QMainWindow, QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView, QInputDialog, QGroupBox,
    QApplication, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QSpinBox, QSplitter,
    QCheckBox, QVBoxLayout, QWidget,
)

import qt_themes

from .library import AUTOMATIC, ENABLED, ROOT, SITES, WEB, library, session


def row(*widgets):
    layout = QHBoxLayout()
    for widget in widgets:
        layout.addWidget(widget)
    return layout


def button(text, slot):
    widget = QPushButton(text)
    widget.clicked.connect(slot)
    return widget


class ThumbnailDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        if option.state & QStyle.State_Selected:
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            blue = QColor("#0054b4")
            border = option.rect.adjusted(2, 2, -2, -2)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(Qt.white, 4))
            painter.drawRoundedRect(border, 5, 5)
            painter.setPen(QPen(blue, 2))
            painter.drawRoundedRect(border, 5, 5)

            painter.translate(border.topRight())
            painter.setBrush(blue)
            painter.setPen(QPen(Qt.white, 2))
            painter.drawEllipse(-25, 3, 22, 22)
            painter.setPen(QPen(Qt.white, 3, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(-20, 14, -16, 18)
            painter.drawLine(-16, 18, -8, 10)
            painter.restore()


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.db = library(ROOT)
        config = user_config_path("ImageGopher", appauthor=False, ensure_exists=True)
        self.settings = QSettings(str(config / "settings.ini"), QSettings.IniFormat)
        self.setWindowTitle("ImageGopher")
        self.resize(960, 640)
        self.themes()
        self.tabs = QTabWidget()
        search = QWidget()
        self.tabs.addTab(search, "Search")
        body = QVBoxLayout(search)
        self.provider = QComboBox()
        self.provider.addItem(ENABLED, "")
        self.enabled = {}
        self.web_mode = False
        self.query = QLineEdit()
        self.query.setClearButtonEnabled(True)
        self.limit = QSpinBox()
        self.limit.setRange(1, 10000)
        self.limit.setValue(500)
        self.visit = button("Search", self.start_visit)
        self.stop = button("Stop", self.stop_job)
        self.stop.setEnabled(False)
        self.query.returnPressed.connect(self.visit.click)
        self.index = button("Index", lambda: self.proceed("index"))
        self.index.hide()
        body.addLayout(row(self.provider, self.query, QLabel("Limit per site"), self.limit,
                           self.visit, self.stop, self.index))
        self.history = QComboBox()
        self.history.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.history.currentIndexChanged.connect(self.load_search)
        self.history.activated.connect(self.restore_query)
        self.heading = QLabel()
        self.select = button("Select all", self.select_all)
        self.download = button("Download", self.start_download)
        history = row(QLabel("History"), self.history, self.heading, self.select, self.download)
        self.only_links = QCheckBox("Only links")
        self.only_links.toggled.connect(self.filter_images)
        history.insertWidget(3, self.only_links)
        history.setStretch(1, 1)
        body.addLayout(history)
        self.grid = QListWidget()
        self.grid.setItemDelegate(ThumbnailDelegate(self.grid))
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setMovement(QListWidget.Static)
        self.grid.setSelectionMode(QListWidget.MultiSelection)
        self.grid.setIconSize(QSize(166, 122))
        self.grid.setGridSize(QSize(194, 176))
        self.grid.setUniformItemSizes(True)
        self.grid.itemSelectionChanged.connect(self.update_actions)
        self.grid.itemDoubleClicked.connect(self.open_source)
        body.addWidget(self.grid, 1)
        self.log_panel = QWidget()
        log_layout = QVBoxLayout(self.log_panel)
        log_layout.setContentsMargins(0, 0, 0, 0)
        self.output = QPlainTextEdit(readOnly=True)
        copy_all = button("Copy output", lambda: QApplication.clipboard().setText(self.output.toPlainText()))
        copy_selection = button("Copy selection", self.output.copy)
        copy_selection.setEnabled(False)
        self.output.copyAvailable.connect(copy_selection.setEnabled)
        toolbar = row(QLabel("Log"), copy_all, copy_selection, button("Clear", self.output.clear))
        toolbar.setStretch(0, 1)
        log_layout.addLayout(toolbar)
        log_layout.addWidget(self.output, 1)
        self.splitter = QSplitter(Qt.Vertical)
        self.splitter.addWidget(self.tabs)
        self.splitter.addWidget(self.log_panel)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(8)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([self.height() - 140, 140])
        self.log_panel.hide()
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.addWidget(self.splitter)
        self.setCentralWidget(container)
        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)
        self.cancel = button("Cancel", lambda: self.proceed("cancel"))
        self.statusBar().addPermanentWidget(self.cancel)
        self.providers_page()
        self.settings_page()
        self.tabs.setCurrentIndex(0)
        self.tabs.currentChanged.connect(self.refresh_session)

        self.process = QProcess(self)
        self.process.started.connect(lambda: self.stop.setEnabled(self.action in ("visit", "download")))
        self.process.readyReadStandardOutput.connect(self.events)
        self.process.readyReadStandardError.connect(self.stderr)
        self.process.finished.connect(self.finished)
        self.provider.currentIndexChanged.connect(self.switch)
        self.query.textChanged.connect(self.refresh_session)
        self.busy = False
        self.refresh_providers()
        self.controls(False)
        if self.settings.contains("geometry"):
            self.restoreGeometry(self.settings.value("geometry"))
        if self.settings.contains("splitter"):
            self.splitter.restoreState(self.settings.value("splitter"))

    def themes(self):
        app = QApplication.instance()
        if app.property("systemStyle") is None:
            app.setProperty("systemStyle", app.style().objectName())
            app.setProperty("systemPalette", app.palette())
        menu = self.menuBar().addMenu("&View").addMenu("&Theme")
        self.theme_group = QActionGroup(self)
        current = self.settings.value("theme", "system")
        for name in ["system", *sorted(qt_themes.get_themes())]:
            action = menu.addAction(name.replace("_", " ").title().replace("Github", "GitHub"))
            action.setData(name)
            action.setCheckable(True)
            self.theme_group.addAction(action)
            action.setChecked(name == current)
            if name == "system":
                menu.addSeparator()
        self.theme_group.triggered.connect(lambda action: self.set_theme(action.data()))
        if current != "system":
            self.set_theme(current)

    def set_theme(self, name):
        app = QApplication.instance()
        if name == "system":
            qt_themes.set_theme(None, style=app.property("systemStyle"))
            app.setPalette(app.property("systemPalette"))
        else:
            qt_themes.set_theme(name)
        self.settings.setValue("theme", name)

    def settings_page(self):
        page = QWidget()
        self.tabs.addTab(page, "Settings")
        layout = QVBoxLayout(page)
        downloads = QGroupBox("Downloads")
        form = QFormLayout(downloads)
        self.path = QLineEdit(self.settings.value("folder", str(Path.home() / "Downloads" / "ImageGopher")))
        self.path.textChanged.connect(self.set_folder)
        self.choose = button("Browse…", self.choose_folder)
        self.folder = button("Open folder", self.open_folder)
        form.addRow("Download folder", row(self.path, self.choose, self.folder))
        self.folder_format = QLineEdit(self.settings.value("folder_format", "{query}"))
        self.folder_format.textChanged.connect(lambda value: self.settings.setValue("folder_format", value))
        form.addRow("Folder name format", self.folder_format)
        form.addRow("", QLabel("{query} search query  ·  {date} download date (YYYY-MM-DD)  ·  {site} source hostname\n"
                               "Use / for subfolders, for example {site}/{query}."))
        layout.addWidget(downloads)
        group = QGroupBox("Browser Profile")
        profile = QVBoxLayout(group)
        self.profile_path = QLineEdit(str(session(ROOT).parent))
        self.profile_path.setReadOnly(True)
        profile.addLayout(row(QLabel("Folder"), self.profile_path))
        self.open_profile = button("Open Chrome", self.open_browser)
        self.profile_folder = button("Open folder", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(self.profile_path.text())))
        buttons = row(self.open_profile, self.profile_folder)
        buttons.addStretch()
        profile.addLayout(buttons)
        layout.addWidget(group)
        layout.addStretch()

    def providers_page(self):
        page = QWidget()
        self.tabs.addTab(page, "Providers")
        layout = QVBoxLayout(page)
        self.sites = QTableWidget(0, 1)
        self.sites.setHorizontalHeaderLabels(["Site"])
        self.sites.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.sites.verticalHeader().hide()
        self.sites.setSelectionBehavior(QTableWidget.SelectRows)
        self.sites.setSelectionMode(QTableWidget.SingleSelection)
        self.sites.setEditTriggers(QTableWidget.NoEditTriggers)
        layout.addWidget(self.sites)
        self.add_web = button("Add site…", self.new_site)
        self.use = button("Use in search", self.use_provider)
        actions = row(self.add_web, self.use)
        actions.addStretch()
        layout.addLayout(actions)
        for name, url in SITES.items():
            self.add_site(name, url)
        for record in self.db.execute("SELECT url FROM sites ORDER BY host"):
            self.add_site(WEB, record["url"])
        for record in self.db.execute("SELECT site, query FROM searches WHERE provider=? GROUP BY site", (WEB,)):
            self.add_site(WEB, record["query"])
        self.sites.setCurrentCell(0, 0)
        self.sites.itemChanged.connect(self.toggle_site)
        self.sites.currentItemChanged.connect(self.update_use)

    def new_site(self):
        url, accepted = QInputDialog.getText(self, "Add site", "URL")
        if accepted:
            address = QUrl.fromUserInput(url).toString()
            self.db.execute("INSERT OR REPLACE INTO sites VALUES(?,?)", (urlsplit(address).hostname, address))
            self.db.commit()
            self.add_site(WEB, address)

    def add_site(self, name, url):
        site = urlsplit(url).hostname
        for i in range(self.sites.rowCount()):
            if self.sites.item(i, 0).text() == site:
                self.sites.setCurrentCell(i, 0)
                return
        i = self.sites.rowCount()
        self.sites.insertRow(i)
        host = QTableWidgetItem(site)
        host.setData(Qt.UserRole, url)
        host.setData(Qt.UserRole + 1, name)
        checked = self.settings.value("enabled/" + site, False, type=bool)
        host.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.sites.setItem(i, 0, host)
        self.sites.setCurrentCell(i, 0)

    def toggle_site(self, item):
        self.settings.setValue("enabled/" + item.text(), item.checkState() == Qt.Checked)
        self.refresh_providers()

    def update_use(self):
        self.use.setEnabled(not self.busy and self.sites.currentItem().text() in self.enabled)

    def refresh_providers(self):
        previous = self.provider.currentData()
        self.provider.blockSignals(True)
        self.provider.clear()
        self.provider.addItem(ENABLED, "")
        self.enabled.clear()
        for i in range(self.sites.rowCount()):
            item = self.sites.item(i, 0)
            if item.checkState() == Qt.Checked:
                site = item.text()
                name = item.data(Qt.UserRole + 1)
                self.enabled[site] = (name, item.data(Qt.UserRole))
                self.provider.addItem(site if name == WEB else name, site)
        if previous in self.enabled:
            self.provider.setCurrentIndex(self.provider.findData(previous))
        self.provider.blockSignals(False)
        self.update_use()
        self.switch()

    def selected_hosts(self):
        host = self.provider.currentData()
        return [host] if host else list(self.enabled)

    def open_browser(self):
        self.done = ""
        self.status.setText("Chrome open")
        self.start(action="browser")

    def use_provider(self):
        self.provider.setCurrentIndex(self.provider.findData(self.sites.currentItem().text()))
        self.tabs.setCurrentIndex(0)
        self.query.setFocus()

    def switch(self):
        hosts = self.selected_hosts()
        if not self.web_mode:
            self.search_text = self.query.text()
        self.web_mode = len(hosts) == 1 and self.enabled[hosts[0]][0] == WEB
        self.only_links.setVisible(self.web_mode)
        self.query.setPlaceholderText("URL" if self.web_mode else "Query")
        self.query.setText(self.enabled[hosts[0]][1] if self.web_mode else self.search_text)
        self.visit.setText("Open" if self.web_mode else "Search")
        self.index.setVisible(len(hosts) == 1 and self.enabled[hosts[0]][0] not in AUTOMATIC)
        self.history.clear()
        self.grid.clear()
        for search in self.db.execute("""
            SELECT * FROM searches WHERE EXISTS (
                SELECT 1 FROM images i LEFT JOIN image_origins o ON o.image_id=i.id
                WHERE i.search_id=searches.id AND
                CASE WHEN searches.provider=? THEN o.site ELSE searches.site END
                IN (SELECT value FROM json_each(?)))
            ORDER BY id DESC""", (ENABLED, json.dumps(hosts))):
            self.add_search(search, self.history.count())
        self.refresh_session()
        self.update_actions()

    def refresh_session(self):
        query = self.query.text().strip()
        hosts = self.selected_hosts()
        allowed = not self.web_mode or urlsplit(query).hostname in hosts
        self.visit.setEnabled(bool(hosts and allowed and query and session(ROOT).is_file() and not self.busy))

    def controls(self, busy):
        self.busy = busy
        for widget in (self.provider, self.query, self.limit, self.history, self.choose, self.path, self.folder_format,
                       self.sites, self.add_web, self.open_profile):
            widget.setEnabled(not busy)
        self.profile_folder.setEnabled(session(ROOT).parent.is_dir())
        self.cancel.hide()
        self.index.setEnabled(False)
        self.update_use()
        self.refresh_session()
        self.update_actions()

    def add_search(self, search, position=0):
        text = f"{search['query']} — {search['provider']} — {search['created']}"
        self.history.insertItem(position, text, search["id"])
        self.history.setItemData(position, search["query"], Qt.UserRole + 1)

    def restore_query(self, position):
        self.query.setText(self.history.itemData(position, Qt.UserRole + 1))

    def load_search(self, position):
        if position >= 0:
            self.search = self.history.itemData(position)
            self.grid.clear()
            for image in self.db.execute("""
                    SELECT i.* FROM images i LEFT JOIN image_origins o ON o.image_id=i.id
                    WHERE i.search_id=? AND (o.image_id IS NULL OR o.site IN (SELECT value FROM json_each(?)))
                    ORDER BY i.id""", (self.search, json.dumps(self.selected_hosts()))):
                self.add_image(image)
            self.update_actions()

    def add_image(self, image):
        pixmap = QPixmap()
        pixmap.loadFromData(image["preview"])
        domain = urlsplit(image["url"]).hostname
        item = QListWidgetItem(QIcon(pixmap), f"{domain}\n{image['width']} × {image['height']}")
        item.setData(Qt.UserRole, image["id"])
        item.setData(Qt.UserRole + 1, image["source"])
        item.setToolTip(f"{image['title']}\n{image['url']}")
        item.setData(Qt.UserRole + 3, self.web_mode and image["linked"])
        self.grid.addItem(item)
        self.filter_image(item)
        if image["saved"]:
            self.mark_saved(item, image["saved"])

    def filter_image(self, item):
        visible = not (self.web_mode and self.only_links.isChecked()) or bool(item.data(Qt.UserRole + 3))
        if not visible:
            item.setSelected(False)
        item.setHidden(not visible)

    def filter_images(self):
        with QSignalBlocker(self.grid):
            for index in range(self.grid.count()):
                self.filter_image(self.grid.item(index))
        self.update_actions()

    def mark_saved(self, item, path):
        item.setText("✓  " + item.text())
        item.setToolTip(item.toolTip() + "\n" + path)
        item.setSelected(False)
        item.setFlags(item.flags() & ~Qt.ItemIsSelectable)

    def update_actions(self):
        count = self.grid.count()
        selected = len(self.grid.selectedItems())
        available = sum(not item.isHidden() and bool(item.flags() & Qt.ItemIsSelectable)
                        for item in map(self.grid.item, range(count)))
        self.select.setEnabled(bool(available) and not self.busy)
        self.all_selected = selected == available and available > 0
        self.select.setText("Clear selection" if self.all_selected else "Select all")
        self.download.setEnabled(bool(selected and not self.busy and session(ROOT).is_file()))
        self.download.setText(f"Download ({selected})" if selected else "Download")
        self.heading.setText(str(count))
        self.folder.setEnabled(Path(self.path.text()).is_dir())

    def select_all(self):
        if self.all_selected:
            self.grid.clearSelection()
        else:
            self.grid.selectAll()

    def open_source(self, item):
        QDesktopServices.openUrl(QUrl(item.data(Qt.UserRole + 1)))

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Download folder", self.path.text())
        if folder:
            self.path.setText(folder)

    def set_folder(self, folder):
        self.settings.setValue("folder", folder)
        self.folder.setEnabled(Path(folder).is_dir())

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.path.text()))

    def start(self, **job):
        self.action = job["action"]
        self.stopping = False
        self.controls(True)
        self.output.clear()
        self.log_panel.show()
        self.decoder = codecs.getincrementaldecoder("utf-8")()
        self.log(self.status.text())
        if hasattr(sys, "frozen"):
            self.process.start(str(Path(sys.executable).with_name("ImageGopherWorker.exe")), [])
        else:
            self.process.start(sys.executable, ["-X", "utf8", "-u", "-m", "imagegopher.worker"])
        self.process.write((json.dumps(dict(job, root=str(ROOT))) + "\n").encode())

    def stop_job(self):
        self.stopping = True
        self.stop.setEnabled(False)
        self.process.kill()

    def start_visit(self):
        self.status.setText(f"Searching {self.provider.currentText()}…")
        self.done = ""
        query = self.query.text().strip()
        jobs = []
        for host in self.selected_hosts():
            name, url = self.enabled[host]
            jobs.append((name, url if name == WEB and not self.web_mode else query))
        self.start(action="visit", jobs=jobs, query=query, limit=self.limit.value())

    def proceed(self, action):
        self.cancel.hide()
        self.index.setEnabled(False)
        self.status.setText({"index": "Indexing…", "cancel": "Closing…"}[action])
        self.log(self.status.text())
        if action == "cancel":
            self.done = ""
        self.process.write((action + "\n").encode())

    def start_download(self):
        self.pending = {item.data(Qt.UserRole): item for item in self.grid.selectedItems()}
        self.total = len(self.pending)
        self.skipped = 0
        self.status.setText(f"Downloading 0 / {self.total}")
        self.done = ""
        self.start(action="download", search=self.search, ids=list(self.pending),
                   folder=self.path.text(), folder_format=self.folder_format.text())

    def events(self):
        while self.process.canReadLine():
            kind, *data = json.loads(bytes(self.process.readLine()))
            if kind == "log":
                self.log(data[0])
            elif kind == "provider":
                self.status.setText(f"Searching {data[0]}…")
                self.log(self.status.text())
            elif kind == "directory":
                self.log(f"Folder: {data[0]}")
                self.folder.setEnabled(True)
            elif kind == "indexing":
                self.status.setText(f"Waiting for {data[0]}…")
                self.log(self.status.text())
            elif kind == "ready":
                self.cancel.show()
                self.status.setText("Browser open")
                self.log(self.status.text())
                self.index.setEnabled(True)
            elif kind == "search":
                self.history.blockSignals(True)
                self.add_search(self.db.execute("SELECT * FROM searches WHERE id=?", data).fetchone())
                self.history.setCurrentIndex(0)
                self.history.blockSignals(False)
                self.search = data[0]
                self.grid.clear()
                self.update_actions()
            elif kind == "image":
                image = self.db.execute("SELECT * FROM images WHERE id=?", data).fetchone()
                self.add_image(image)
                self.log(f"Indexed {self.grid.count()}  {image['url']}")
                self.update_actions()
                self.status.setText(f"{self.grid.count()} images indexed")
            elif kind == "indexed":
                if data[0] == 0:
                    self.history.setCurrentIndex(-1)
                    self.grid.clear()
                    self.update_actions()
                self.done = f"Indexed {data[0]} images"
            elif kind in ("saved", "skipped"):
                item = self.pending.pop(data[0])
                if kind == "saved":
                    self.mark_saved(item, data[1])
                    self.log(f"Saved {data[1]}")
                    self.update_actions()
                else:
                    self.skipped += 1
                    self.log(f"Skipped (HTTP {data[1]})  {data[2]}")
                self.status.setText(f"Downloading {self.total - len(self.pending)} / {self.total}")
            elif kind == "downloaded":
                self.done = f"Saved {self.total - self.skipped} to {data[0]}"
                if self.skipped:
                    self.done += f" · Skipped {self.skipped}"

    def log(self, text):
        self.output.appendPlainText(text)

    def stderr(self):
        self.output.moveCursor(QTextCursor.End)
        self.output.insertPlainText(self.decoder.decode(bytes(self.process.readAllStandardError())))
        self.output.ensureCursorVisible()

    def finished(self, code):
        self.stop.setEnabled(False)
        self.controls(False)
        if self.stopping:
            self.status.setText("Stopped")
        else:
            self.status.setText(self.done if code == 0 else f"Worker exit code {code}")
        self.log(self.status.text())

    def closeEvent(self, event):
        self.settings.setValue("geometry", self.saveGeometry())
        if self.log_panel.isVisible():
            self.settings.setValue("splitter", self.splitter.saveState())
        self.settings.sync()
        self.process.close()
        self.db.close()
        event.accept()


def main():
    app = QApplication(sys.argv)
    window = Window()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
