import codecs
import json
import logging
import re
import shutil
import sys
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from platformdirs import user_config_path
from PySide6.QtCore import (
    QPoint, QProcess, QRegularExpression, QSettings, QSignalBlocker, QSize, QStringListModel, Qt, QTimer, QUrl, Signal,
)
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtGui import QColor, QPainter, QPen, QAction, QActionGroup, QDesktopServices, QFontDatabase, QIcon, QPixmap
from PySide6.QtWidgets import (
    QSizePolicy, QStyle, QStyledItemDelegate,
    QMainWindow, QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView, QInputDialog, QGroupBox,
    QApplication, QComboBox, QCompleter, QDialog, QDockWidget, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPlainTextEdit, QProgressBar, QPushButton, QSpinBox,
    QCheckBox, QFormLayout, QMenu, QMessageBox, QTabBar, QToolButton, QVBoxLayout, QWidget,
)

import qt_themes
from superqt import QRangeSlider
from tqdm import tqdm

from .about import AboutDialog
from .backend.yt_dlp import video_providers
from .library import ROOT, library
from .links import ForumsTab, LinksTab
from .outputs import LinkQueue, NameOptions, link_directories
from .provider import (AUTOMATIC, DIRECT_MP4, ENABLED, FAMOUSBOARD, FORUM_ONLY, IMAGEFAP, KAGI,
                       SCROLLLER, SITES, UNQUOTED, WEB)
from .provider.registry import LINK_SCANNERS, PROVIDERS, link_site
from .updates import UpdateDialog

PROVIDER_FIELDS = {
    "timeout": ("Timeout", 1, 120000),
    "index_interval": ("Minimum time between previews", 0, 0),
    "download_interval": ("Minimum time between downloads", 0, 0),
}


def chrome_windows(pid):
    from ctypes import byref, windll
    from ctypes.wintypes import DWORD, HWND

    windows = windll.user32
    windows.FindWindowExW.restype = HWND
    owner = DWORD()
    handle = None
    while handle := windows.FindWindowExW(None, HWND(handle), "Chrome_WidgetWin_1", None):
        window = HWND(handle)
        windows.GetWindowThreadProcessId(window, byref(owner))
        if owner.value == pid and windows.IsWindowVisible(window):
            yield window


def foreground_chrome(pid):
    from ctypes import windll

    window = next(chrome_windows(pid))
    if windll.user32.IsIconic(window):
        windll.user32.ShowWindow(window, 9)  # SW_RESTORE
    windll.user32.SetForegroundWindow(window)


class VerificationDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.instruction = QLabel()
        layout.addWidget(self.instruction)
        self.show_chrome = QPushButton("Bring Chrome to foreground")
        self.show_chrome.clicked.connect(lambda: foreground_chrome(self.pid))
        layout.addWidget(self.show_chrome)

    def show_for(self, pid, provider, instruction):
        self.pid = pid
        self.setWindowTitle(f"{provider} verification")
        self.instruction.setText(instruction + "\nThe search will resume automatically.")
        self.adjustSize()
        self.show()


def row(*widgets):
    layout = QHBoxLayout()
    for widget in widgets:
        layout.addWidget(widget)
    return layout


def button(text, slot):
    widget = QPushButton(text)
    widget.clicked.connect(slot)
    return widget


def time_ago(created):
    seconds = (datetime.now() - datetime.fromisoformat(created)).total_seconds()
    for duration, unit in ((31536000, "y"), (2592000, "mo"), (86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= duration:
            return f"{int(seconds // duration)}{unit} ago"
    return "just now"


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
        self.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d [%(levelname)s] %(message)s",
                                            "%Y-%m-%d %H:%M:%S"))

    def emit(self, record):
        self.message.emit(self.format(record))


class ActivityMeter(tqdm):
    def __init__(self, label, total):
        self.label = label
        counts = "{n_fmt}/{total_fmt} - {remaining} left" if total is not None else "Indexed {n_fmt}"
        super().__init__(total=total, gui=True, unit="img", miniters=1, mininterval=0,
                         bar_format=counts + " - {elapsed} elapsed - {rate_fmt}")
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


class CapabilityDelegate(QStyledItemDelegate):
    def __init__(self, table):
        super().__init__(table)
        bubbles = QPixmap(32, 32)
        bubbles.fill(Qt.transparent)
        with QPainter(bubbles) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#4698dc"))
            painter.drawRoundedRect(1, 3, 22, 15, 4, 4)
            painter.drawRect(5, 16, 4, 6)
            painter.setBrush(QColor("#85c9fc"))
            painter.drawRoundedRect(11, 13, 20, 13, 4, 4)
            painter.drawRect(23, 25, 4, 5)
        video = QPixmap(32, 32)
        video.fill(Qt.transparent)
        with QPainter(video) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#e45858"))
            painter.drawRoundedRect(1, 5, 30, 22, 5, 5)
            painter.setBrush(Qt.white)
            painter.drawPolygon([QPoint(12, 10), QPoint(22, 16), QPoint(12, 22)])
        self.icons = {
            "Video": QIcon(video),
            "Forums": QIcon(bubbles),
            "Search": QIcon.fromTheme(QIcon.ThemeIcon.SystemSearch),
            "Links": QIcon.fromTheme(QIcon.ThemeIcon.InsertLink),
        }

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setWidth(len(index.data(Qt.UserRole)) * (option.decorationSize.width() + 4))
        return size

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        workflows = index.data(Qt.UserRole)
        size = min(option.decorationSize.width(), option.rect.width() // len(workflows) - 4)
        step = size + 4
        x = option.rect.x() + (option.rect.width() - len(workflows) * step + 4) // 2
        y = option.rect.y() + (option.rect.height() - size) // 2
        mode = QIcon.Selected if option.state & QStyle.State_Selected else QIcon.Normal
        for workflow in workflows:
            self.icons[workflow].paint(painter, x, y, size, size, Qt.AlignCenter, mode)
            x += step


def set_provider_row(table, row, name, site, first, second):
    provider = PROVIDERS[name]
    workflows = []
    if provider.supports_search:
        workflows.append("Search")
    if provider.supports_links:
        workflows.append("Links")
    if provider.supports_forums:
        workflows.append("Forums")
    if name in DIRECT_MP4 or name.casefold() in video_providers():
        workflows.append("Video")
    supports = QTableWidgetItem()
    supports.setData(Qt.UserRole, workflows)
    supports.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
    supports.setData(Qt.AccessibleTextRole, ", ".join(workflows))
    details = f"{name}\n{site}\nSupports: {', '.join(workflows)}"
    for column, item in enumerate((first, second, supports)):
        item.setToolTip(details)
        table.setItem(row, column, item)


class ProviderItem(QTableWidgetItem):
    def __lt__(self, other):
        return self.sort_key < other.sort_key


class ProviderTable(QTableWidget):
    def __init__(self, labels):
        super().__init__(0, len(labels))
        self.setHorizontalHeaderLabels(labels)
        self.setItemDelegateForColumn(2, CapabilityDelegate(self))
        self.verticalHeader().hide()
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.setSelectionBehavior(QTableWidget.SelectRows)
        self.next_position = 0
        header = self.horizontalHeader()
        header.setSortIndicator(-1, Qt.AscendingOrder)
        header.setSortIndicatorShown(True)
        header.setSortIndicatorClearable(True)
        header.sortIndicatorChanged.connect(self.apply_sort)

    def append_provider(self, name, site, first, second):
        row = self.rowCount()
        self.insertRow(row)
        first.position = self.next_position
        self.next_position += 1
        set_provider_row(self, row, name, site, first, second)

    def apply_sort(self):
        header = self.horizontalHeader()
        column = header.sortIndicatorSection()
        # Sort through the first item so icon and button columns can supply keys too.
        for row in range(self.rowCount()):
            first = self.item(row, 0)
            if column == -1:
                first.sort_key = first.position
            elif column == 2:
                first.sort_key = self.item(row, 2).data(Qt.AccessibleTextRole)
            elif column == 3:
                first.sort_key = self.cellWidget(row, 3).text()
            elif column == 1:
                first.sort_key = self.item(row, 1).data(Qt.UserRole)
            else:
                first.sort_key = first.text().casefold()
        self.model().sort(0, Qt.AscendingOrder if column == -1 else header.sortIndicatorOrder())


class ProviderDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.owner = window
        self.setWindowTitle("Manage Image Providers")
        self.resize(680, 420)
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search by site name or hostname")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.table = ProviderTable(["Site name", "Hostname", "Supports", "Action"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        layout.addWidget(self.table)
        self.buttons = {}
        for site in window.catalog:
            self.add_row(site)
        self.search.textChanged.connect(self.filter_sites)
        self.table.model().layoutChanged.connect(lambda: self.filter_sites(self.search.text()))
        self.add_all = button("Add All", lambda: self.set_all(True))
        self.remove_all = button("Remove All", lambda: self.set_all(False))
        footer = row(self.add_all, self.remove_all)
        footer.addStretch()
        close = button("Close", self.accept)
        footer.addWidget(close)
        layout.addLayout(footer)
        for action in (self.add_all, self.remove_all, close):
            action.setAutoDefault(False)

    def add_row(self, site):
        i = self.table.rowCount()
        name = self.owner.catalog[site][0]
        hostname = QTableWidgetItem(site)
        hostname.setData(Qt.UserRole, site.casefold())
        self.table.append_provider(name, site, ProviderItem(name), hostname)
        action = button("", lambda: self.toggle(site))
        action.setToolTip(self.table.item(i, 2).toolTip())
        action.setAutoDefault(False)
        self.table.setCellWidget(i, 3, action)
        self.buttons[site] = action
        self.update_action(site)

    def update_action(self, site):
        added = site in self.owner.added_sites
        self.buttons[site].setText("Remove" if added else "Add")
        if self.table.horizontalHeader().sortIndicatorSection() == 3:
            self.table.apply_sort()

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

    def set_all(self, added):
        for site in self.buttons:
            if (site in self.owner.added_sites) != added:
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
        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction("Check for updates...", self.updates.open)
        help_menu.addAction("About", self.show_about)
        self.themes()
        self.tabs = QTabWidget()
        self.tabs.setMovable(True)
        self.search_tab = QWidget()
        self.tabs.addTab(self.search_tab, "Search")
        body = QVBoxLayout(self.search_tab)
        self.provider = QComboBox()
        self.provider.addItem(self.ALL_PROVIDERS, "")
        self.enabled = {}
        self.web_mode = False
        self.query = QLineEdit()
        self.query.setClearButtonEnabled(True)
        self.limit = QSpinBox()
        self.limit.setRange(1, 10000)
        self.limit.setValue(self.settings.value("limit_per_site", 500, type=int))
        self.limit.valueChanged.connect(lambda value: self.settings.setValue("limit_per_site", value))
        self.total_limit = QSpinBox()
        self.total_limit.setRange(1, 10000)
        self.total_limit.setValue(self.settings.value("total_limit", 1500, type=int))
        self.total_limit.valueChanged.connect(lambda value: self.settings.setValue("total_limit", value))
        self.visit = button("Search", self.start_visit)
        self.stop = button("Stop", self.stop_job)
        self.stop.setEnabled(False)
        self.clear = button("Clear", self.clear_search)
        self.query.returnPressed.connect(self.visit.click)
        self.index = button("Index", lambda: self.proceed("index"))
        self.index.hide()
        body.addLayout(row(self.provider, self.query, QLabel("Limit per site"), self.limit,
                           QLabel("Limit"), self.total_limit, self.visit, self.stop, self.clear, self.index))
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
        self.links = LinksTab()
        self.links.auto_download.setChecked(self.settings.value("links/auto_download", False, type=bool))
        self.links.auto_download.toggled.connect(lambda checked: self.settings.setValue("links/auto_download", checked))
        self.tabs.addTab(self.links, "Links")
        self.links.scan_requested.connect(self.start_scan_links)
        self.links.check_requested.connect(self.start_check_links)
        self.links.download_requested.connect(self.start_download_links)
        self.links.stop.clicked.connect(self.stop_job)
        self.forums = ForumsTab(self.settings)
        self.tabs.addTab(self.forums, "Forums")
        self.forums.search.clicked.connect(self.start_search_forums)
        self.forums.stop.clicked.connect(self.stop_job)
        self.forums.send_requested.connect(self.send_to_links)
        self.setCentralWidget(self.tabs)
        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)
        self.cancel = button("Cancel", lambda: self.proceed("cancel"))
        self.statusBar().addPermanentWidget(self.cancel)
        self.image_providers()
        self.links.input.textChanged.connect(self.detect_link_providers)
        self.links.enable_providers.clicked.connect(self.enable_link_providers)
        self.history_panel()
        self.setup_query_history()
        self.downloads_panel()
        self.profiles = BrowserProfiles(self)
        self.addDockWidget(Qt.RightDockWidgetArea, self.profiles)
        self.view_menu.addAction(self.profiles.toggleViewAction())
        self.profiles.open_requested.connect(lambda path: self.open_browser("about:blank", path))
        self.activity_panel()
        self.resizeDocks([self.providers_dock, self.downloads_dock], [360, 280], Qt.Horizontal)
        self.resizeDocks([self.activity_dock], [180], Qt.Vertical)
        self.provider_tabs = {}
        self.tabs.setTabsClosable(True)
        bar = self.tabs.tabBar()
        for i in range(self.tabs.count()):
            for side in QTabBar.ButtonPosition:
                bar.setTabButton(i, side, None)
        self.tabs.tabCloseRequested.connect(self.close_provider)
        self.tabs.setCurrentWidget(self.search_tab)
        self.tabs.currentChanged.connect(self.refresh_session)
        self.tabs.currentChanged.connect(self.show_tab_history)

        self.process = QProcess(self)
        self.verification = VerificationDialog(self)
        self.process.finished.connect(self.verification.close)
        self.extra_workers = []
        self.process.started.connect(lambda: self.stop.setEnabled(self.action in ("visit", "download")))
        self.process.started.connect(lambda: self.forums.stop.setEnabled(self.action == "search_forums"))
        self.process.started.connect(lambda: self.links.stop.setEnabled(
            self.action in ("scan_links", "check_links", "download_links")))
        self.connect_worker(self.process)
        self.provider.currentIndexChanged.connect(self.switch)
        self.query.textChanged.connect(self.sync_query)
        self.links.query.textChanged.connect(self.sync_query)
        self.forums.query.textChanged.connect(self.sync_query)
        self.forums.query.textChanged.connect(self.refresh_session)
        self.query.textChanged.connect(self.refresh_session)
        self.busy = False
        self.profiles.changed.connect(self.refresh_session)
        self.profiles.changed.connect(self.update_actions)
        self.trim_history(self.history_limit.value())
        self.populate_history()
        self.history.setCurrentIndex(-1)
        self.refresh_providers()
        self.controls(False)
        if not no_profile and self.settings.contains("geometry"):
            self.restoreGeometry(self.settings.value("geometry"))

    def show_about(self):
        dialog = AboutDialog(self)
        dialog.exec()
        dialog.deleteLater()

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
        self.link_activity = QListWidget()
        self.link_activity.setAccessibleName("gallery-dl workers")
        self.link_activity.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.link_activity.setUniformItemSizes(True)
        self.link_activity.hide()
        layout.addWidget(self.link_activity)
        self.link_timer = QTimer(self)
        self.link_timer.setInterval(250)
        self.link_timer.timeout.connect(self.refresh_link_progress)
        self.output = QPlainTextEdit(readOnly=True)
        self.output.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.output.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.activity_message.connect(self.output.appendPlainText)
        self.activity_handler = ActivityHandler(self.activity_message)
        logger.addHandler(self.activity_handler)
        scrollbar = self.output.verticalScrollBar()
        scroll_bottom = button("Go to Bottom", lambda: scrollbar.setValue(scrollbar.maximum()))

        def update_scroll_button():
            scroll_bottom.setEnabled(scrollbar.value() < scrollbar.maximum())

        scrollbar.valueChanged.connect(update_scroll_button)
        scrollbar.rangeChanged.connect(update_scroll_button)
        update_scroll_button()
        copy_all = button("Copy output", lambda: QApplication.clipboard().setText(self.output.toPlainText()))
        copy_selection = button("Copy selection", self.output.copy)
        copy_selection.setEnabled(False)
        self.output.copyAvailable.connect(copy_selection.setEnabled)
        toolbar = row(scroll_bottom, copy_all, copy_selection, button("Clear", self.output.clear))
        toolbar.insertStretch(0)
        layout.addLayout(toolbar)
        layout.addWidget(self.output, 1)
        self.activity_dock.setWidget(panel)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.activity_dock)
        self.view_menu.addAction(self.activity_dock.toggleViewAction())

    def downloads_panel(self):
        self.downloads_dock = QDockWidget("Downloads", self)
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.addWidget(QLabel("Save Folder"))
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
        help_text = QLabel("{query} query from Search, Links or Forums\n"
                           "{date} download date (YYYY-MM-DD)\n"
                           "{site} provider or link hostname\n\n"
                           "Use / for subfolders, e.g. {site}/{query}.")
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        self.resolve_conflicts = QCheckBox("Automatically resolve naming conflicts")
        self.resolve_conflicts.setToolTip("Keep both files by adding a number before the extension, e.g. photo.1.jpg.")
        self.resolve_conflicts.setChecked(self.settings.value("downloads/resolve_conflicts", True, type=bool))
        self.resolve_conflicts.toggled.connect(lambda checked: self.settings.setValue("downloads/resolve_conflicts", checked))
        layout.addWidget(self.resolve_conflicts)
        self.replace_spaces = QCheckBox("Replace spaces with")
        self.space_replacement = QLineEdit(self.settings.value("downloads/space_replacement", "_"))
        self.space_replacement.setAccessibleName("Space replacement character")
        self.space_replacement.setMaxLength(1)
        self.space_replacement.setFixedWidth(42)
        self.space_replacement.setAlignment(Qt.AlignCenter)
        self.space_replacement.setValidator(QRegularExpressionValidator(
            QRegularExpression(r'[^<>:"/\\|?*\x00-\x1f]'), self.space_replacement))
        self.space_replacement.textChanged.connect(
            lambda value: self.settings.setValue("downloads/space_replacement", value))
        self.remove_non_alphanumeric = QCheckBox("Remove non-alphanumeric characters")
        self.remove_non_alphanumeric.setToolTip(
            "Keep letters, numbers and spaces in folder and file names. Space replacement runs last.")
        for checkbox, key in ((self.replace_spaces, "downloads/replace_spaces"),
                              (self.remove_non_alphanumeric, "downloads/remove_non_alphanumeric")):
            checkbox.setChecked(self.settings.value(key, False, type=bool))
            checkbox.toggled.connect(lambda checked, path=key: self.settings.setValue(path, checked))
        replacement_row = row(self.replace_spaces, self.space_replacement)
        replacement_row.addStretch()
        layout.addLayout(replacement_row)
        layout.addWidget(self.remove_non_alphanumeric)
        layout.addSpacing(8)
        form = QFormLayout()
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
        layout.addLayout(form)
        layout.addStretch()
        self.downloads_dock.setWidget(panel)
        self.addDockWidget(Qt.RightDockWidgetArea, self.downloads_dock)
        self.view_menu.addAction(self.downloads_dock.toggleViewAction())

    def show_tab_history(self):
        tab = self.tabs.currentWidget()
        capability = {self.links: "Links", self.forums: "Forums"}.get(tab, "Search")
        if capability != self.capability:
            self.capability = capability
            self.history_filter.clear()
            self.populate_history()

    def populate_history(self):
        self.history_list.clear()
        if self.capability == "Search":
            selected = self.history.currentData()
            self.history.clear()
            for search in self.db.execute("""
                    SELECT searches.*, (SELECT count(*) FROM images WHERE search_id=searches.id) AS results
                    FROM searches ORDER BY id DESC"""):
                self.add_search_choice(search, self.history.count())
                self.add_search_row(search, search["results"], self.history_list.count())
            self.history.setCurrentIndex(self.history.findData(selected))
        else:
            for scan in self.db.execute("""
                    SELECT id, query, created,
                           json_array_length(CASE WHEN operation='Check' THEN supported ELSE urls END) AS results,
                           json_extract(inputs, '$[0]') AS source
                    FROM scans WHERE capability=? ORDER BY id DESC""", (self.capability,)):
                key = scan["id"]
                title = scan["query"] or scan["source"]
                self.add_history_row(title, scan["created"], scan["results"],
                                     self.history_list.count(), lambda checked=False, k=key: self.load_scan(k),
                                     lambda checked=False, k=key: self.delete_scan(k))

    def filter_history(self):
        term = self.history_filter.text().casefold()
        for index in range(self.history_list.count()):
            item = self.history_list.item(index)
            item.setHidden(term not in item.data(Qt.UserRole).casefold())

    def refresh_ages(self):
        for index in range(self.history_list.count()):
            item = self.history_list.item(index)
            age = self.history_list.itemWidget(item).findChild(QLabel, "age")
            age.setText(time_ago(age.toolTip()))

    def save_scan(self, kind, results):
        tab = self.links
        operation = {"scanned": "Scan", "scan_links_batch": "Partial", "checked": "Check"}[kind]
        cursor = self.db.execute("""
            INSERT INTO scans(capability, operation, query, inputs, urls, supported)
            VALUES(?,?,?,?,?,?)""", ("Links", operation, tab.query.text().strip(),
                                     json.dumps(tab.inputs), json.dumps(tab.urls),
                                     json.dumps(results) if kind == "checked" else None))
        self.trim_scans("Links", self.history_limit.value())
        return cursor.lastrowid

    def record_scan_progress(self, kind):
        if self.link_scan_id is None:
            self.link_scan_id = self.save_scan(kind, self.links.urls)
        else:
            operation = "Scan" if kind == "scanned" else "Partial"
            self.db.execute("UPDATE scans SET operation=?, urls=? WHERE id=?",
                            (operation, json.dumps(self.links.urls), self.link_scan_id))
            self.db.commit()

    def load_scan(self, key):
        scan = self.db.execute("SELECT * FROM scans WHERE id=?", (key,)).fetchone()
        if scan["capability"] == "Forums":
            self.forums.query.setText(scan["query"])
            self.forums.show_results(json.loads(scan["urls"]))
            self.status.setText(self.forums.summary.text())
            return
        tab = self.links
        tab.input.setPlainText("\n".join(json.loads(scan["inputs"])))
        urls = json.loads(scan["urls"])
        tab.query.setText(scan["query"])
        if scan["operation"] == "Check":
            tab.urls = urls
            tab.show_checked(json.loads(scan["supported"]))
        else:
            tab.show_scanned(urls)
        self.status.setText(tab.summary.text())

    def delete_scan(self, key):
        self.db.execute("DELETE FROM scans WHERE id=?", (key,))
        self.db.commit()
        self.populate_history()

    def trim_scans(self, capability, limit):
        self.db.execute("""
            DELETE FROM scans WHERE id IN (
                SELECT id FROM scans WHERE capability=? ORDER BY id DESC LIMIT -1 OFFSET ?
            )""", (capability, limit))
        self.db.commit()
        if self.capability == capability:
            self.populate_history()

    def clear_tab_history(self):
        if self.capability == "Search":
            self.trim_history(0)
        else:
            self.trim_scans(self.capability, 0)

    def history_panel(self):
        self.history_dock = QDockWidget("History", self)
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.history_limit = QSpinBox()
        self.history_limit.setRange(1, 10000)
        self.history_limit.setKeyboardTracking(False)
        self.history_limit.setValue(self.settings.value("history_limit", 20, type=int))
        self.history_limit.valueChanged.connect(self.set_history_limit)
        self.capability = "Search"
        self.clear_history = button("Clear history", self.clear_tab_history)
        self.history_filter = QLineEdit()
        self.history_filter.setPlaceholderText("Filter History")
        self.history_filter.setClearButtonEnabled(True)
        self.history_filter.textChanged.connect(self.filter_history)
        self.age_timer = QTimer(self)
        self.age_timer.timeout.connect(self.refresh_ages)
        self.age_timer.start(60000)
        self.history_list = QListWidget()
        self.history_list.setAlternatingRowColors(True)
        self.history_list.setResizeMode(QListWidget.Adjust)
        self.history_list.setMinimumWidth(self.history_list.fontMetrics().horizontalAdvance("0" * 40))
        self.history_list.setSelectionMode(QListWidget.NoSelection)
        self.history_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        results_header = QLabel("Results")
        results_header.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        age_header = QLabel("When")
        age_header.setAlignment(Qt.AlignCenter)
        self.results_width = results_header.fontMetrics().horizontalAdvance("Results") + 4
        self.age_width = age_header.fontMetrics().horizontalAdvance("11mo ago") + 4
        results_header.setFixedWidth(self.results_width)
        age_header.setFixedWidth(self.age_width)
        header = row(QLabel("Query / URL"), results_header, age_header)
        header.setContentsMargins(7, 0, 5, 0)
        header.setSpacing(4)
        header.setStretch(0, 1)
        self.history_button_width = self.clear_history.sizeHint().height()
        header.addSpacing(2 * self.history_button_width + 8)
        scrollbar = self.history_list.verticalScrollBar()
        scrollbar.rangeChanged.connect(lambda low, high: header.setContentsMargins(
            7, 0, 5 + (scrollbar.sizeHint().width() if high > low else 0), 0))
        layout.addLayout(header)
        layout.addWidget(self.history_list)
        layout.addWidget(self.history_filter)
        layout.addLayout(row(QLabel("History limit"), self.history_limit))
        layout.addWidget(self.clear_history)
        self.history_dock.setWidget(panel)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.history_dock)
        self.view_menu.addAction(self.history_dock.toggleViewAction())

    def setup_query_history(self):
        saved = self.settings.value("query_history", None)
        if saved is None:
            queries = [row["query"] for row in self.db.execute("""
                SELECT query FROM searches WHERE provider != ? AND query != ''
                GROUP BY query ORDER BY max(id) DESC""", (WEB,))]
        else:
            queries = json.loads(saved)
        self.query_history = QStringListModel(queries, self)
        self.search_completer = QCompleter(self.query_history, self)
        self.search_completer.setCaseSensitivity(Qt.CaseInsensitive)
        for field in (self.links.query, self.forums.query):
            completer = QCompleter(self.query_history, field)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
            field.setCompleter(completer)

    def save_queries(self, queries):
        self.query_history.setStringList(queries)
        self.settings.setValue("query_history", json.dumps(queries))

    def remember_query(self, query):
        if query:
            queries = [query] + [q for q in self.query_history.stringList() if q != query]
            self.save_queries(queries[:self.history_limit.value()])

    def set_history_limit(self, limit):
        self.settings.setValue("history_limit", limit)
        self.trim_history(limit)
        for capability in ("Links", "Forums"):
            self.trim_scans(capability, limit)

    def trim_history(self, limit):
        self.save_queries(self.query_history.stringList()[:limit])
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
                if self.capability == "Search":
                    self.history_list.takeItem(i)
        if self.search in ids:
            self.search = None
            self.grid.clear()
            self.update_actions()

    def image_providers(self):
        self.added_sites = {}
        self.providers_dock = QDockWidget("Providers", self)
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.sites = ProviderTable(["Site", "Last", "Supports"])
        header = self.sites.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        supports_width = header.sectionSizeHint(2)
        for column, width in enumerate((145, 85, supports_width)):
            self.sites.setColumnWidth(column, width)
        header.setStretchLastSection(True)
        self.sites.setSelectionMode(QTableWidget.SingleSelection)
        self.sites.setContextMenuPolicy(Qt.CustomContextMenu)
        self.sites.customContextMenuRequested.connect(self.provider_menu)
        self.sites.cellDoubleClicked.connect(
            lambda row, column: self.edit_provider(self.sites.item(row, 0).data(Qt.UserRole)))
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
        if self.sites.horizontalHeader().sortIndicatorSection() == 1:
            self.sites.apply_sort()

    def update_last_used_cell(self, site):
        used = self.settings.value(f"providers/{site}/last_used", "")
        if used in ("", "failing"):
            text = "Never" if used == "" else used
            key = (1, text)
        else:
            days = (date.today() - date.fromisoformat(used)).days
            text = "1 day ago" if days == 1 else f"{days} days ago"
            key = (0, days)
        item = self.added_sites[site].last_used
        item.setText(text)
        item.setData(Qt.UserRole, key)

    def set_last_used(self, site, used):
        self.settings.setValue(f"providers/{site}/last_used", used)
        self.update_last_used_cell(site)
        if self.sites.horizontalHeader().sortIndicatorSection() == 1:
            self.sites.apply_sort()

    def provider_menu(self, point):
        item = self.sites.itemAt(point)
        if item is not None:
            site = self.sites.item(item.row(), 0).data(Qt.UserRole)
            menu = QMenu()
            edit = menu.addAction("Edit provider")
            menu.addAction(self.added_sites[site].chrome)
            if menu.exec(self.sites.viewport().mapToGlobal(point)) == edit:
                self.edit_provider(site)

    def provider_settings(self, site):
        settings = {}
        name = self.catalog[site][0]
        if PROVIDERS[name].uses_browser_search and not PROVIDERS[name].visible and name != WEB:
            settings["chrome_verification"] = self.settings.value(
                f"providers/{site}/chrome_verification", False, type=bool)
        if name != WEB:
            settings["quote_queries"] = self.settings.value(
                f"providers/{site}/quote_queries", name not in UNQUOTED, type=bool)
        for key, (_, _, initial) in PROVIDER_FIELDS.items():
            if key == "index_interval" and (name == FAMOUSBOARD or name in FORUM_ONLY):
                initial = 3000
            settings[key] = self.settings.value(f"providers/{site}/{key}", initial, type=int)
        if name == IMAGEFAP:
            settings["perpage"] = self.settings.value(f"providers/{site}/perpage", 150, type=int)
        return settings

    def edit_provider(self, site):
        if site not in self.provider_tabs:
            page = QWidget()
            layout = QVBoxLayout(page)
            group = QGroupBox(site)
            form = QFormLayout(group)
            chrome = QToolButton()
            chrome.setDefaultAction(self.added_sites[site].chrome)
            form.addRow("Session", chrome)
            name = self.catalog[site][0]
            settings = self.provider_settings(site)
            if name != WEB:
                quotes = QCheckBox("Quote queries")
                quotes.setChecked(settings["quote_queries"])
                quotes.toggled.connect(
                    lambda checked: self.settings.setValue(f"providers/{site}/quote_queries", checked))
                form.addRow(quotes)
            if "chrome_verification" in settings:
                verify = QCheckBox("Allow verification in Chrome")
                verify.setToolTip("Start Chrome minimized so you can complete verification prompts during searches.")
                verify.setChecked(settings["chrome_verification"])
                verify.toggled.connect(
                    lambda checked: self.settings.setValue(f"providers/{site}/chrome_verification", checked))
                form.addRow(verify)
            if name == IMAGEFAP:
                sizes = QComboBox()
                sizes.setAccessibleName("Forums results per page")
                sizes.addItems([str(size) for size in PROVIDERS[name].page_sizes])
                sizes.setCurrentText(str(settings["perpage"]))
                sizes.currentTextChanged.connect(
                    lambda size: self.settings.setValue(f"providers/{site}/perpage", int(size)))
                form.addRow("Forums results per page", sizes)
            for key, (label, minimum, _) in PROVIDER_FIELDS.items():
                if key == "index_interval" and name in FORUM_ONLY:
                    label = "Minimum time between Forums search pages"
                elif key == "index_interval" and name in LINK_SCANNERS:
                    label = "Minimum time between thread pages"
                field = QSpinBox()
                field.setRange(minimum, 3600000)
                field.setSuffix(" ms")
                if minimum == 0:
                    field.setSpecialValueText("No limit")
                field.setValue(settings[key])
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
        if not self.links.provider_warning.isHidden():
            self.show_link_provider_warning()

    def insert_site(self, site):
        host = ProviderItem(site.removeprefix("www."))
        host.setData(Qt.UserRole, site)
        action = QAction("Open in Chrome", self)
        action.triggered.connect(lambda: self.open_browser(self.catalog[site][1], str(self.profiles.profile)))
        self.added_sites[site] = ProviderRow(host, QTableWidgetItem(), action)
        checked = self.settings.value("enabled/" + site, False, type=bool)
        host.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.sites.append_provider(self.catalog[site][0], site, host, self.added_sites[site].last_used)
        self.update_last_used_cell(site)
        if self.sites.horizontalHeader().sortIndicatorSection() != -1:
            self.sites.apply_sort()
        self.sites.setCurrentItem(host)

    def toggle_site(self, item):
        if item.column() != 0:
            return
        site = item.data(Qt.UserRole)
        self.settings.setValue("enabled/" + site, item.checkState() == Qt.Checked)
        if not self.links.provider_warning.isHidden():
            self.show_link_provider_warning()
        if PROVIDERS[self.catalog[site][0]].supports_search:
            self.refresh_providers()
        if PROVIDERS[self.catalog[site][0]].supports_forums:
            self.refresh_session()

    def enabled_forums(self):
        return {site: self.catalog[site][0] for site, row in self.added_sites.items()
                if row.host.checkState() == Qt.Checked and PROVIDERS[self.catalog[site][0]].supports_forums}

    def refresh_providers(self):
        previous = self.provider.currentData()
        self.provider.blockSignals(True)
        self.provider.clear()
        self.provider.addItem(self.ALL_PROVIDERS, "")
        self.enabled.clear()
        for site, provider in self.added_sites.items():
            if PROVIDERS[self.catalog[site][0]].supports_search and provider.host.checkState() == Qt.Checked:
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

    def sync_query(self, text):
        if self.web_mode and self.sender() is self.query:
            return
        for field in (self.query, self.links.query, self.forums.query):
            if field is self.query and self.web_mode:
                continue
            if field.text() != text:
                field.setText(text)

    def switch(self):
        hosts = self.selected_hosts()
        self.web_mode = len(hosts) == 1 and self.enabled[hosts[0]][0] == WEB
        self.result_web = self.web_mode
        self.only_links.setVisible(self.web_mode)
        self.query.setPlaceholderText("URL" if self.web_mode else "Query")
        self.query.setCompleter(None if self.web_mode else self.search_completer)
        self.query.setText(self.enabled[hosts[0]][1] if self.web_mode else self.links.query.text())
        self.visit.setText("Open" if self.web_mode else "Search")
        self.index.setVisible(len(hosts) == 1 and self.enabled[hosts[0]][0] not in AUTOMATIC)
        self.search = None
        self.grid.clear()
        self.history.setCurrentIndex(-1)
        self.refresh_session()
        self.update_actions()

    def refresh_session(self):
        query = self.query.text().strip()
        hosts = self.selected_hosts()
        allowed = not self.web_mode or urlsplit(query).hostname in hosts
        ready = (self.profiles.profile / "Local State").is_file()
        self.forums.controls(self.busy, ready and bool(self.enabled_forums()))
        self.visit.setEnabled(bool(hosts and allowed and query and ready and not self.busy))

    def controls(self, busy):
        self.busy = busy
        for provider in self.added_sites.values():
            provider.chrome.setEnabled(not busy)
        for widget in (self.provider, self.query, self.limit, self.total_limit, self.history, self.choose, self.path,
                       self.folder_format,
                       self.resolve_conflicts, self.replace_spaces, self.space_replacement, self.remove_non_alphanumeric,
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
        self.only_links.setVisible(self.web_mode)
        self.update_actions()
        self.query.setFocus()

    def add_search_choice(self, search, position):
        text = f"{search['query']} — {search['created']}"
        self.history.insertItem(position, text, search["id"])
        self.history.setItemData(position, search["query"], Qt.UserRole + 1)

    def add_search(self, search, position=0):
        self.add_search_choice(search, position)
        if self.capability == "Search":
            count = self.db.execute("SELECT count(*) FROM images WHERE search_id=?", (search["id"],)).fetchone()[0]
            self.add_search_row(search, count, position)

    def add_search_row(self, search, count, position):
        key = search["id"]
        self.add_history_row(search["query"], search["created"],
                             count, position, lambda: self.load_search(self.history.findData(key)),
                             lambda: self.delete_searches({key}))

    def add_history_row(self, title, created, count, position, on_load, on_delete):
        text = f"{title} — {created}"
        item = QListWidgetItem()
        item.setData(Qt.UserRole, title)
        self.history_list.insertItem(position, item)
        item.setHidden(self.history_filter.text().casefold() not in title.casefold())
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(6, 2, 4, 2)
        layout.setSpacing(4)
        layout.addWidget(HistoryLabel(title, text), 1)
        results = QLabel(f"{count:,}")
        results.setObjectName("results")
        results.setAccessibleName("Results")
        results.setToolTip("Results")
        results.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        results.setFixedWidth(self.results_width)
        layout.addWidget(results)
        age = QLabel(time_ago(created))
        age.setObjectName("age")
        age.setAlignment(Qt.AlignCenter)
        age.setToolTip(created)
        age.setFixedWidth(self.age_width)
        layout.addWidget(age)
        load = button("", on_load)
        load.setIcon(self.style().standardIcon(QStyle.SP_DialogOpenButton))
        load.setAccessibleName("Load")
        load.setToolTip(f"Load {self.capability} results")
        delete = button("", on_delete)
        delete.setIcon(self.style().standardIcon(QStyle.SP_TrashIcon))
        delete.setAccessibleName("Delete")
        delete.setToolTip("Delete from history. Downloaded files are kept.")
        for action in (load, delete):
            action.setFixedWidth(self.history_button_width)
            layout.addWidget(action)
        item.setSizeHint(QSize(0, widget.sizeHint().height()))
        self.history_list.setItemWidget(item, widget)

    def update_history_load(self):
        self.load_history.setEnabled(not self.busy and self.history.currentIndex() >= 0)

    def load_search(self, position):
        self.tabs.setCurrentWidget(self.search_tab)
        self.history.setCurrentIndex(position)
        self.query.setText(self.history.itemData(position, Qt.UserRole + 1))
        self.search = self.history.itemData(position)
        self.grid.clear()
        self.result_web = self.db.execute("SELECT provider FROM searches WHERE id=?", (self.search,)).fetchone()[0] == WEB
        self.only_links.setVisible(self.result_web)
        for image in self.db.execute("SELECT * FROM images WHERE search_id=? ORDER BY id", (self.search,)):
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
        item.setData(Qt.UserRole + 3, self.result_web and image["linked"])
        self.grid.addItem(item)
        self.filter_image(item)
        if image["saved"]:
            self.mark_saved(item, image["saved"])

    def filter_image(self, item):
        width, height = item.data(Qt.UserRole + 2)
        visible = self.width_filter.matches(width) and self.height_filter.matches(height)
        if self.result_web and self.only_links.isChecked():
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
        self.links.controls(self.busy, bool(folder))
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

    def connect_worker(self, process):
        process.readyReadStandardOutput.connect(lambda: self.events(process))
        process.readyReadStandardError.connect(lambda: self.stderr(process))
        process.finished.connect(lambda code: self.flush_stderr(process))
        process.finished.connect(self.worker_finished)

    def start(self, **job):
        self.action = job["action"]
        self.job_started = monotonic()
        if self.action == "visit":
            self.active_site = None
            self.unvisited = self.selected_hosts()
            self.visit_count = 0
            self.visit_stderr = ""
        self.stopping = False
        self.controls(True)
        self.activity_dock.show()
        self.progress.setRange(0, 0)
        self.progress.show()
        if self.action == "scan_links":
            self.progress.setRange(0, len(job["links"]))
            self.progress.setValue(0)
            self.progress.setFormat("%v / %m URLs complete (%p%)")
            self.progress_text.setText("Starting scan…")
            self.progress_text.show()
        if self.action == "download":
            job["threads"] = self.download_threads.value()
            job["threads_per_host"] = self.threads_per_host.value()
        if self.action in ("download", "download_links"):
            job["resolve_conflicts"] = self.resolve_conflicts.isChecked()
            job["names"] = dict(
                space_replacement=self.space_replacement.text() if self.replace_spaces.isChecked() else None,
                remove_non_alphanumeric=self.remove_non_alphanumeric.isChecked(),
            )
            self.progress.setRange(0, self.total)
            self.progress.setValue(0)
        if self.action in ("visit", "download"):
            job["profile"] = str(self.profiles.profile)
            sites = self.added_sites
            if self.action == "download":
                sites = [row[0] for row in self.db.execute("""
                    SELECT site FROM searches WHERE id=? AND provider != ?
                    UNION SELECT o.site FROM image_origins o JOIN images i ON i.id=o.image_id
                    WHERE i.search_id=?""", (self.search, ENABLED, self.search))]
            job["providers"] = {site: self.provider_settings(site) for site in sites}
            self.meter = ActivityMeter(self.progress_text, self.total if self.action == "download" else None)
            self.progress_text.show()
        self.log(f"[{self.action}] Started - {self.status.text()}")
        self.exit_code = 0
        self.remaining = 1
        if self.action == "download_links":
            threads = self.download_threads.value()
            per_host = self.threads_per_host.value()
            links = job.pop("links")
            self.link_queue = LinkQueue(links, threads, per_host)
            self.remaining = self.link_queue.workers
            hosts = link_directories(links, job.pop("folder"), job.pop("folder_format"),
                                     job.pop("query"), NameOptions(**job["names"]))
            job["directories"] = {host: str(path) for host, path in hosts.items()}
            job["providers"] = {host: self.provider_settings(site) for host in hosts
                                if (site := link_site(host))}
            self.link_failures = 0
            self.link_count = 0
            self.files_saved = self.files_skipped = 0
            self.link_started = monotonic()
            self.link_samples = deque([(self.link_started, 0)])
            self.progress.setFormat("%v / %m links")
            self.progress_text.show()
            self.link_activity.show()
            self.link_directories = set()
            for _ in range(self.remaining - 1):
                process = QProcess(self)
                self.connect_worker(process)
                self.extra_workers.append(process)
            self.log(f"[gallery-dl] links={self.total} hosts={len(hosts)} "
                     f"workers={self.remaining}/{threads} per_host={per_host}")
            self.link_activity.clear()
            for process in [self.process, *self.extra_workers]:
                process.worker_number = self.link_activity.count() + 1
                self.link_activity.addItem("")
                self.start_worker(process, job)
                self.assign_link(process)
            self.link_activity.setFixedHeight(self.link_activity.sizeHintForRow(0) * min(self.remaining, 3)
                                              + 2 * self.link_activity.frameWidth())
            self.refresh_link_progress()
            self.link_timer.start()
        else:
            self.start_worker(self.process, job)

    def assign_link(self, process):
        process.sleep_until = 0
        url = self.link_queue.take()
        if url is None:
            # Only a worker already on a capped host can free its next slot.
            process.detail = "Finished"
            process.closeWriteChannel()
            return
        process.last_activity = monotonic()
        process.detail = f"Starting {url}"
        process.write((json.dumps(url) + "\n").encode())

    def start_worker(self, process, job):
        process.decoder = codecs.getincrementaldecoder("utf-8")()
        process.stderr_tail = ""
        if hasattr(sys, "frozen"):
            process.start(str(Path(sys.executable).with_name("ImageGopherWorker.exe")), [])
        else:
            process.start(sys.executable, ["-X", "utf8", "-u", "-m", "imagegopher.worker"])
        process.write((json.dumps(dict(job, root=str(self.root))) + "\n").encode())

    def stop_job(self):
        self.stopping = True
        self.stop.setEnabled(False)
        self.links.stop.setEnabled(False)
        self.forums.stop.setEnabled(False)
        for process in [self.process, *self.extra_workers]:
            process.kill()

    def missing_link_providers(self):
        links = self.links.selected() if self.links.results.rowCount() else self.links.inputs
        return self.disabled_link_sites(links)

    def disabled_link_sites(self, links):
        sites = {link_site(QUrl(url).host()) for url in links}
        return [site for site in self.catalog if site in sites
                and (site not in self.added_sites or self.added_sites[site].host.checkState() != Qt.Checked)]

    def detect_link_providers(self):
        if self.settings.value("providers/auto_enable_links", False, type=bool):
            self.enable_link_providers()
        else:
            self.show_link_provider_warning()

    def show_link_provider_warning(self):
        sites = self.missing_link_providers()
        self.links.provider_warning.setVisible(bool(sites))
        if sites:
            self.links.provider_message.setText(
                f"Downloads skip links from missing or disabled providers: {', '.join(sites)}. "
                "Other selected links will still download.")
        else:
            self.links.auto_enable.setChecked(False)

    def enable_link_providers(self):
        if self.links.auto_enable.isChecked():
            self.settings.setValue("providers/auto_enable_links", True)
        self.links.provider_warning.hide()
        self.links.auto_enable.setChecked(False)
        for site in self.missing_link_providers():
            if site not in self.added_sites:
                self.add_site(site)
            self.added_sites[site].host.setCheckState(Qt.Checked)

    def start_search_forums(self):
        self.forum_sites = self.enabled_forums()
        providers = {name: self.provider_settings(site) for site, name in self.forum_sites.items()}
        self.forums.reset()
        self.remember_query(self.forums.query.text().strip())
        self.done = ""
        self.status.setText(f"Searching {', '.join(providers)}…")
        self.start(action="search_forums", providers=providers, query=self.forums.keyword(),
                   profile=str(self.profiles.profile))

    def send_to_links(self, urls):
        existing = set(self.links.inputs)
        additions = [url for url in urls if url not in existing]
        if additions:
            self.links.input.appendPlainText("\n".join(additions))
        self.tabs.setCurrentWidget(self.links)

    def start_scan_links(self, links):
        self.done = ""
        self.link_scan_id = None
        self.links.show_scanned([])
        self.status.setText(f"Scanning {len(links)} URLs…")
        providers = {self.catalog[site][0]: self.provider_settings(site) for site, row in self.added_sites.items()
                     if row.host.checkState() == Qt.Checked and PROVIDERS[self.catalog[site][0]].supports_links}
        self.start(action="scan_links", links=links, profile=str(self.profiles.profile), providers=providers)

    def start_check_links(self, links):
        self.done = ""
        self.status.setText(f"Checking {len(links)} links…")
        self.start(action="check_links", links=links)

    def start_download_links(self, links):
        selected = len(links)
        disabled = set(self.disabled_link_sites(links))
        if disabled:
            self.show_link_provider_warning()
            links = [url for url in links if link_site(QUrl(url).host()) not in disabled]
            self.log(f"Skipped {selected - len(links)} of {selected} selected links. "
                     f"Missing or disabled providers: {', '.join(sorted(disabled))}")
            if not links:
                self.status.setText("All selected links have missing or disabled providers.")
                return
        self.done = ""
        self.total = len(links)
        self.status.setText(f"Downloading links 0 / {self.total}")
        query = self.links.query.text().strip()
        self.remember_query(query)
        self.start(action="download_links", links=links, query=query, folder=self.path.text(),
                   folder_format=self.folder_format.text())

    def start_visit(self):
        self.status.setText(f"Searching {self.provider.currentText()}…")
        self.done = ""
        query = self.query.text().strip()
        if not self.web_mode:
            self.remember_query(query)
        jobs = []
        for host in self.selected_hosts():
            name, url = self.enabled[host]
            jobs.append((name, url if name == WEB and not self.web_mode else query))
        self.start(action="visit", jobs=jobs, query=query, limit=self.limit.value(),
                   total_limit=self.total_limit.value())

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

    def refresh_link_progress(self):
        now = monotonic()
        minutes, seconds = divmod(int(now - self.link_started), 60)
        stats = (
            f"{self.files_saved:,} saved - {self.files_skipped:,} skipped - "
            f"{self.link_failures} failed links - {minutes:02}:{seconds:02}")
        self.link_samples.append((now, self.link_count))
        while self.link_samples[1][0] <= now - 30:
            self.link_samples.popleft()
        since, previous = self.link_samples[0]
        if now > since:
            rate = (self.link_count - previous) / (now - since)
            stats += f" - {rate:.2f} links/s"
            if rate:
                remaining = (self.total - self.link_count) / rate
                stats += f" - ETA {tqdm.format_interval(round(remaining))}"
        self.progress_text.setText(stats)
        for i, process in enumerate([self.process, *self.extra_workers]):
            idle = int(now - process.last_activity)
            detail = process.detail
            if process.sleep_until > now:
                remaining = ceil(process.sleep_until - now)
                detail = f"{process.sleep_reason} pause - {remaining}s left - {detail}"
            elif idle >= 3 and process.state() == QProcess.Running:
                detail = f"{detail} - No update for {idle}s"
            item = self.link_activity.item(i)
            item.setText(f"Worker {i + 1} - {detail}")
            item.setToolTip(detail)

    def link_activity_event(self, process, kind, data):
        process.last_activity = monotonic()
        if kind == "link_start":
            number, url = data
            process.link_url = url
            process.requests = 0
            process.log_context = f"[worker={process.worker_number} item={number}]"
            process.warnings = process.errors = 0
            process.saved = process.skipped = 0
            process.detail = f"Extracting {url}"
            self.log(f"{process.log_context} Extracting - {url}")
        elif kind == "extract_request":
            process.requests += 1
            process.detail = f"Request #{process.requests} to {data[0]} - {process.link_url}"
        elif kind == "extract_response":
            process.detail = f"Processing response #{process.requests} - {process.link_url}"
        elif kind == "extract_sleep":
            reason, process.sleep_until = data
            process.sleep_reason = "API" if reason == "api" else reason.capitalize()
        elif kind == "extract_resume":
            process.sleep_until = 0
        elif kind == "file_start":
            process.filename = Path(data[0]).name
            process.detail = f"Downloading {process.filename}"
        elif kind == "file_progress":
            total, received, speed = data
            size = f"{received / 1048576:.2f} MiB"
            if total:
                size += f" of {total / 1048576:.2f} MiB ({received * 100 // total}%)"
            process.detail = f"{size} - {speed / 1024:,.0f} KiB/s - {process.filename}"
        elif kind == "file_saved":
            self.files_saved += 1
            process.saved += 1
            process.detail = f"Saved {Path(data[0]).name}"
        elif kind == "file_skipped":
            self.files_skipped += 1
            process.skipped += 1
            process.detail = f"Skipped {Path(data[0]).name}"

    def events(self, process):
        while process.canReadLine():
            kind, *data = json.loads(bytes(process.readLine()))
            if kind == "log":
                self.log(data[0])
            elif kind == "diagnostic":
                level, source, message = data
                process.last_activity = monotonic()
                summary = message.partition("\n")[0]
                if process.requests:
                    summary += f" - Request #{process.requests:,}"
                process.detail = f"{summary} - {process.link_url}"
                if level >= logging.ERROR:
                    process.errors += 1
                else:
                    process.warnings += 1
                for line in message.splitlines():
                    logger.log(level, "%s [%s] %s", process.log_context, source, line)
            elif kind == "verification":
                pid, host = data
                self.log(f"{host} needs verification in Chrome.")
                self.verification.show_for(pid, host, f"Complete the verification prompt for {host} in Chrome.")
            elif kind in ("google_verification", "yandex_verification", "forum_verification", "scrolller_verification"):
                provider, instruction = {
                    "google_verification": ("Google Images", "Complete Google's prompt in Chrome."),
                    "yandex_verification": ("Yandex Images", "Complete Yandex's prompt in Chrome."),
                    "forum_verification": (FAMOUSBOARD, "Complete the CAPTCHA in Chrome, then click Search Now."),
                    "scrolller_verification": (SCROLLLER, "Complete Scrolller's human verification in Chrome."),
                }[kind]
                self.log(f"{provider} needs verification in Chrome.")
                self.verification.show_for(data[0], provider, instruction)
            elif kind in ("verified", "google_verified", "yandex_verified", "forum_submitted", "scrolller_verified"):
                self.verification.close()
            elif kind == "forums":
                self.forums.append_results(data[0])
                self.done = self.forums.summary.text()
            elif kind == "scan_progress":
                completed, total, pages, checked, supported = data
                self.progress.setMaximum(total)
                self.progress.setValue(completed)
                detail = f"URL {completed + 1}/{total}"
                if pages:
                    detail += f" - {pages:,} {'page' if pages == 1 else 'pages'} scanned"
                self.progress_text.setText(f"{detail} - {checked:,} unique links checked - {supported:,} supported")
            elif kind == "scan_links_batch":
                self.links.append_scanned(data[0])
                self.record_scan_progress(kind)
            elif kind == "unlisted_hosts":
                self.log("Links without provider settings: " + ", ".join(data[0]))
            elif kind == "scanned":
                self.progress.setValue(self.progress.maximum())
                self.progress_text.setText(self.links.summary.text())
                self.record_scan_progress(kind)
            elif kind == "checked":
                self.links.show_checked(data[0])
                self.save_scan(kind, data[0])
                self.done = self.links.summary.text()
            elif kind in ("link_start", "extract_request", "extract_response", "extract_sleep",
                          "extract_resume", "file_start", "file_progress", "file_saved", "file_skipped"):
                self.link_activity_event(process, kind, data)
            elif kind == "link_complete":
                number, url, status, elapsed = data
                site = link_site(urlsplit(url).hostname)
                if site in self.added_sites:
                    self.set_last_used(site, date.today().isoformat())
                outcome = "Failed" if status else "Completed"
                process.detail = (f"{outcome} - elapsed={elapsed:.3f}s saved={process.saved} "
                                  f"skipped={process.skipped} warnings={process.warnings} "
                                  f"errors={process.errors} exit={status} - {url}")
                logger.log(logging.ERROR if status else logging.INFO, "%s %s", process.log_context, process.detail)
                self.link_count += 1
                self.link_queue.complete(url)
                if not self.stopping:
                    self.assign_link(process)
                if status:
                    self.link_failures += 1
                self.progress.setValue(self.link_count)
                self.done = (f"Processed {self.link_count} of {self.total} links - Failed {self.link_failures}"
                             f" - {self.files_saved} files saved - {self.files_skipped} skipped")
                self.status.setText(self.done)
            elif kind == "provider":
                self.active_site = data[0]
                self.document_status = None
                self.unvisited.remove(self.active_site)
                self.status.setText(f"Searching {data[0]}…")
                self.log(self.status.text())
            elif kind == "document_status":
                self.document_status = data[0]
            elif kind == "provider_complete":
                self.set_last_used(data[0], date.today().isoformat())
                self.active_site = None
            elif kind == "directory":
                if self.action == "download_links":
                    if data[0] in self.link_directories:
                        continue
                    self.link_directories.add(data[0])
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
                self.result_web = self.web_mode
                self.only_links.setVisible(self.result_web)
                self.grid.clear()
                self.update_actions()
            elif kind == "image":
                self.visit_count += 1
                self.meter.update()
                image = self.db.execute("SELECT * FROM images WHERE id=?", data).fetchone()
                self.add_image(image)
                if self.capability == "Search":
                    entry = self.history_list.itemWidget(self.history_list.item(0))
                    entry.findChild(QLabel, "results").setText(f"{self.grid.count():,}")
                self.log(f"Indexed {self.grid.count()} - {image['url']}")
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
                    self.log(f"Skipped ({data[1]}) - {data[2]}")
                self.status.setText(f"Downloading {self.total - len(self.pending)} / {self.total}")
            elif kind == "downloaded":
                self.done = f"Saved {self.total - self.skipped} to {data[0]}"
                if self.skipped:
                    self.done += f" - Skipped {self.skipped}"

    def log(self, text):
        logger.info(text)

    def stderr(self, process):
        text = process.decoder.decode(bytes(process.readAllStandardError()))
        if self.action == "visit":
            self.visit_stderr += text
        *lines, process.stderr_tail = (process.stderr_tail + text).split("\n")
        for line in lines:
            self.log_stderr(process, line.rstrip("\r"))

    def flush_stderr(self, process):
        tail = process.stderr_tail + process.decoder.decode(b"", final=True)
        if tail:
            self.log_stderr(process, tail)

    def log_stderr(self, process, line):
        source = f"worker={process.worker_number}" if self.action == "download_links" else self.action
        logger.warning("[%s] [stderr] %s", source, line)

    def worker_finished(self, code):
        self.exit_code |= code
        self.remaining -= 1
        if self.remaining:
            return
        for process in self.extra_workers:
            process.deleteLater()
        self.extra_workers.clear()
        self.finished(self.exit_code)

    def finished(self, code):
        if self.action == "search_forums" and self.done:
            self.db.execute("""
                INSERT INTO scans(capability, operation, query, inputs, urls)
                VALUES('Forums', ?, ?, ?, ?)""",
                (", ".join(self.forum_sites.values()), self.forums.query.text().strip(),
                 json.dumps(list(self.forum_sites)), json.dumps(self.forums.entries)))
            self.trim_scans("Forums", self.history_limit.value())
        if self.action == "scan_links":
            self.links.show_scanned(self.links.urls)
            self.detect_link_providers()
            self.done = self.links.summary.text()
            if self.capability == "Links":
                self.populate_history()
        if self.action == "download_links":
            self.link_timer.stop()
            del self.link_queue
            self.link_activity.hide()
        if self.action in ("scan_links", "download_links"):
            self.progress.resetFormat()
        if self.meter is not None:
            self.log(str(self.meter))
            self.meter.close()
            self.meter = None
        self.progress.hide()
        self.progress_text.hide()
        self.stop.setEnabled(False)
        self.links.stop.setEnabled(False)
        self.forums.stop.setEnabled(False)
        if self.action == "visit":
            self.trim_history(self.history_limit.value())
        self.controls(False)
        if self.action == "scan_links" and (self.stopping or code):
            reason = "Stopped" if self.stopping else f"Worker exit code {code}"
            self.status.setText(f"{reason} - {len(self.links.urls)} supported links retained")
        elif self.stopping:
            self.status.setText("Stopped")
        elif self.action == "visit" and code:
            # Playwright preview requests bypass the page's document response events.
            http_error = re.search(r"APIRequestContext\.get: (401|404)\b", self.visit_stderr)
            if self.active_site and self.document_status not in (401, 404) and not http_error:
                self.set_last_used(self.active_site, "failing")
            location = f" at {self.active_site}" if self.active_site else ""
            self.status.setText(f"Search stopped{location} - {self.visit_count} indexed - Worker exit code {code}")
            if self.unvisited:
                self.log("Not searched: " + ", ".join(self.unvisited))
        elif self.action == "download" and code:
            saved = self.total - len(self.pending) - self.skipped
            self.status.setText(f"Download stopped - {saved} saved - {self.skipped} skipped - "
                                f"{len(self.pending)} pending - Worker exit code {code}")
        elif self.action == "download_links" and code:
            self.status.setText(f"{self.done} - Worker exit code {code}")
        else:
            self.status.setText(self.done if code == 0 else f"Worker exit code {code}")
        elapsed = monotonic() - self.job_started
        logger.log(logging.ERROR if code and not self.stopping else logging.INFO,
                   "[%s] Finished - elapsed=%.3fs exit=%d - %s", self.action, elapsed, code, self.status.text())
        if self.action == "scan_links" and not self.stopping and self.links.auto_download.isChecked():
            if self.links.download.isEnabled():
                self.links.download.click()
            elif self.links.urls and not self.links.has_folder:
                self.status.setText("Choose a download folder, then click Download.")

    def closeEvent(self, event):
        if self.temporary_profile is None:
            self.settings.setValue("geometry", self.saveGeometry())
            self.settings.sync()
        for process in [self.process, *self.extra_workers]:
            process.close()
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
