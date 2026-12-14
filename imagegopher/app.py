import codecs
import json
import logging
import shutil
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

from platformdirs import user_config_path
from PySide6.QtCore import QProcess, QSettings, QSignalBlocker, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QAction, QActionGroup, QDesktopServices, QIcon, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QSizePolicy, QStyle, QStyledItemDelegate,
    QMainWindow, QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView, QInputDialog, QGroupBox,
    QApplication, QComboBox, QDialog, QDockWidget, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPlainTextEdit, QProgressBar, QPushButton, QSpinBox,
    QCheckBox, QFormLayout, QMenu, QMessageBox, QTabBar, QToolButton, QVBoxLayout, QWidget,
)

import qt_themes
from superqt import QRangeSlider
from tqdm import tqdm

from .library import AUTOMATIC, ENABLED, KAGI, ROOT, SITES, WEB, library
from .updates import UpdateDialog

PROVIDER_FIELDS = {
    "timeout": ("Timeout", 1, 120000),
    "index_interval": ("Minimum time between previews", 0, 0),
    "download_interval": ("Minimum time between downloads", 0, 0),
}


def row(*widgets):
    layout = QHBoxLayout()
    for widget in widgets:
        layout.addWidget(widget)
    return layout


def button(text, slot):
    widget = QPushButton(text)
    widget.clicked.connect(slot)
    return widget


class HistoryLabel(QLabel):
    def __init__(self, value, details):
        super().__init__()
        self.value = " ".join(value.splitlines())
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setToolTip(details)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(self.value, Qt.ElideRight, self.width()))


class DimensionFilter(QWidget):
    changed = Signal()

    def __init__(self, name):
        super().__init__()
        self.minimum = QCheckBox("Min")
        self.maximum = QCheckBox("Max")
        self.low = QSpinBox()
        self.high = QSpinBox()
        self.slider = QRangeSlider(Qt.Horizontal)
        self.slider.setRange(0, 10000)
        self.slider.setValue((330, 3000))
        self.slider.setAccessibleName(name + " range")
        for toggle, field, value in zip((self.minimum, self.maximum), (self.low, self.high),
                                        self.slider.value()):
            label = f"{name} {toggle.text().lower()}"
            toggle.setAccessibleName("Enable " + label)
            field.setAccessibleName(label)
            field.setRange(0, self.slider.maximum())
            field.setSuffix(" px")
            field.setValue(value)
            field.setKeyboardTracking(False)
            toggle.toggled.connect(lambda: self.changed.emit())
        self.low.valueChanged.connect(lambda v: self.slider.setValue((v, max(v, self.high.value()))))
        self.high.valueChanged.connect(lambda v: self.slider.setValue((min(v, self.low.value()), v)))
        self.slider.valueChanged.connect(self.sync_bounds)
        layout = row(QLabel(name), self.minimum, self.low, self.slider, self.maximum, self.high)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setStretch(3, 1)
        self.setLayout(layout)

    def sync_bounds(self, values):
        with QSignalBlocker(self.low), QSignalBlocker(self.high):
            self.low.setValue(values[0])
            self.high.setValue(values[1])
        self.changed.emit()

    def matches(self, pixels):
        return ((not self.minimum.isChecked() or pixels >= self.low.value())
                and (not self.maximum.isChecked() or pixels <= self.high.value()))


logger = logging.getLogger("imagegopher")
logger.setLevel(logging.INFO)


class ActivityHandler(logging.Handler):
    def __init__(self, message):
        super().__init__()
        self.message = message
        self.setFormatter(logging.Formatter("%(asctime)s  %(levelname)s  %(message)s", "%H:%M:%S"))

    def emit(self, record):
        self.message.emit(self.format(record))


class ActivityMeter(tqdm):
    def __init__(self, label, total):
        self.label = label
        counts = "{n_fmt}/{total_fmt}  ·  {remaining} left" if total is not None else "Indexed {n_fmt}"
        super().__init__(total=total, gui=True, unit="img", miniters=1, mininterval=0,
                         bar_format=counts + "  ·  {elapsed} elapsed  ·  {rate_fmt}")
        self.refresh()

    def display(self, msg=None, pos=None):
        self.label.setText(str(self))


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


class MemorySettings:
    def __init__(self):
        self.values = {}

    def value(self, key, default, type=None):
        value = self.values.get(key, default)
        return type(value) if type else value

    def setValue(self, key, value):
        self.values[key] = value


class ProfileName(QLineEdit):
    renamed = Signal(str)

    def __init__(self, name):
        super().__init__(name)
        self.setReadOnly(True)
        self.setFrame(False)
        self.setToolTip(name)
        self.setCursorPosition(0)
        self.returnPressed.connect(self.clearFocus)

    def mouseDoubleClickEvent(self, event):
        if self.isReadOnly() and event.button() == Qt.LeftButton:
            self.original = self.text()
            self.setReadOnly(False)
            self.setFrame(True)
            self.setFocus()
            self.selectAll()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if not self.isReadOnly() and event.key() == Qt.Key_Escape:
            self.setText(self.original)
            self.clearFocus()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        if not self.isReadOnly():
            name = self.text().strip()
            if name and name != self.original:
                self.renamed.emit(name)
                self.setToolTip(name)
            self.setText(name if name else self.original)
            self.setCursorPosition(0)
            self.setFrame(False)
            self.setReadOnly(True)
        super().focusOutEvent(event)


class BrowserProfiles(QDockWidget):
    changed = Signal()
    open_requested = Signal(str)

    def __init__(self, window):
        super().__init__("Browser Profiles", window)
        self.settings = window.settings
        self.default_base = window.root / "profiles"
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.addWidget(QLabel("Profiles folder"))
        self.path = QLineEdit(self.settings.value("profiles/base", str(self.default_base)))
        self.path.editingFinished.connect(self.apply_folder)
        layout.addWidget(self.path)
        browse = button("Browse…", self.browse)
        browse.setEnabled(window.temporary_profile is None)
        self.path.setReadOnly(window.temporary_profile is not None)
        layout.addLayout(row(browse, button("Open folder", self.open_folder)))
        layout.addWidget(QLabel("Active profile"))
        self.active = QComboBox()
        self.active.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.active.currentIndexChanged.connect(self.select_profile)
        layout.addWidget(self.active)
        self.sessions = QListWidget()
        self.sessions.setSelectionMode(QListWidget.NoSelection)
        self.sessions.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.sessions)
        layout.addWidget(button("Add session…", self.add_session))
        self.setWidget(panel)
        self.base = Path(self.path.text())
        self.base.mkdir(parents=True, exist_ok=True)
        self.populate(self.settings.value("profiles/active", ""))

    @property
    def profile(self):
        return self.base / self.active.currentData()

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.base)))

    def browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Profiles folder", str(self.base))
        if folder:
            self.path.setText(folder)
            self.apply_folder()

    def apply_folder(self):
        base = Path(self.path.text()).expanduser().absolute()
        if base != self.base:
            base.mkdir(parents=True, exist_ok=True)
            self.base = base
            self.settings.setValue("profiles/base", str(base))
            self.populate("")
        self.path.setText(str(base))

    def create_session(self, name):
        folder = self.base / f"session-{uuid4().hex}"
        folder.mkdir()
        (folder / "imagegopher.txt").write_text(name, encoding="utf-8")
        return folder.name

    def add_session(self):
        name, accepted = QInputDialog.getText(self, "Add session", "Profile name")
        if accepted and name.strip():
            self.populate(self.create_session(name.strip()))

    def rename_session(self, folder, name):
        (folder / "imagegopher.txt").write_text(name, encoding="utf-8")
        self.active.setItemText(self.active.findData(folder.name), name)

    def delete_session(self, folder):
        name = self.active.itemText(self.active.findData(folder.name))
        answer = QMessageBox.question(
            self, "Delete session", f'Permanently delete “{name}” and its Chrome data?\n\n{folder}',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes:
            shutil.rmtree(folder)
            self.populate(self.active.currentData())

    def populate(self, selected):
        profiles = {}
        # Keep existing Chrome data in its original host-encoded directories.
        if self.base == self.default_base:
            for host, name in (("www.google.com", "Default"), ("kagi.com", "Kagi")):
                folder = self.base / host.encode().hex()
                if folder.is_dir():
                    marker = folder / "imagegopher.txt"
                    profiles[folder.name] = marker.read_text(encoding="utf-8") if marker.is_file() else name
        for marker in sorted(self.base.glob("session-*/imagegopher.txt")):
            profiles[marker.parent.name] = marker.read_text(encoding="utf-8")
        if not profiles:
            profiles[self.create_session("Default")] = "Default"
        self.sessions.clear()
        with QSignalBlocker(self.active):
            self.active.clear()
            for key, name in profiles.items():
                self.active.addItem(name, key)
                folder = self.base / key
                widget = QWidget()
                label = ProfileName(name)
                label.renamed.connect(lambda text, p=folder: self.rename_session(p, text))
                buttons = row(label,
                              button("Open", lambda checked, p=folder: self.open_requested.emit(str(p))),
                              button("Delete", lambda checked, p=folder: self.delete_session(p)))
                buttons.setContentsMargins(4, 2, 4, 2)
                buttons.setStretch(0, 1)
                widget.setLayout(buttons)
                item = QListWidgetItem(self.sessions)
                item.setSizeHint(QSize(0, widget.sizeHint().height()))
                self.sessions.setItemWidget(item, widget)
            if selected in profiles:
                self.active.setCurrentIndex(self.active.findData(selected))
        self.select_profile()

    def select_profile(self):
        self.settings.setValue("profiles/active", self.active.currentData())
        self.changed.emit()


@dataclass
class ProviderRow:
    host: QTableWidgetItem
    last_used: QTableWidgetItem
    chrome: QAction


class ProviderDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.owner = window
        self.setWindowTitle("Manage Image Providers")
        self.resize(560, 420)
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search by site name or hostname")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Site name", "Hostname", "Action"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        layout.addWidget(self.table)
        self.buttons = {}
        for site in window.catalog:
            self.add_row(site)
        self.search.textChanged.connect(self.filter_sites)
        self.add_web = button("Add site…", self.new_site)
        footer = row(self.add_web)
        footer.addStretch()
        close = button("Close", self.accept)
        footer.addWidget(close)
        layout.addLayout(footer)
        self.add_web.setAutoDefault(False)
        close.setAutoDefault(False)

    def add_row(self, site):
        i = self.table.rowCount()
        self.table.insertRow(i)
        self.table.setItem(i, 0, QTableWidgetItem(self.owner.catalog[site][0]))
        self.table.setItem(i, 1, QTableWidgetItem(site))
        action = button("", lambda: self.toggle(site))
        action.setAutoDefault(False)
        self.table.setCellWidget(i, 2, action)
        self.buttons[site] = action
        self.update_action(site)

    def update_action(self, site):
        added = site in self.owner.added_sites
        self.buttons[site].setText("Remove" if added else "Add")

    def toggle(self, site):
        if site in self.owner.added_sites:
            self.owner.remove_site(site)
        else:
            self.owner.add_site(site)
        self.update_action(site)

    def filter_sites(self, text):
        query = text.casefold()
        for i in range(self.table.rowCount()):
            match = any(query in self.table.item(i, col).text().casefold() for col in (0, 1))
            self.table.setRowHidden(i, not match)

    def new_site(self):
        url, accepted = QInputDialog.getText(self, "Add site", "URL")
        if accepted:
            address = QUrl.fromUserInput(url).toString()
            site = urlsplit(address).hostname
            if site not in self.owner.catalog or self.owner.catalog[site][0] == WEB:
                self.owner.save_web_site(site, address)
            if site not in self.buttons:
                self.add_row(site)
                self.filter_sites(self.search.text())
            if site not in self.owner.added_sites:
                self.toggle(site)


class Window(QMainWindow):
    activity_message = Signal(str)
    ALL_PROVIDERS = "All"

    def __init__(self, *, no_profile=False):
        super().__init__()
        self.temporary_profile = TemporaryDirectory(prefix="ImageGopher-") if no_profile else None
        if no_profile:
            self.root = Path(self.temporary_profile.name)
            self.settings = MemorySettings()
        else:
            self.root = ROOT
            config = user_config_path("ImageGopher", appauthor=False, ensure_exists=True)
            self.settings = QSettings(str(config / "settings.ini"), QSettings.IniFormat)
        self.db = library(self.root)
        self.setWindowTitle("ImageGopher")
        self.resize(1350, 960)
        self.view_menu = self.menuBar().addMenu("&View")
        self.updates = UpdateDialog(self)
        self.menuBar().addMenu("&Help").addAction("Check for updates...", self.updates.open)
        self.themes()
        self.tabs = QTabWidget()
        search = QWidget()
        self.tabs.addTab(search, "Search")
        body = QVBoxLayout(search)
        self.provider = QComboBox()
        self.provider.addItem(self.ALL_PROVIDERS, "")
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
        self.clear = button("Clear", self.clear_search)
        self.query.returnPressed.connect(self.visit.click)
        self.index = button("Index", lambda: self.proceed("index"))
        self.index.hide()
        body.addLayout(row(self.provider, self.query, QLabel("Limit per site"), self.limit,
                           self.visit, self.stop, self.clear, self.index))
        self.history = QComboBox()
        self.search = None
        self.history.setPlaceholderText("Select from History")
        self.history.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.load_history = button("Load", lambda: self.load_search(self.history.currentIndex()))
        self.history.currentIndexChanged.connect(self.update_history_load)
        self.heading = QLabel()
        self.select = button("Select all", self.select_all)
        self.download = button("Download", self.start_download)
        history = row(self.history, self.load_history, self.heading, self.select, self.download)
        self.only_links = QCheckBox("Only links")
        self.only_links.toggled.connect(self.filter_images)
        history.insertWidget(3, self.only_links)
        history.setStretch(0, 1)
        body.addLayout(history)
        self.width_filter = DimensionFilter("Width")
        self.height_filter = DimensionFilter("Height")
        for dimension in (self.width_filter, self.height_filter):
            body.addWidget(dimension)
            dimension.changed.connect(self.filter_images)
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
        self.setCentralWidget(self.tabs)
        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)
        self.cancel = button("Cancel", lambda: self.proceed("cancel"))
        self.statusBar().addPermanentWidget(self.cancel)
        self.image_providers()
        self.history_panel()
        self.output_settings()
        self.profiles = BrowserProfiles(self)
        self.addDockWidget(Qt.RightDockWidgetArea, self.profiles)
        self.view_menu.addAction(self.profiles.toggleViewAction())
        self.profiles.open_requested.connect(lambda path: self.open_browser("about:blank", path))
        self.activity_panel()
        self.resizeDocks([self.providers_dock, self.output_dock], [260, 280], Qt.Horizontal)
        self.resizeDocks([self.activity_dock], [180], Qt.Vertical)
        self.settings_page()
        self.provider_tabs = {}
        self.tabs.setTabsClosable(True)
        bar = self.tabs.tabBar()
        for index in range(self.tabs.count()):
            for side in QTabBar.ButtonPosition:
                bar.setTabButton(index, side, None)
        self.tabs.tabCloseRequested.connect(self.close_provider)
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
        self.profiles.changed.connect(self.refresh_session)
        self.profiles.changed.connect(self.update_actions)
        self.trim_history(self.history_limit.value())
        self.refresh_providers()
        self.controls(False)
        if not no_profile and self.settings.contains("geometry"):
            self.restoreGeometry(self.settings.value("geometry"))

    def themes(self):
        app = QApplication.instance()
        if app.property("systemStyle") is None:
            app.setProperty("systemStyle", app.style().objectName())
            app.setProperty("systemPalette", app.palette())
        menu = self.view_menu.addMenu("&Theme")
        self.theme_group = QActionGroup(self)
        current = self.settings.value("theme", "monokai")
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

    def activity_panel(self):
        self.activity_dock = QDockWidget("Activity", self)
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.meter = None
        self.progress = QProgressBar()
        self.progress.hide()
        self.progress_text = QLabel()
        self.progress_text.hide()
        layout.addLayout(row(self.progress, self.progress_text))
        self.output = QPlainTextEdit(readOnly=True)
        self.activity_message.connect(self.output.appendPlainText)
        self.activity_handler = ActivityHandler(self.activity_message)
        logger.addHandler(self.activity_handler)
        copy_all = button("Copy output", lambda: QApplication.clipboard().setText(self.output.toPlainText()))
        copy_selection = button("Copy selection", self.output.copy)
        copy_selection.setEnabled(False)
        self.output.copyAvailable.connect(copy_selection.setEnabled)
        toolbar = row(copy_all, copy_selection, button("Clear", self.output.clear))
        toolbar.insertStretch(0)
        layout.addLayout(toolbar)
        layout.addWidget(self.output, 1)
        self.activity_dock.setWidget(panel)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.activity_dock)
        self.view_menu.addAction(self.activity_dock.toggleViewAction())

    def output_settings(self):
        self.output_dock = QDockWidget("Output Settings", self)
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.addWidget(QLabel("Download folder"))
        default_folder = "" if self.temporary_profile else str(Path.home() / "Downloads" / "ImageGopher")
        self.path = QLineEdit(self.settings.value("folder", default_folder))
        self.path.setPlaceholderText("Choose a download folder")
        self.path.textChanged.connect(self.set_folder)
        self.choose = button("Browse…", self.choose_folder)
        self.folder = button("Open folder", self.open_folder)
        layout.addWidget(self.path)
        layout.addLayout(row(self.choose, self.folder))
        layout.addSpacing(8)
        layout.addWidget(QLabel("Folder name format"))
        self.folder_format = QLineEdit(self.settings.value("folder_format", "{query}"))
        self.folder_format.textChanged.connect(lambda value: self.settings.setValue("folder_format", value))
        layout.addWidget(self.folder_format)
        help_text = QLabel("{query} search query\n{date} download date (YYYY-MM-DD)\n{site} source hostname\n\n"
                           "Use / for subfolders, for example {site}/{query}.")
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        layout.addStretch()
        self.output_dock.setWidget(panel)
        self.addDockWidget(Qt.RightDockWidgetArea, self.output_dock)
        self.view_menu.addAction(self.output_dock.toggleViewAction())

    def history_panel(self):
        self.history_dock = QDockWidget("History", self)
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.history_limit = QSpinBox()
        self.history_limit.setRange(1, 10000)
        self.history_limit.setKeyboardTracking(False)
        self.history_limit.setValue(self.settings.value("history_limit", 20, type=int))
        self.history_limit.valueChanged.connect(self.set_history_limit)
        self.clear_history = button("Clear history", lambda: self.trim_history(0))
        layout.addLayout(row(QLabel("History limit"), self.history_limit))
        self.history_list = QListWidget()
        self.history_list.setAlternatingRowColors(True)
        self.history_list.setResizeMode(QListWidget.Adjust)
        self.history_list.setMinimumWidth(self.history_list.fontMetrics().horizontalAdvance("0" * 40))
        self.history_list.setSelectionMode(QListWidget.NoSelection)
        self.history_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.history_list)
        layout.addWidget(self.clear_history)
        self.history_dock.setWidget(panel)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.history_dock)
        self.view_menu.addAction(self.history_dock.toggleViewAction())

    def settings_page(self):
        page = QWidget()
        self.tabs.addTab(page, "Settings")
        layout = QVBoxLayout(page)
        downloads = QGroupBox("Downloads")
        form = QFormLayout(downloads)
        self.download_threads = QSpinBox()
        self.threads_per_host = QSpinBox()
        for field, label, key, initial in (
            (self.download_threads, "Download threads", "downloads/threads", 3),
            (self.threads_per_host, "Threads per host", "downloads/threads_per_host", 1),
        ):
            field.setRange(1, 64)
            field.setValue(self.settings.value(key, initial, type=int))
            field.valueChanged.connect(lambda value, path=key: self.settings.setValue(path, value))
            form.addRow(label, field)
        layout.addWidget(downloads)
        layout.addStretch()

    def set_history_limit(self, limit):
        self.settings.setValue("history_limit", limit)
        self.trim_history(limit)

    def trim_history(self, limit):
        expired = {r["id"] for r in self.db.execute(
            "SELECT id FROM searches ORDER BY id DESC LIMIT -1 OFFSET ?", (limit,))}
        if expired:
            self.delete_searches(expired)

    def delete_searches(self, ids):
        keys = (json.dumps(list(ids)),)
        self.db.execute("""
            DELETE FROM image_origins WHERE image_id IN
            (SELECT id FROM images WHERE search_id IN (SELECT value FROM json_each(?)))""", keys)
        self.db.execute("DELETE FROM images WHERE search_id IN (SELECT value FROM json_each(?))", keys)
        self.db.execute("DELETE FROM searches WHERE id IN (SELECT value FROM json_each(?))", keys)
        self.db.commit()

        if self.history.currentData() in ids:
            self.history.setCurrentIndex(-1)
        for i in reversed(range(self.history.count())):
            if self.history.itemData(i) in ids:
                self.history.removeItem(i)
                self.history_list.takeItem(i)
        if self.search in ids:
            self.search = None
            self.grid.clear()
            self.update_actions()

    def image_providers(self):
        self.added_sites = {}
        self.providers_dock = QDockWidget("Image Providers", self)
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.sites = QTableWidget(0, 2)
        self.sites.setHorizontalHeaderLabels(["Site", "Last used"])
        self.sites.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.sites.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.sites.verticalHeader().hide()
        self.sites.setSelectionBehavior(QTableWidget.SelectRows)
        self.sites.setSelectionMode(QTableWidget.SingleSelection)
        self.sites.setEditTriggers(QTableWidget.NoEditTriggers)
        self.sites.setContextMenuPolicy(Qt.CustomContextMenu)
        self.sites.customContextMenuRequested.connect(self.provider_menu)
        layout.addWidget(self.sites)
        self.manage_providers = button("Manage Providers", self.show_providers)
        layout.addWidget(self.manage_providers)
        self.providers_dock.setWidget(panel)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.providers_dock)
        self.view_menu.addAction(self.providers_dock.toggleViewAction())
        self.catalog = {host: (WEB, url) for host, url in self.db.execute("SELECT host, url FROM sites ORDER BY host")}
        self.catalog.update({urlsplit(url).hostname: (name, url) for name, url in SITES.items()})
        initial = json.dumps([urlsplit(SITES[KAGI]).hostname])
        for site in json.loads(self.settings.value("providers/added", initial)):
            self.insert_site(site)
        if self.sites.rowCount():
            self.sites.setCurrentCell(0, 0)
        self.sites.itemChanged.connect(self.toggle_site)
        self.usage_timer = QTimer(self)
        self.usage_timer.timeout.connect(self.refresh_last_used)
        self.usage_timer.start(60000)

    def refresh_last_used(self):
        for site in self.added_sites:
            self.update_last_used_cell(site)

    def update_last_used_cell(self, site):
        used = self.settings.value(f"providers/{site}/last_used", "")
        text = "Never"
        if used:
            days = (date.today() - date.fromisoformat(used)).days
            text = "1 day ago" if days == 1 else f"{days} days ago"
        self.added_sites[site].last_used.setText(text)

    def set_last_used(self, site, used):
        self.settings.setValue(f"providers/{site}/last_used", used)
        self.update_last_used_cell(site)

    def provider_menu(self, point):
        item = self.sites.itemAt(point)
        if item is not None:
            site = self.sites.item(item.row(), 0).text()
            menu = QMenu()
            edit = menu.addAction("Edit provider")
            menu.addAction(self.added_sites[site].chrome)
            if menu.exec(self.sites.viewport().mapToGlobal(point)) == edit:
                self.edit_provider(site)

    def provider_settings(self, site):
        return {key: self.settings.value(f"providers/{site}/{key}", initial, type=int)
                for key, (_, _, initial) in PROVIDER_FIELDS.items()}

    def edit_provider(self, site):
        if site not in self.provider_tabs:
            page = QWidget()
            layout = QVBoxLayout(page)
            group = QGroupBox(site)
            form = QFormLayout(group)
            chrome = QToolButton()
            chrome.setDefaultAction(self.added_sites[site].chrome)
            form.addRow("Session", chrome)
            for key, value in self.provider_settings(site).items():
                label, minimum, _ = PROVIDER_FIELDS[key]
                field = QSpinBox()
                field.setRange(minimum, 3600000)
                field.setSuffix(" ms")
                if minimum == 0:
                    field.setSpecialValueText("No limit")
                field.setValue(value)
                field.valueChanged.connect(
                    lambda number, path=f"providers/{site}/{key}": self.settings.setValue(path, number))
                form.addRow(label, field)
            form.addRow(button("Reset last used date", lambda: self.set_last_used(site, "")))
            layout.addWidget(group)
            layout.addWidget(QLabel("Changes are saved automatically and apply to the next search or download."))
            layout.addStretch()
            self.provider_tabs[site] = page
            self.tabs.addTab(page, site)
        self.tabs.setCurrentWidget(self.provider_tabs[site])

    def close_provider(self, index):
        page = self.provider_tabs.pop(self.tabs.tabText(index))
        self.tabs.removeTab(index)
        page.deleteLater()

    def show_providers(self):
        dialog = ProviderDialog(self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.open()

    def save_web_site(self, site, address):
        self.db.execute("INSERT OR REPLACE INTO sites VALUES(?,?)", (site, address))
        self.db.commit()
        self.catalog[site] = (WEB, address)
        if site in self.added_sites:
            self.refresh_providers()

    def add_site(self, site):
        with QSignalBlocker(self.sites):
            self.insert_site(site)
        self.save_sites()

    def remove_site(self, site):
        if site in self.provider_tabs:
            self.close_provider(self.tabs.indexOf(self.provider_tabs[site]))
        provider = self.added_sites.pop(site)
        provider.chrome.deleteLater()
        self.sites.removeRow(provider.host.row())
        self.save_sites()

    def save_sites(self):
        self.settings.setValue("providers/added", json.dumps(list(self.added_sites)))
        self.refresh_providers()

    def insert_site(self, site):
        i = self.sites.rowCount()
        self.sites.insertRow(i)
        host = QTableWidgetItem(site)
        action = QAction("Open in Chrome", self)
        action.triggered.connect(lambda: self.open_browser(self.catalog[site][1], str(self.profiles.profile)))
        self.added_sites[site] = ProviderRow(host, QTableWidgetItem(), action)
        checked = self.settings.value("enabled/" + site, False, type=bool)
        host.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.sites.setItem(i, 0, host)
        self.sites.setItem(i, 1, self.added_sites[site].last_used)
        self.update_last_used_cell(site)
        self.sites.setCurrentCell(i, 0)

    def toggle_site(self, item):
        if item.column() != 0:
            return
        self.settings.setValue("enabled/" + item.text(), item.checkState() == Qt.Checked)
        self.refresh_providers()

    def refresh_providers(self):
        previous = self.provider.currentData()
        self.provider.blockSignals(True)
        self.provider.clear()
        self.provider.addItem(self.ALL_PROVIDERS, "")
        self.enabled.clear()
        for site, provider in self.added_sites.items():
            if provider.host.checkState() == Qt.Checked:
                self.enabled[site] = self.catalog[site]
                name = self.catalog[site][0]
                self.provider.addItem(site if name == WEB else name, site)
        if previous in self.enabled:
            self.provider.setCurrentIndex(self.provider.findData(previous))
        self.provider.blockSignals(False)
        self.switch()

    def selected_hosts(self):
        host = self.provider.currentData()
        return [host] if host else list(self.enabled)

    def open_browser(self, url, profile):
        self.done = ""
        self.status.setText("Chrome open")
        self.start(action="browser", url=url, profile=profile)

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
        self.history_list.clear()
        self.search = None
        self.grid.clear()
        for search in self.db.execute("""
            SELECT * FROM searches WHERE EXISTS (
                SELECT 1 FROM images i LEFT JOIN image_origins o ON o.image_id=i.id
                WHERE i.search_id=searches.id AND
                CASE WHEN searches.provider=? THEN o.site ELSE searches.site END
                IN (SELECT value FROM json_each(?)))
            ORDER BY id DESC""", (ENABLED, json.dumps(hosts))):
            self.add_search(search, self.history.count())
        self.history.setCurrentIndex(-1)
        self.refresh_session()
        self.update_actions()

    def refresh_session(self):
        query = self.query.text().strip()
        hosts = self.selected_hosts()
        allowed = not self.web_mode or urlsplit(query).hostname in hosts
        ready = (self.profiles.profile / "Local State").is_file()
        self.visit.setEnabled(bool(hosts and allowed and query and ready and not self.busy))

    def controls(self, busy):
        self.busy = busy
        for provider in self.added_sites.values():
            provider.chrome.setEnabled(not busy)
        for widget in (self.provider, self.query, self.limit, self.history, self.choose, self.path, self.folder_format,
                       self.sites, self.manage_providers, self.profiles.widget(), self.clear,
                       self.history_dock.widget()):
            widget.setEnabled(not busy)
        self.update_history_load()
        self.cancel.hide()
        self.index.setEnabled(False)
        self.refresh_session()
        self.update_actions()

    def clear_search(self):
        self.query.clear()
        self.search = None
        self.history.setCurrentIndex(-1)
        self.grid.clear()
        self.update_actions()
        self.query.setFocus()

    def add_search(self, search, position=0):
        provider = self.ALL_PROVIDERS if search["provider"] == ENABLED else search["provider"]
        text = f"{search['query']} — {provider} — {search['created']}"
        self.history.insertItem(position, text, search["id"])
        self.history.setItemData(position, search["query"], Qt.UserRole + 1)
        key = search["id"]
        item = QListWidgetItem()
        self.history_list.insertItem(position, item)
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(6, 2, 4, 2)
        layout.setSpacing(4)
        layout.addWidget(HistoryLabel(search["query"], text), 2)
        layout.addWidget(HistoryLabel(provider.removesuffix(" Images"), text), 1)
        layout.addWidget(QLabel(search["created"][:16]))
        load = button("", lambda: self.load_search(self.history.findData(key)))
        load.setIcon(self.style().standardIcon(QStyle.SP_DialogOpenButton))
        load.setAccessibleName("Load")
        load.setToolTip("Load search")
        delete = button("", lambda: self.delete_searches({key}))
        delete.setIcon(self.style().standardIcon(QStyle.SP_TrashIcon))
        delete.setAccessibleName("Delete")
        delete.setToolTip("Delete search from history. Downloaded files are kept.")
        for action in (load, delete):
            action.setFixedWidth(action.sizeHint().height())
            layout.addWidget(action)
        item.setSizeHint(QSize(0, widget.sizeHint().height()))
        self.history_list.setItemWidget(item, widget)

    def update_history_load(self):
        self.load_history.setEnabled(not self.busy and self.history.currentIndex() >= 0)

    def load_search(self, position):
        self.tabs.setCurrentIndex(0)
        self.history.setCurrentIndex(position)
        self.query.setText(self.history.itemData(position, Qt.UserRole + 1))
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
        item.setData(Qt.UserRole + 2, (image["width"], image["height"]))
        item.setToolTip(f"{image['title']}\n{image['url']}")
        item.setData(Qt.UserRole + 3, self.web_mode and image["linked"])
        self.grid.addItem(item)
        self.filter_image(item)
        if image["saved"]:
            self.mark_saved(item, image["saved"])

    def filter_image(self, item):
        width, height = item.data(Qt.UserRole + 2)
        visible = self.width_filter.matches(width) and self.height_filter.matches(height)
        if self.web_mode and self.only_links.isChecked():
            visible = visible and bool(item.data(Qt.UserRole + 3))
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
        folder = self.path.text()
        ready = (self.profiles.profile / "Local State").is_file()
        self.download.setEnabled(bool(selected and folder and not self.busy and ready))
        self.download.setText(f"Download ({selected})" if selected else "Download")
        self.heading.setText(str(count))
        self.folder.setEnabled(bool(folder) and Path(folder).is_dir())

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
        self.update_actions()

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.path.text()))

    def start(self, **job):
        self.action = job["action"]
        self.stopping = False
        self.controls(True)
        self.activity_dock.show()
        self.progress.setRange(0, 0)
        self.progress.show()
        if self.action == "download":
            job["threads"] = self.download_threads.value()
            job["threads_per_host"] = self.threads_per_host.value()
            self.progress.setRange(0, self.total)
            self.progress.setValue(0)
        if self.action in ("visit", "download"):
            job["profile"] = str(self.profiles.profile)
            job["providers"] = {site: self.provider_settings(site) for site in self.added_sites}
            self.meter = ActivityMeter(self.progress_text, self.total if self.action == "download" else None)
            self.progress_text.show()
        self.decoder = codecs.getincrementaldecoder("utf-8")()
        self.log(self.status.text())
        if hasattr(sys, "frozen"):
            self.process.start(str(Path(sys.executable).with_name("ImageGopherWorker.exe")), [])
        else:
            self.process.start(sys.executable, ["-X", "utf8", "-u", "-m", "imagegopher.worker"])
        self.process.write((json.dumps(dict(job, root=str(self.root))) + "\n").encode())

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
        else:
            self.meter.reset()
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
                self.set_last_used(data[0], date.today().isoformat())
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
                self.add_search(self.db.execute("SELECT * FROM searches WHERE id=?", data).fetchone())
                self.history.setCurrentIndex(-1)
                self.search = data[0]
                self.grid.clear()
                self.update_actions()
            elif kind == "image":
                self.meter.update()
                image = self.db.execute("SELECT * FROM images WHERE id=?", data).fetchone()
                self.add_image(image)
                self.log(f"Indexed {self.grid.count()}  {image['url']}")
                self.update_actions()
                self.status.setText(f"{self.grid.count()} images indexed")
            elif kind == "indexed":
                if data[0] == 0:
                    self.search = None
                    self.history.setCurrentIndex(-1)
                    self.grid.clear()
                    self.update_actions()
                self.done = f"Indexed {data[0]} images"
            elif kind in ("saved", "skipped"):
                item = self.pending.pop(data[0])
                self.meter.update()
                self.progress.setValue(self.meter.n)
                if kind == "saved":
                    self.mark_saved(item, data[1])
                    self.log(f"Saved {data[1]}")
                    self.update_actions()
                else:
                    self.skipped += 1
                    self.log(f"Skipped ({data[1]})  {data[2]}")
                self.status.setText(f"Downloading {self.total - len(self.pending)} / {self.total}")
            elif kind == "downloaded":
                self.done = f"Saved {self.total - self.skipped} to {data[0]}"
                if self.skipped:
                    self.done += f" · Skipped {self.skipped}"

    def log(self, text):
        logger.info(text)

    def stderr(self):
        self.output.moveCursor(QTextCursor.End)
        self.output.insertPlainText(self.decoder.decode(bytes(self.process.readAllStandardError())))
        self.output.ensureCursorVisible()

    def finished(self, code):
        if self.meter is not None:
            self.log(str(self.meter))
            self.meter.close()
            self.meter = None
        self.progress.hide()
        self.progress_text.hide()
        self.stop.setEnabled(False)
        if self.action == "visit":
            self.trim_history(self.history_limit.value())
        self.controls(False)
        if self.stopping:
            self.status.setText("Stopped")
        else:
            self.status.setText(self.done if code == 0 else f"Worker exit code {code}")
        self.log(self.status.text())

    def closeEvent(self, event):
        if self.temporary_profile is None:
            self.settings.setValue("geometry", self.saveGeometry())
            self.settings.sync()
        self.process.close()
        logger.removeHandler(self.activity_handler)
        self.db.close()
        if self.temporary_profile is not None:
            self.temporary_profile.cleanup()
        event.accept()


def main():
    if sys.platform == "win32":
        from ctypes import windll
        windll.shell32.SetCurrentProcessExplicitAppUserModelID("ImageGopher")
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parents[1] / "assets/ImageGopher-mascot.ico")))
    window = Window(no_profile="--no-profile" in sys.argv[1:])
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
