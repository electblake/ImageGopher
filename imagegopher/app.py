import codecs
import json
import logging
import re
import shutil
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from math import ceil
from mmap import mmap
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from platformdirs import user_config_path
from PySide6.QtCore import (
    QPoint, QProcess, QRegularExpression, QSettings, QSignalBlocker, QSize, QStringListModel, Qt, QTimer, QUrl, Signal,
)
from PySide6.QtGui import QIconEngine, QPen, QRegularExpressionValidator
from PySide6.QtGui import QColor, QPainter, QAction, QActionGroup, QDesktopServices, QFontDatabase, QIcon, QPixmap
from PySide6.QtWidgets import (
    QSizePolicy, QStyle, QStyledItemDelegate,
    QMainWindow, QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView, QInputDialog, QGroupBox,
    QApplication, QComboBox, QCompleter, QDialog, QDockWidget, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QSpinBox,
    QCheckBox, QFormLayout, QMenu, QMessageBox, QTabBar, QToolButton, QVBoxLayout, QWidget,
)

import qt_themes
from superqt import QRangeSlider

from .about import AboutDialog
from .backend.yt_dlp import video_providers
from .library import ROOT, library
from .links import ForumsTab, LinksTab, selection_buttons
from .outputs import LinkQueue, NameOptions, image_domain, link_directories
from .progress import QueueRow
from .provider import (AUTOMATIC, DIRECT_MP4, ENABLED, FAMOUSBOARD, FORUM_ONLY, IMAGEFAP, KAGI,
                       SCROLLLER, SITES, UNQUOTED, WEB)
from .provider.registry import LINK_NAMES, LINK_SCANNERS, PROVIDERS, link_site
from .tasks import CLEARED, PAUSED
from .thumbnails import SAVED_ROLE, ThumbnailGrid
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


class RestoreIcon(QIconEngine):
    def clone(self):
        return RestoreIcon()

    def pixmap(self, size, mode, state):
        pixmap = QPixmap(size)
        pixmap.fill(Qt.transparent)
        with QPainter(pixmap) as painter:
            self.paint(painter, pixmap.rect(), mode, state)
        return pixmap

    def paint(self, painter, rect, mode, state):
        painter.save()
        painter.translate(rect.topLeft())
        painter.scale(rect.width() / 20, rect.height() / 20)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QApplication.palette().buttonText(), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawArc(3, 2, 16, 16, 195 * 16, 315 * 16)
        painter.drawPolyline([QPoint(2, 3), QPoint(2, 8), QPoint(7, 8)])
        painter.drawPolyline([QPoint(11, 6), QPoint(11, 10), QPoint(14, 12)])
        painter.restore()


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


class ActivityOutput(QPlainTextEdit):
    def resizeEvent(self, event):
        scrollbar = self.verticalScrollBar()
        following = scrollbar.value() == scrollbar.maximum()
        super().resizeEvent(event)
        if following:
            scrollbar.setValue(scrollbar.maximum())


class ActivityHandler(logging.Handler):
    def __init__(self, message):
        super().__init__()
        self.message = message
        self.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d [%(levelname)s] %(message)s",
                                            "%Y-%m-%d %H:%M:%S"))

    def emit(self, record):
        self.message.emit(self.format(record))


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
    jobs: dict[str, QTableWidgetItem]
    results: QTableWidgetItem

    def enabled(self, job):
        return job in self.jobs and self.jobs[job].checkState() == Qt.Checked


JOBS = ("Search", "Links", "Forums", "Videos")
SITE_ROLE = Qt.UserRole + 5
SEARCH_IMAGES = """SELECT i.*, CASE WHEN s.provider=? THEN o.site ELSE s.site END AS origin
                   FROM images i JOIN searches s ON i.search_id=s.id
                   LEFT JOIN image_origins o ON o.image_id=i.id"""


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


def supported_jobs(name):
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
    return workflows


def catalog_items(name, site, first, second):
    workflows = supported_jobs(name)
    supports = QTableWidgetItem()
    supports.setData(Qt.UserRole, workflows)
    supports.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
    supports.setData(Qt.AccessibleTextRole, ", ".join(workflows))
    details = f"{name}\n{site}\nSupports: {', '.join(workflows)}"
    for item in (first, second, supports):
        item.setToolTip(details)
    return first, second, supports


class ProviderItem(QTableWidgetItem):
    def __lt__(self, other):
        return self.sort_key < other.sort_key


class ProviderTable(QTableWidget):
    def __init__(self, labels):
        super().__init__(0, len(labels))
        self.setHorizontalHeaderLabels(labels)
        self.catalog = "Supports" in labels
        if self.catalog:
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

    def append_provider(self, first, *cells):
        row = self.rowCount()
        self.insertRow(row)
        first.position = self.next_position
        self.next_position += 1
        self.setItem(row, 0, first)
        for column, item in enumerate(cells, 1):
            if item is not None:
                self.setItem(row, column, item)

    def apply_sort(self):
        header = self.horizontalHeader()
        column = header.sortIndicatorSection()
        # Sort through the first item so icon and button columns can supply keys too.
        for row in range(self.rowCount()):
            first = self.item(row, 0)
            if column == -1:
                first.sort_key = first.position
            elif not self.catalog and column >= 2:
                item = self.item(row, column)
                if column == 6:
                    first.sort_key = item.data(Qt.DisplayRole)
                else:
                    first.sort_key = item.checkState().value if item else -1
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
        self.table.append_provider(*catalog_items(name, site, ProviderItem(name), hostname))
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
        self.resize(1400, 960)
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
        self.clear = button("Clear", self.clear_search)
        self.query.returnPressed.connect(self.visit.click)
        self.index = button("Index", self.proceed)
        self.index.hide()
        body.addLayout(row(self.provider, self.query, QLabel("Limit per site"), self.limit,
                           QLabel("Limit"), self.total_limit, self.visit, self.clear, self.index))
        self.search = None
        self.heading = QLabel()
        self.download = button("Download", self.start_download)
        self.only_links = QCheckBox("Only links")
        self.only_links.toggled.connect(self.filter_images)
        self.width_filter = DimensionFilter("Width")
        self.height_filter = DimensionFilter("Height")
        for dimension in (self.width_filter, self.height_filter):
            body.addWidget(dimension)
            dimension.changed.connect(self.filter_images)
        self.grid = ThumbnailGrid()
        self.search_counts = Counter()
        self.layout_mode = QComboBox()
        self.layout_mode.setAccessibleName("Thumbnail layout")
        self.layout_mode.addItems(["Grid", "Masonry"])
        self.layout_mode.currentTextChanged.connect(self.grid.set_layout)
        self.select_mode = QCheckBox("Selection Mode")
        self.select_mode.toggled.connect(self.grid.set_select_mode)
        controls = row(self.layout_mode, self.select_mode)
        self.select_all, self.select_none, self.invert_selection = selection_buttons(
            controls, self.grid.selectAll, self.grid.clearSelection, self.grid.invert_selection)
        controls.addStretch()
        controls.addWidget(self.only_links)
        controls.addWidget(self.heading)
        controls.addWidget(self.download)
        body.addLayout(controls)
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
        self.forums = ForumsTab(self.settings)
        self.tabs.addTab(self.forums, "Forums")
        self.forums.search.clicked.connect(self.start_search_forums)
        self.forums.send_requested.connect(self.send_to_links)
        self.setCentralWidget(self.tabs)
        self.status = QLabel()
        self.statusBar().addWidget(self.status, 1)

        self.image_providers()
        self.links.input.textChanged.connect(self.detect_link_providers)
        self.history_panel()
        self.grid.model().modelReset.connect(self.reset_counts)
        self.links.results.counts_changed.connect(self.show_counts)
        self.forums.results.counts_changed.connect(self.show_counts)
        self.setup_query_history()
        self.downloads_panel()
        self.profiles = BrowserProfiles(self)
        self.profiles.setObjectName("browserProfiles")
        self.addDockWidget(Qt.RightDockWidgetArea, self.profiles)
        self.view_menu.addAction(self.profiles.toggleViewAction())
        self.profiles.open_requested.connect(lambda path: self.open_browser("about:blank", path))
        self.activity_panel()
        self.resizeDocks([self.providers_dock, self.downloads_dock], [555, 280], Qt.Horizontal)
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

        self.verification = VerificationDialog(self)
        self.discovery.process.finished.connect(self.verification.close)
        self.provider.currentIndexChanged.connect(self.switch)
        self.query.textChanged.connect(self.sync_query)
        self.links.query.textChanged.connect(self.sync_query)
        self.forums.query.textChanged.connect(self.refresh_session)
        self.query.textChanged.connect(self.refresh_session)
        self.busy = False
        self.index.setEnabled(False)
        self.profiles.changed.connect(self.refresh_session)
        self.profiles.changed.connect(self.update_actions)
        self.trim_history(self.history_limit.value())
        self.populate_history()
        self.refresh_providers()
        self.controls(False)
        if not no_profile and self.settings.contains("geometry"):
            self.restoreGeometry(self.settings.value("geometry"))
        if not no_profile and self.settings.contains("dockState"):
            self.restoreState(self.settings.value("dockState"))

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
        self.activity_dock.setObjectName("activity")
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.waiting = []
        self.completed_jobs = 0
        self.jobs = QueueRow(layout, self.pause_jobs, self.stop_jobs, self.clear_jobs)
        self.discovery = Job(self, layout)
        self.transfer = Job(self, layout)
        self.slots = (self.discovery, self.transfer)
        self.link_activity = QListWidget()
        self.link_activity.setAccessibleName("gallery-dl workers")
        self.link_activity.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.link_activity.setUniformItemSizes(True)
        self.link_activity.hide()
        layout.addWidget(self.link_activity)
        self.link_timer = QTimer(self)
        self.link_timer.setInterval(250)
        self.link_timer.timeout.connect(self.transfer.refresh_link_progress)
        self.output = ActivityOutput(readOnly=True)
        self.output.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.output.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.activity_message.connect(self.output.appendPlainText)
        self.activity_handler = ActivityHandler(self.activity_message)
        logger.addHandler(self.activity_handler)
        scrollbar = self.output.verticalScrollBar()
        follow = button("Follow", lambda: scrollbar.setValue(scrollbar.maximum()))

        def update_follow_button():
            follow.setEnabled(scrollbar.value() < scrollbar.maximum())

        scrollbar.valueChanged.connect(update_follow_button)
        scrollbar.rangeChanged.connect(update_follow_button)
        update_follow_button()
        copy_all = button("Copy output", lambda: QApplication.clipboard().setText(self.output.toPlainText()))
        toolbar = row(follow, copy_all, button("Clear", self.output.clear))
        toolbar.insertStretch(0)
        layout.addLayout(toolbar)
        layout.addWidget(self.output, 1)
        self.activity_dock.setWidget(panel)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.activity_dock)
        self.view_menu.addAction(self.activity_dock.toggleViewAction())

    def downloads_panel(self):
        self.downloads_dock = QDockWidget("Downloads", self)
        self.downloads_dock.setObjectName("downloads")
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
        self.show_counts()

    def populate_history(self):
        self.history_list.clear()
        if self.capability == "Search":
            for search in self.db.execute("""
                    SELECT searches.*, (SELECT count(*) FROM images WHERE search_id=searches.id) AS results
                    FROM searches ORDER BY id DESC"""):
                self.add_search_row(search, search["results"], self.history_list.count())
        else:
            for scan in self.db.execute("""
                    SELECT id, query, created,
                           json_array_length(CASE WHEN operation='Check' THEN supported ELSE urls END) AS results,
                           json_extract(inputs, '$[0]') AS source
                    FROM scans WHERE capability=? ORDER BY id DESC""", (self.capability,)):
                key = scan["id"]
                title = scan["query"] or scan["source"]
                self.add_history_row(key, title, scan["created"], scan["results"],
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

    def save_scan(self, kind, urls, query, inputs, supported=None):
        operation = {"scanned": "Scan", "scan_links_batch": "Partial", "checked": "Check"}[kind]
        cursor = self.db.execute("""
            INSERT INTO scans(capability, operation, query, inputs, urls, supported)
            VALUES(?,?,?,?,?,?)""", ("Links", operation, query,
                                     json.dumps(inputs), json.dumps(urls),
                                     json.dumps(supported) if kind == "checked" else None))
        self.trim_scans("Links", self.history_limit.value())
        return cursor.lastrowid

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
        self.detect_link_providers()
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
        self.history_dock.setObjectName("history")
        self.restore_icon = QIcon(RestoreIcon())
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

        if self.capability == "Search":
            for i in reversed(range(self.history_list.count())):
                if self.history_list.item(i).data(Qt.UserRole + 1) in ids:
                    self.history_list.takeItem(i)
        if self.search in ids:
            self.search = None
            self.grid.clear()
            self.update_actions()

    def image_providers(self):
        self.added_sites = {}
        self.providers_dock = QDockWidget("Providers", self)
        self.providers_dock.setObjectName("providers")
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.feature_filter = QComboBox()
        self.feature_filter.setPlaceholderText("Filter by supported feature")
        self.feature_filter.addItems(["All features", "Search", "Links", "Forums", "Video"])
        self.feature_filter.currentIndexChanged.connect(self.filter_sites)
        layout.addWidget(self.feature_filter)
        self.sites = ProviderTable(["Site", "Last", *JOBS, "Results"])
        self.sites.model().layoutChanged.connect(self.filter_sites)
        header = self.sites.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        for column, width in enumerate((110, 70, *(header.sectionSizeHint(i) for i in range(2, 7)))):
            self.sites.setColumnWidth(column, width)
        header.setStretchLastSection(True)
        self.sites.setSelectionMode(QTableWidget.SingleSelection)
        self.sites.setContextMenuPolicy(Qt.CustomContextMenu)
        self.sites.customContextMenuRequested.connect(self.provider_menu)
        self.sites.cellDoubleClicked.connect(
            lambda row, column: self.edit_provider(self.sites.item(row, 0).data(Qt.UserRole)))
        layout.addWidget(self.sites)
        self.auto_enable = QCheckBox("Automatically enable providers")
        self.auto_enable.setChecked(self.settings.value("providers/auto_enable_links", False, type=bool))
        self.auto_enable.toggled.connect(self.set_auto_enable)
        layout.addWidget(self.auto_enable)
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

    def filter_sites(self):
        if self.feature_filter.currentIndex() == 0:
            self.feature_filter.setCurrentIndex(-1)
            return
        feature = self.feature_filter.currentText()
        for row in range(self.sites.rowCount()):
            workflows = supported_jobs(self.catalog[self.sites.item(row, 0).data(Qt.UserRole)][0])
            self.sites.setRowHidden(row, bool(feature) and feature not in workflows)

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
        if "Video" in supported_jobs(name):
            settings["videos"] = site in self.added_sites and self.added_sites[site].enabled("Videos")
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
        self.show_counts()

    def insert_site(self, site):
        host = ProviderItem(site.removeprefix("www."))
        host.setData(Qt.UserRole, site)
        action = QAction("Open in Chrome", self)
        action.triggered.connect(lambda: self.open_browser(self.catalog[site][1], str(self.profiles.profile)))
        host.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        name = self.catalog[site][0]
        legacy = self.settings.value("enabled/" + site, False, type=bool)
        jobs = {}
        for feature in supported_jobs(name):
            job = "Videos" if feature == "Video" else feature
            key = f"providers/{site}/enabled/{job}"
            checked = self.settings.value(key, legacy, type=bool)
            self.settings.setValue(key, checked)
            item = QTableWidgetItem()
            item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
            item.setData(Qt.UserRole, site)
            item.setToolTip(f"{job} — {site}")
            jobs[job] = item
        results = QTableWidgetItem()
        results.setData(Qt.DisplayRole, 0)
        results.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row = ProviderRow(host, QTableWidgetItem(), action, jobs, results)
        self.added_sites[site] = row
        self.sites.append_provider(host, row.last_used, *(jobs.get(job) for job in JOBS), results)
        self.update_last_used_cell(site)
        if self.sites.horizontalHeader().sortIndicatorSection() != -1:
            self.sites.apply_sort()
        elif self.feature_filter.currentIndex() != -1:
            self.filter_sites()
        if not self.sites.isRowHidden(host.row()):
            self.sites.setCurrentItem(host)

    def toggle_site(self, item):
        if item.column() not in range(2, 6):
            return
        site = item.data(Qt.UserRole)
        job = JOBS[item.column() - 2]
        self.settings.setValue(f"providers/{site}/enabled/{job}", item.checkState() == Qt.Checked)
        if self.sites.horizontalHeader().sortIndicatorSection() == item.column():
            self.sites.apply_sort()
        if job == "Search":
            self.populate_providers()
            self.configure_search()
            if not self.search and not self.discovery.active and self.web_mode and not self.query.text():
                self.query.setText(self.enabled[self.selected_hosts()[0]][1])
            self.filter_images()
        if job in ("Search", "Forums"):
            self.refresh_session()

    def enabled_forums(self):
        return {site: self.catalog[site][0] for site, row in self.added_sites.items()
                if row.enabled("Forums")}

    def refresh_providers(self):
        self.populate_providers()
        self.switch()

    def populate_providers(self):
        previous = self.provider.currentData()
        self.provider.blockSignals(True)
        self.provider.clear()
        self.provider.addItem(self.ALL_PROVIDERS, "")
        self.enabled.clear()
        for site, provider in self.added_sites.items():
            if provider.enabled("Search"):
                self.enabled[site] = self.catalog[site]
                name = self.catalog[site][0]
                self.provider.addItem(site if name == WEB else name, site)
        if previous in self.enabled:
            self.provider.setCurrentIndex(self.provider.findData(previous))
        self.provider.blockSignals(False)

    def selected_hosts(self):
        host = self.provider.currentData()
        return [host] if host else list(self.enabled)

    def open_browser(self, url, profile):
        self.start(action="browser", url=url, profile=profile)

    def sync_query(self, text):
        if self.web_mode and self.sender() is self.query:
            return
        for field in (self.query, self.links.query, self.forums.query):
            if (field is self.forums.query and self.forums.busy) or (field is self.query and self.web_mode):
                continue
            if field.text() != text:
                field.setText(text)

    def configure_search(self):
        hosts = self.selected_hosts()
        self.web_mode = len(hosts) == 1 and self.enabled[hosts[0]][0] == WEB
        self.query.setPlaceholderText("URL" if self.web_mode else "Query")
        self.query.setCompleter(None if self.web_mode else self.search_completer)
        self.visit.setText("Open" if self.web_mode else "Search")
        if not self.discovery.active:
            self.index.setVisible(len(hosts) == 1 and self.enabled[hosts[0]][0] not in AUTOMATIC)

    def switch(self):
        self.configure_search()
        self.result_web = self.web_mode
        self.only_links.setVisible(self.web_mode)
        self.query.setText(self.enabled[self.selected_hosts()[0]][1] if self.web_mode else self.links.query.text())
        self.search = None
        self.grid.clear()
        self.refresh_session()
        self.update_actions()

    def refresh_session(self):
        query = self.query.text().strip()
        hosts = self.selected_hosts()
        allowed = not self.web_mode or urlsplit(query).hostname in hosts
        ready = (self.profiles.profile / "Local State").is_file()
        self.forums.controls(self.discovery.active and self.discovery.action == "search_forums",
                             ready and bool(self.enabled_forums()))
        self.visit.setEnabled(bool(hosts and allowed and query and ready))

    def controls(self, busy):
        self.busy = busy
        for provider in self.added_sites.values():
            provider.chrome.setEnabled(not busy)
        for widget in (self.manage_providers, self.profiles.widget(), self.history_dock.widget()):
            widget.setEnabled(not busy)
        self.provider.setEnabled(not self.discovery.active)
        self.clear.setEnabled(not self.discovery.active)
        if not self.discovery.active:
            self.configure_search()
            self.index.setEnabled(False)
        self.refresh_session()
        self.update_actions()

    def clear_search(self):
        self.query.clear()
        self.search = None
        self.grid.clear()
        self.only_links.setVisible(self.web_mode)
        self.update_actions()
        self.query.setFocus()

    def add_search(self, search, position=0):
        if self.capability == "Search":
            count = self.db.execute("SELECT count(*) FROM images WHERE search_id=?", (search["id"],)).fetchone()[0]
            self.add_search_row(search, count, position)

    def add_search_row(self, search, count, position):
        key = search["id"]
        self.add_history_row(key, search["query"], search["created"], count, position,
                             lambda: self.load_search(key), lambda: self.delete_searches({key}))

    def add_history_row(self, key, title, created, count, position, on_load, on_delete):
        text = f"{title} — {created}"
        item = QListWidgetItem()
        item.setData(Qt.UserRole, title)
        item.setData(Qt.UserRole + 1, key)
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
        load.setIcon(self.restore_icon)
        load.setAccessibleName("Load history entry and results")
        load.setToolTip(load.accessibleName())
        delete = button("", on_delete)
        delete.setIcon(self.style().standardIcon(QStyle.SP_TrashIcon))
        delete.setAccessibleName("Delete")
        delete.setToolTip("Delete from history. Downloaded files are kept.")
        for action in (load, delete):
            action.setFixedWidth(self.history_button_width)
            layout.addWidget(action)
        item.setSizeHint(QSize(0, widget.sizeHint().height()))
        self.history_list.setItemWidget(item, widget)

    def load_search(self, key):
        search = self.db.execute("SELECT query, provider FROM searches WHERE id=?", (key,)).fetchone()
        self.tabs.setCurrentWidget(self.search_tab)
        self.query.setText(search["query"])
        self.search = key
        self.grid.clear()
        self.result_web = search["provider"] == WEB
        self.only_links.setVisible(self.result_web)
        for image in self.db.execute(SEARCH_IMAGES + " WHERE i.search_id=? ORDER BY i.id", (ENABLED, key)):
            self.add_image(image)
        self.show_counts()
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
        item.setData(SITE_ROLE, image["origin"])
        item.setData(SAVED_ROLE, False)
        self.grid.addItem(item)
        self.filter_image(item)
        if image["saved"]:
            self.mark_saved(item, image["saved"])

    def filter_image(self, item):
        width, height = item.data(Qt.UserRole + 2)
        visible = self.width_filter.matches(width) and self.height_filter.matches(height)
        if self.result_web and self.only_links.isChecked():
            visible = visible and bool(item.data(Qt.UserRole + 3))
        site = item.data(SITE_ROLE)
        if site in self.added_sites:
            visible = visible and self.added_sites[site].enabled("Search")
        if visible:
            self.search_counts[site] += 1
        else:
            item.setSelected(False)
        item.setHidden(not visible)

    def reset_counts(self):
        self.search_counts.clear()
        self.show_counts()

    def show_counts(self):
        tab = self.tabs.currentWidget()
        if tab in (self.links, self.forums):
            counts = Counter()
            for domain, count in tab.results.counts.items():
                site = link_site(domain)
                counts[image_domain(site) if site else domain] += count
        else:
            counts = self.search_counts
        with QSignalBlocker(self.sites):
            for site, provider in self.added_sites.items():
                key = image_domain(site) if tab in (self.links, self.forums) else site
                provider.results.setData(Qt.DisplayRole, counts[key])
        if self.sites.horizontalHeader().sortIndicatorSection() == 6:
            self.sites.apply_sort()

    def filter_images(self):
        self.search_counts.clear()
        with QSignalBlocker(self.grid):
            for index in range(self.grid.count()):
                self.filter_image(self.grid.item(index))
        self.show_counts()
        self.update_actions()

    def mark_saved(self, item, path):
        item.setData(SAVED_ROLE, True)
        item.setToolTip(item.toolTip() + "\n" + path)
        item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
        item.setSelected(False)

    def available_downloads(self, search, ids):
        reserved = set()
        if self.transfer.active and self.transfer.action == "download" and self.transfer.search_id == search:
            reserved.update(self.transfer.pending)
        for _, job in self.waiting:
            if job["action"] == "download" and job["search"] == search:
                reserved.update(job["ids"])
        return [key for key in ids if key not in reserved]

    def update_actions(self):
        count = self.grid.count()
        selected = self.grid.selectedItems()
        downloadable = len(self.available_downloads(self.search, (item.data(Qt.UserRole) for item in selected)))
        available = any(self.grid.eligible(row) for row in range(count))
        self.select_all.setEnabled(available)
        self.select_none.setEnabled(bool(selected))
        self.invert_selection.setEnabled(available)
        folder = self.path.text()
        self.links.controls(self.discovery.active and self.discovery.action in ("scan_links", "check_links"),
                            bool(folder))
        ready = (self.profiles.profile / "Local State").is_file()
        self.download.setEnabled(bool(downloadable and folder and ready))
        self.download.setText(f"Download ({downloadable})" if downloadable else "Download")
        self.heading.setText(str(sum(self.search_counts.values())))
        self.folder.setEnabled(bool(folder) and Path(folder).is_dir())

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

    def download_options(self):
        return dict(threads=self.download_threads.value(), threads_per_host=self.threads_per_host.value(),
                    resolve_conflicts=self.resolve_conflicts.isChecked(), names=dict(
                        space_replacement=self.space_replacement.text() if self.replace_spaces.isChecked() else None,
                        remove_non_alphanumeric=self.remove_non_alphanumeric.isChecked()))

    def start(self, **job):
        action = job["action"]
        transfer = action in ("download", "download_links")
        if action == "download":
            job["ids"] = self.available_downloads(job["search"], job["ids"])
            if not job["ids"]:
                return
            job.update(self.download_options())
        if action in ("visit", "download"):
            job["profile"] = str(self.profiles.profile)
            sites = self.added_sites
            if action == "download":
                sites = [row[0] for row in self.db.execute("""
                    SELECT site FROM searches WHERE id=? AND provider != ?
                    UNION SELECT o.site FROM image_origins o JOIN images i ON i.id=o.image_id
                    WHERE i.search_id=?""", (job["search"], ENABLED, job["search"]))]
            job["providers"] = {site: self.provider_settings(site) for site in sites}
        if action == "visit":
            job.update(hosts=self.selected_hosts(), web=self.web_mode)
        if action in ("scan_links", "check_links"):
            job["links"] = list(job["links"])
            job.update(inputs=list(self.links.inputs), revision=self.links.revision,
                       history_query=self.links.query.text().strip())
        if action == "scan_links":
            job["automatic"] = (self.link_download_options(self.auto_enable.isChecked())
                                if self.links.auto_download.isChecked() else None)
        if action == "search_forums":
            job["history_query"] = self.forums.query.text().strip()
        if not self.busy:
            self.completed_jobs = 0
            self.jobs.begin("Jobs", 1)
        self.activity_dock.show()
        self.status.clear()
        self.waiting.append((self.transfer if transfer else self.discovery, job))
        self.schedule()

    def schedule(self):
        if not self.jobs.pause.isChecked():
            for slot in self.slots:
                if slot.active:
                    continue
                request = next((pair for pair in self.waiting if pair[0] is slot), None)
                if request is None:
                    continue
                job = request[1]
                # Only one Chrome instance can own the persistent profile.
                if slot is self.discovery and self.transfer.loading_profile and job["action"] != "check_links":
                    continue
                if job["action"] == "download" and self.discovery.active and self.discovery.action != "check_links":
                    if self.discovery.session is None:
                        continue
                    job["state"] = self.discovery.session
                self.waiting.remove(request)
                slot.start(job)
        active = sum(slot.active for slot in self.slots)
        left = active + len(self.waiting)
        self.controls(bool(left))
        if left:
            self.jobs.clear.setEnabled(bool(self.waiting))
            self.jobs.bar.report(self.completed_jobs, f"{active} running   {len(self.waiting)} waiting",
                                 self.completed_jobs + left)
        else:
            self.jobs.finish()
            self.trim_history(self.history_limit.value())

    def pause_jobs(self, paused):
        self.jobs.set_paused(paused)
        for slot in self.slots:
            if slot.active:
                slot.pause()
        self.schedule()

    def clear_jobs(self):
        self.waiting.clear()
        self.schedule()

    def stop_jobs(self):
        self.waiting.clear()
        for slot in self.slots:
            if slot.active:
                slot.stop()
        self.schedule()

    def missing_link_providers(self):
        links = self.links.selected() if self.links.results.rowCount() else self.links.inputs
        return self.disabled_link_sites(links)

    def disabled_link_sites(self, links):
        sites = {link_site(QUrl(url).host()) for url in links}
        return [site for site in self.catalog if site in sites
                and (site not in self.added_sites or not self.added_sites[site].enabled("Links"))]

    def set_auto_enable(self, checked):
        self.settings.setValue("providers/auto_enable_links", checked)
        self.detect_link_providers()

    def detect_link_providers(self):
        if not self.auto_enable.isChecked():
            return
        self.enable_link_sites(self.missing_link_providers())

    def enable_link_sites(self, sites):
        if sites:
            # Updating the catalog from Links is independent of the current Search.
            with QSignalBlocker(self.sites):
                for site in sites:
                    if site not in self.added_sites:
                        self.insert_site(site)
                    self.added_sites[site].jobs["Links"].setCheckState(Qt.Checked)
                    self.settings.setValue(f"providers/{site}/enabled/Links", True)
            self.settings.setValue("providers/added", json.dumps(list(self.added_sites)))
            if self.sites.horizontalHeader().sortIndicatorSection() == 3:
                self.sites.apply_sort()
            self.show_counts()

    def start_search_forums(self):
        forum_sites = self.enabled_forums()
        providers = {name: self.provider_settings(site) for site, name in forum_sites.items()}
        self.remember_query(self.forums.query.text().strip())
        self.start(action="search_forums", sites=forum_sites, providers=providers, query=self.forums.keyword(),
                   profile=str(self.profiles.profile))

    def send_to_links(self, urls):
        query = self.forums.query.text()
        if self.links.busy or self.links.query.text() != query:
            with QSignalBlocker(self.links.query):
                self.links.query.setText(query)
            self.links.input.setPlainText("\n".join(dict.fromkeys(urls)))
        else:
            existing = set(self.links.inputs)
            additions = [url for url in dict.fromkeys(urls) if url not in existing]
            if additions:
                self.links.input.appendPlainText("\n".join(additions))
        self.tabs.setCurrentWidget(self.links)

    def start_scan_links(self, links):
        providers = {self.catalog[site][0]: self.provider_settings(site) for site, row in self.added_sites.items()
                     if row.enabled("Links")}
        self.start(action="scan_links", links=links, profile=str(self.profiles.profile), providers=providers)

    def start_check_links(self, links):
        self.start(action="check_links", links=links)

    def link_download_options(self, detect):
        sites = {site: self.provider_settings(site) for site in LINK_NAMES
                 if detect or (site in self.added_sites and self.added_sites[site].enabled("Links"))}
        return dict(query=self.links.query.text().strip(), folder=self.path.text(),
                    folder_format=self.folder_format.text(), sites=sites, **self.download_options())

    def start_download_links(self, links):
        self.queue_link_download(links, self.links.revision, **self.link_download_options(detect=False))

    def queue_link_download(self, links, revision, *, sites, **options):
        providers = {}
        accepted = []
        for url in links:
            host = urlsplit(url).hostname
            site = link_site(host)
            if site and site not in sites:
                continue
            if site:
                providers[host] = sites[site]
            accepted.append(url)
        if accepted:
            self.remember_query(options["query"])
            self.start(action="download_links", links=accepted, providers=providers, **options)
            if revision == self.links.revision:
                self.links.remove_queued(set(accepted))

    def start_visit(self):
        query = self.query.text().strip()
        if not self.web_mode:
            self.remember_query(query)
        jobs = []
        for host in self.selected_hosts():
            name, url = self.enabled[host]
            jobs.append((name, url if name == WEB and not self.web_mode else query))
        self.start(action="visit", jobs=jobs, query=query, limit=self.limit.value(),
                   total_limit=self.total_limit.value())

    def proceed(self):
        self.index.setEnabled(False)
        self.discovery.progress.message = "Indexing"
        self.discovery.progress.refresh()
        self.discovery.process.write(b"index\n")

    def start_download(self):
        ids = [item.data(Qt.UserRole) for item in self.grid.selectedItems()
               if self.grid.eligible(self.grid.row(item))]
        self.start(action="download", search=self.search, ids=ids,
                   folder=self.path.text(), folder_format=self.folder_format.text())

    def closeEvent(self, event):
        if self.temporary_profile is None:
            self.settings.setValue("geometry", self.saveGeometry())
            self.settings.setValue("dockState", self.saveState())
            self.settings.sync()
        self.waiting.clear()
        self.link_timer.stop()
        self.jobs.finish()
        for slot in self.slots:
            slot.row.finish()
            if slot.active:
                slot.stop()
                for process in [slot.process, *slot.extra_workers]:
                    process.waitForFinished()
            slot.flags.close()
        logger.removeHandler(self.activity_handler)
        self.db.close()
        if self.temporary_profile is not None:
            self.temporary_profile.cleanup()
        event.accept()


class Job:
    """Own a task row and its processes for the duration of one job at a time."""

    def __init__(self, window, layout):
        self.window = window
        self.active = self.loading_profile = False
        self.process = QProcess(window)
        self.extra_workers = []
        self.connect_worker(self.process)
        self.row = QueueRow(layout, self.pause, self.stop, self.clear)
        self.progress = self.row.bar
        self.control = uuid4().hex
        self.flags = mmap(-1, 2, tagname=self.control)

    def connect_worker(self, process):
        process.readyReadStandardOutput.connect(lambda: self.events(process))
        process.readyReadStandardError.connect(lambda: self.stderr(process))
        process.finished.connect(lambda code: self.flush_stderr(process))
        process.finished.connect(self.worker_finished)

    def start(self, job):
        self.active = True
        self.action = job["action"]
        self.job_started = monotonic()
        self.done = ""
        self.stopping = False
        self.flags[:] = bytes(2)
        self.session = None
        self.loading_profile = self.action == "download" and "state" not in job
        self.exit_code = 0
        self.remaining = 1
        self.total = 0
        if self.action == "visit":
            self.active_site = None
            self.unvisited = job.pop("hosts")
            self.web = job.pop("web")
            self.visit_count = 0
            self.visit_stderr = ""
        if self.action == "search_forums":
            self.forum_sites = job.pop("sites")
            self.query = job.pop("history_query")
            self.forum_urls = set()
            self.forum_failures = []
            self.forum_jobs = [dict(job, providers={name: settings})
                               for name, settings in job["providers"].items()]
            self.entries = []
            with QSignalBlocker(self.window.forums.query):
                self.window.forums.query.setText(self.query)
            self.window.forums.reset()
        if self.action in ("scan_links", "check_links"):
            self.inputs = job.pop("inputs")
            self.revision = job.pop("revision")
            self.query = job.pop("history_query")
            if self.action == "check_links":
                self.checked_urls = job["links"]
                if self.revision == self.window.links.revision:
                    self.window.links.urls = self.checked_urls.copy()
            if self.action == "scan_links":
                self.scan_id = None
                self.scanned = []
                self.automatic = job.pop("automatic")
                if self.revision == self.window.links.revision:
                    self.window.links.show_scanned([])
        if self.action == "download":
            self.search_id = job["search"]
            self.pending = set(job["ids"])
            self.total = len(self.pending)
            self.skipped = 0
            self.failed_images = 0
        if "links" in job:
            self.total = len(job["links"])
        label = {"visit": "Searching", "search_forums": "Searching forums", "browser": "Chrome",
                 "download": "Downloading images", "download_links": "Downloading links",
                 "scan_links": "Scanning URLs", "check_links": "Checking links"}[self.action]
        self.row.begin(label, self.total)
        self.row.clear.setEnabled(self.action != "browser")
        logger.info(f"[{self.action}] Started")
        if self.action == "download_links":
            threads = job.pop("threads")
            per_host = job.pop("threads_per_host")
            links = job.pop("links")
            self.link_queue = LinkQueue(links, threads, per_host)
            self.remaining = self.link_queue.workers
            hosts = link_directories(links, job.pop("folder"), job.pop("folder_format"),
                                     job.pop("query"), NameOptions(**job["names"]))
            job["directories"] = {host: str(path) for host, path in hosts.items()}
            self.link_totals = Counter()
            self.link_errors = Counter()
            self.link_failures = 0
            self.link_count = 0
            self.files_saved = self.files_skipped = 0
            self.window.link_activity.show()
            self.link_directories = set()
            for _ in range(self.remaining - 1):
                process = QProcess(self.window)
                self.connect_worker(process)
                self.extra_workers.append(process)
            logger.info(f"[gallery-dl] links={self.total} hosts={len(hosts)} "
                     f"workers={self.remaining}/{threads} per_host={per_host}")
            self.window.link_activity.clear()
            for process in [self.process, *self.extra_workers]:
                process.worker_number = self.window.link_activity.count() + 1
                self.window.link_activity.addItem("")
                self.start_worker(process, job)
                self.assign_link(process)
            activity = self.window.link_activity
            activity.setFixedHeight(activity.sizeHintForRow(0) * min(self.remaining, 3) + 2 * activity.frameWidth())
            self.refresh_link_progress()
            self.window.link_timer.start()
        elif self.action == "search_forums":
            self.start_forum()
        else:
            self.start_worker(self.process, job)

    def start_forum(self):
        # Each provider owns its worker. Chrome profiles are exclusive.
        job = self.forum_jobs.pop(0)
        self.forum_name, = job["providers"]
        self.session = None
        self.start_worker(self.process, job)

    def assign_link(self, process):
        process.sleep_until = 0
        process.waiting = bool(self.flags[PAUSED] and self.link_queue.ready)
        if process.waiting:
            return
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
        process.write((json.dumps(dict(job, root=str(self.window.root), control=self.control)) + "\n").encode())

    def pause(self):
        paused = self.row.pause.isChecked() or self.window.jobs.pause.isChecked()
        self.row.set_paused(paused)
        self.flags[PAUSED] = paused
        if not paused and self.action == "download_links":
            for process in [self.process, *self.extra_workers]:
                if process.waiting:
                    self.assign_link(process)

    def clear(self):
        self.flags[CLEARED] = 1
        self.row.clear.setEnabled(False)
        if self.action == "visit" and self.window.index.isEnabled():
            self.window.index.setEnabled(False)
            self.process.write(b"cancel\n")
        if self.action == "download_links":
            self.link_queue.pending.clear()
            self.link_queue.ready.clear()
            self.total = self.link_count + sum(self.link_queue.active.values())
            self.progress.setMaximum(self.total)
            for process in [self.process, *self.extra_workers]:
                if process.waiting:
                    self.assign_link(process)
        elif self.action in ("scan_links", "check_links"):
            self.progress.setMaximum(min(self.total, self.progress.completed + 1))
        self.progress.refresh()

    def stop(self):
        self.stopping = True
        self.row.setEnabled(False)
        for process in [self.process, *self.extra_workers]:
            process.kill()

    def refresh_link_progress(self):
        now = monotonic()
        detail = f"{self.files_saved:,} saved   {self.files_skipped:,} skipped   {self.link_failures} failed"
        self.progress.report(self.link_count, detail)
        if self.flags[PAUSED]:
            return
        for i, process in enumerate([self.process, *self.extra_workers]):
            idle = int(now - process.last_activity)
            detail = process.detail
            if process.sleep_until > now:
                remaining = ceil(process.sleep_until - now)
                detail = f"{process.sleep_reason} pause   {remaining}s left   {detail}"
            elif idle >= 3 and process.state() == QProcess.Running:
                detail = f"{detail}   No update for {idle}s"
            item = self.window.link_activity.item(i)
            item.setText(f"Worker {i + 1}   {detail}")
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
            logger.info(f"{process.log_context} Extracting - {url}")
        elif kind == "extract_request":
            process.requests += 1
            process.detail = f"Request #{process.requests} to {data[0]}   {process.link_url}"
        elif kind == "extract_response":
            process.detail = f"Processing response #{process.requests}   {process.link_url}"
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
            process.detail = f"{size}   {speed / 1024:,.0f} KiB/s   {process.filename}"
        elif kind == "file_saved":
            self.files_saved += 1
            process.saved += 1
            process.detail = f"Saved {Path(data[0]).name}"
        elif kind == "file_skipped":
            self.files_skipped += 1
            process.skipped += 1
            process.detail = f"Skipped {Path(data[0]).name}"

    def record_scan_progress(self, kind):
        if self.scan_id is None:
            self.scan_id = self.window.save_scan(kind, self.scanned, self.query, self.inputs)
        else:
            operation = "Scan" if kind == "scanned" else "Partial"
            self.window.db.execute("UPDATE scans SET operation=?, urls=? WHERE id=?",
                                   (operation, json.dumps(self.scanned), self.scan_id))
            self.window.db.commit()

    def events(self, process):
        while process.canReadLine():
            kind, *data = json.loads(bytes(process.readLine()))
            if kind == "session":
                self.session = data[0]
                self.window.schedule()
            elif kind == "profile_released":
                self.loading_profile = False
                self.window.schedule()
            elif kind == "queue_size":
                self.total, active_ids = data
                self.pending = set(active_ids)
                self.progress.setMaximum(self.total)
                self.progress.refresh()
                self.window.update_actions()
            elif kind == "check_progress":
                self.progress.report(data[0])
            elif kind == "log":
                logger.info(data[0])
            elif kind == "diagnostic":
                level, source, message = data
                process.last_activity = monotonic()
                summary = message.partition("\n")[0]
                if process.requests:
                    summary += f"   Request #{process.requests:,}"
                process.detail = f"{summary}   {process.link_url}"
                if level >= logging.ERROR:
                    process.errors += 1
                else:
                    process.warnings += 1
                for line in message.splitlines():
                    logger.log(level, "%s [%s] %s", process.log_context, source, line)
            elif kind == "verification":
                pid, host = data
                logger.info(f"{host} needs verification in Chrome.")
                self.window.verification.show_for(pid, host, f"Complete the verification prompt for {host} in Chrome.")
            elif kind in ("google_verification", "yandex_verification", "forum_verification",
                          "scrolller_verification", "reddit_login"):
                provider, instruction = {
                    "google_verification": ("Google Images", "Complete Google's prompt in Chrome."),
                    "yandex_verification": ("Yandex Images", "Complete Yandex's prompt in Chrome."),
                    "forum_verification": (FAMOUSBOARD, "Complete the CAPTCHA in Chrome, then click Search Now."),
                    "reddit_login": ("Reddit", "Sign in to Reddit in Chrome to continue searching."),
                    "scrolller_verification": (SCROLLLER, "Complete Scrolller's human verification in Chrome."),
                }[kind]
                logger.info(f"{provider} needs verification in Chrome.")
                self.window.verification.show_for(data[0], provider, instruction)
            elif kind in ("verified", "google_verified", "yandex_verified", "forum_submitted", "scrolller_verified"):
                self.window.verification.close()
            elif kind == "forums":
                batch = [entry for entry in data[0] if entry[0] not in self.forum_urls]
                self.forum_urls.update(entry[0] for entry in batch)
                self.entries.extend(batch)
                self.window.forums.append_results(batch)
                self.done = self.window.forums.summary.text()
                count = len(self.entries)
                self.progress.report(count, f"{count:,} results")
            elif kind == "scan_progress":
                completed, total, pages, checked, supported = data
                if self.flags[CLEARED]:
                    total = completed + 1
                detail = f"{pages:,} pages scanned   " if pages else ""
                self.progress.report(completed, f"{detail}{checked:,} checked   {supported:,} supported", total)
            elif kind == "scan_links_batch":
                self.scanned.extend(data[0])
                if self.revision == self.window.links.revision:
                    self.window.links.append_scanned(data[0])
                self.record_scan_progress(kind)
            elif kind == "scanned":
                self.progress.report(self.progress.maximum(), self.progress.detail)
                if not self.flags[CLEARED]:
                    self.record_scan_progress(kind)
            elif kind == "checked":
                if self.revision == self.window.links.revision:
                    self.window.links.show_checked(data[0])
                self.window.save_scan(kind, self.checked_urls, self.query, self.inputs, data[0])
                self.done = f"{len(data[0])} of {len(self.checked_urls)} supported"
            elif kind in ("link_start", "extract_request", "extract_response", "extract_sleep",
                          "extract_resume", "file_start", "file_progress", "file_saved", "file_skipped"):
                self.link_activity_event(process, kind, data)
            elif kind == "link_complete":
                number, url, status, elapsed = data
                site = link_site(urlsplit(url).hostname)
                if site in self.window.added_sites:
                    self.window.set_last_used(site, date.today().isoformat())
                outcome = "Failed" if status else "Completed"
                process.detail = (f"{outcome} - elapsed={elapsed:.3f}s saved={process.saved} "
                                  f"skipped={process.skipped} warnings={process.warnings} "
                                  f"errors={process.errors} exit={status} - {url}")
                logger.log(logging.ERROR if status else logging.INFO, "%s %s", process.log_context, process.detail)
                domain = image_domain(urlsplit(url).hostname)
                self.link_totals[domain] += 1
                self.link_errors[domain] += bool(status)
                self.link_count += 1
                self.link_queue.complete(url)
                if not self.stopping:
                    self.assign_link(process)
                if status:
                    self.link_failures += 1
                self.refresh_link_progress()
                self.done = (f"Processed {self.link_count} of {self.total} links - Failed {self.link_failures}"
                             f" - {self.files_saved} files saved - {self.files_skipped} skipped")
            elif kind == "provider":
                self.active_site = data[0]
                self.document_status = None
                self.unvisited.remove(self.active_site)
                self.progress.message = f"Searching {data[0]}"
                self.progress.refresh()
                logger.info(self.progress.message)
            elif kind == "document_status":
                self.document_status = data[0]
            elif kind == "provider_complete":
                self.window.set_last_used(data[0], date.today().isoformat())
                self.active_site = None
            elif kind == "directory":
                if self.action == "download_links":
                    if data[0] in self.link_directories:
                        continue
                    self.link_directories.add(data[0])
                logger.info(f"Folder: {data[0]}")
                self.window.folder.setEnabled(True)
            elif kind == "indexing":
                self.progress.message = f"Indexing {data[0]}"
                self.progress.refresh()
                logger.info(self.progress.message)
            elif kind == "ready":
                if self.flags[CLEARED]:
                    process.write(b"cancel\n")
                    continue
                self.progress.message = "Browser open"
                self.progress.refresh()
                logger.info(self.progress.message)
                self.window.index.setEnabled(True)
            elif kind == "search":
                self.window.add_search(self.window.db.execute("SELECT * FROM searches WHERE id=?", data).fetchone())
                self.window.search = data[0]
                self.window.result_web = self.web
                self.window.only_links.setVisible(self.window.result_web)
                self.window.grid.clear()
                self.window.update_actions()
            elif kind == "image":
                self.visit_count += 1
                image = self.window.db.execute(SEARCH_IMAGES + " WHERE i.id=?", (ENABLED, data[0])).fetchone()
                self.window.add_image(image)
                self.window.show_counts()
                if self.window.capability == "Search":
                    entry = self.window.history_list.itemWidget(self.window.history_list.item(0))
                    entry.findChild(QLabel, "results").setText(f"{self.window.grid.count():,}")
                logger.info(f"Indexed {self.window.grid.count()} - {image['url']}")
                self.window.update_actions()
                self.progress.report(self.visit_count, f"{self.visit_count:,} indexed")
            elif kind == "indexed":
                if data[0] == 0 and not self.flags[CLEARED]:
                    self.window.search = None
                    self.window.grid.clear()
                    self.window.update_actions()
                self.done = f"Indexed {data[0]} images"
            elif kind in ("saved", "skipped", "image_failed"):
                self.pending.remove(data[0])
                if kind == "saved":
                    if self.window.search == self.search_id:
                        for i in range(self.window.grid.count()):
                            item = self.window.grid.item(i)
                            if item.data(Qt.UserRole) == data[0]:
                                self.window.mark_saved(item, data[1])
                                break
                    logger.info(f"Saved {data[1]}")
                elif kind == "image_failed":
                    self.failed_images += 1
                    logger.error(f"Image {data[0]} failed - {data[1]} - {data[2]}")
                else:
                    self.skipped += 1
                    logger.info(f"Skipped ({data[1]}) - {data[2]}")
                self.window.update_actions()
                detail = f"{self.skipped} skipped"
                if self.failed_images:
                    detail += f"   {self.failed_images} failed"
                self.progress.report(self.total - len(self.pending), detail)
            elif kind == "downloaded":
                self.done = f"Saved {self.total - len(self.pending) - self.skipped} to {data[0]}"
                if self.skipped:
                    self.done += f" - Skipped {self.skipped}"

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
        if self.action == "search_forums" and not self.stopping:
            if code:
                self.forum_failures.append(self.forum_name)
                logger.error(f"[search_forums] {self.forum_name} exited with code {code}")
            if self.forum_jobs and not self.flags[CLEARED]:
                self.start_forum()
                return
        self.remaining -= 1
        if self.remaining:
            return
        for process in self.extra_workers:
            process.deleteLater()
        self.extra_workers.clear()
        self.finished(self.exit_code)

    def finished(self, code):
        if self.action == "search_forums" and self.done:
            self.window.db.execute("""
                INSERT INTO scans(capability, operation, query, inputs, urls)
                VALUES('Forums', ?, ?, ?, ?)""",
                (", ".join(self.forum_sites.values()), self.query,
                 json.dumps(list(self.forum_sites)), json.dumps(self.entries)))
            self.window.trim_scans("Forums", self.window.history_limit.value())
        if self.action == "scan_links":
            if self.revision == self.window.links.revision:
                self.window.links.show_scanned(self.scanned.copy())
                self.window.detect_link_providers()
            self.done = f"Found {len(self.scanned)} supported links"
            if self.window.capability == "Links":
                self.window.populate_history()
        if self.action == "download_links":
            self.window.link_timer.stop()
            for domain, total in self.link_totals.most_common():
                failed = self.link_errors[domain]
                logger.info(f"[download_links] {domain} - {total - failed} completed - {failed} failed - {total} links")
            del self.link_queue
            self.window.link_activity.hide()
        logger.info(self.progress.text())
        self.row.finish()
        self.session = None
        self.loading_profile = False
        self.active = False
        if self.action == "visit":
            self.window.index.setEnabled(False)
        self.window.completed_jobs += 1
        if self.action == "scan_links" and (self.stopping or code):
            reason = "Stopped" if self.stopping else f"Worker exit code {code}"
            self.window.status.setText(f"{reason} - {len(self.scanned)} supported links retained")
        elif self.stopping:
            self.window.status.setText("Stopped")
        elif self.action == "search_forums" and code:
            self.window.status.setText(f"{len(self.entries)} results - Failed: {', '.join(self.forum_failures)}"
                                       f" - Worker exit code {code}")
        elif self.action == "visit" and code:
            # Playwright preview requests bypass the page's document response events.
            http_error = re.search(r"APIRequestContext\.get: (401|404)\b", self.visit_stderr)
            if self.active_site and self.document_status not in (401, 404) and not http_error:
                self.window.set_last_used(self.active_site, "failing")
            location = f" at {self.active_site}" if self.active_site else ""
            self.window.status.setText(f"Search stopped{location} - {self.visit_count} indexed - Worker exit code {code}")
            if self.unvisited:
                logger.info("Not searched: " + ", ".join(self.unvisited))
        elif self.action == "download" and code:
            saved = self.total - len(self.pending) - self.skipped - self.failed_images
            self.window.status.setText(f"{saved} saved - {self.failed_images} failed - {self.skipped} skipped - "
                                f"{len(self.pending)} pending - Worker exit code {code}")
        elif self.action == "download_links" and code:
            self.window.status.setText(f"{self.done} - Worker exit code {code}")
        else:
            self.window.status.setText(self.done if code == 0 else f"Worker exit code {code}")
        elapsed = monotonic() - self.job_started
        logger.log(logging.ERROR if code and not self.stopping else logging.INFO,
                   "[%s] Finished - elapsed=%.3fs exit=%d - %s", self.action, elapsed, code, self.window.status.text())
        if (self.action == "scan_links" and not self.stopping and not self.flags[CLEARED]
                and self.automatic is not None and self.scanned):
            if self.automatic["folder"]:
                self.window.queue_link_download(self.scanned, self.revision, **self.automatic)
            else:
                self.window.status.setText("Choose a download folder, then click Download.")

        self.window.schedule()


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
