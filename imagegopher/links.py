from collections import Counter
from urllib.parse import urlsplit

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QListWidget, QListWidgetItem, QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .outputs import image_domain


def input_urls(field):
    return list(dict.fromkeys(line.strip() for line in field.toPlainText().splitlines() if line.strip()))


class ForumsTab(QWidget):
    send_requested = Signal(list)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        search = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setAccessibleName("Forums query")
        self.query.setPlaceholderText("Query")
        self.query.setClearButtonEnabled(True)
        self.search = QPushButton("Search")
        self.stop = QPushButton("Stop")
        self.stop.setEnabled(False)
        for widget in (self.query, self.search, self.stop):
            search.addWidget(widget)
        layout.addLayout(search)
        self.filter_titles = QCheckBox("Filter by Query in Titles")
        self.filter_titles.setChecked(True)
        layout.addWidget(self.filter_titles)
        self.results = QListWidget()
        self.results.setAccessibleName("Forum threads and galleries")
        self.results.setSelectionMode(QAbstractItemView.ExtendedSelection)
        layout.addWidget(self.results, 1)
        bottom = QHBoxLayout()
        self.summary = QLabel()
        self.send = QPushButton("Send to Links")
        bottom.addWidget(self.summary)
        bottom.addStretch()
        bottom.addWidget(self.send)
        layout.addLayout(bottom)
        self.busy = False
        self.query.returnPressed.connect(self.search.click)
        self.query.textChanged.connect(self.reset)
        self.filter_titles.toggled.connect(self.apply_filter)
        self.results.itemSelectionChanged.connect(self.update_selection)
        self.send.clicked.connect(lambda: self.send_requested.emit(self.selected()))
        self.reset()

    def reset(self):
        self.entries = []
        self.results.clear()
        self.update_selection()

    def keyword(self):
        return self.query.text().strip().strip('"').strip()

    def show_results(self, entries):
        self.reset()
        self.append_results(entries)

    def append_results(self, entries):
        self.entries.extend(entries)
        term = self.keyword().casefold()
        with QSignalBlocker(self.results):
            for url, title in entries:
                item = QListWidgetItem(title, self.results)
                item.setData(Qt.UserRole, url)
                item.setToolTip(url)
                item.setSelected(True)
                item.setHidden(self.filter_titles.isChecked() and term not in title.casefold())
        self.update_selection()

    def apply_filter(self):
        term = self.keyword().casefold()
        for i in range(self.results.count()):
            item = self.results.item(i)
            item.setHidden(self.filter_titles.isChecked() and term not in item.text().casefold())
        self.update_selection()

    def selected(self):
        items = (self.results.item(i) for i in range(self.results.count()))
        return [item.data(Qt.UserRole) for item in items if item.isSelected() and not item.isHidden()]

    def update_selection(self):
        count = len(self.selected())
        visible = sum(not self.results.item(i).isHidden() for i in range(self.results.count()))
        self.summary.setText(f"{count} selected · {visible} of {len(self.entries)} results")
        self.send.setEnabled(bool(count) and not self.busy)

    def controls(self, busy, ready):
        self.busy = busy
        self.query.setReadOnly(busy)
        self.search.setEnabled(bool(self.keyword() and ready and not busy))
        self.update_selection()


class GalleriesTab(QWidget):
    scan_requested = Signal(list)
    send_requested = Signal(list)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        self.input = QPlainTextEdit()
        self.input.setAccessibleName("Gallery source URLs")
        self.input.setPlaceholderText("Paste gallery listing URLs, one per line")
        self.input.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.input.setFixedHeight(5 * self.input.fontMetrics().lineSpacing() + 32)
        self.input.setTabChangesFocus(True)
        layout.addWidget(self.input)

        actions = QHBoxLayout()
        self.scan = QPushButton("Find galleries")
        self.stop = QPushButton("Stop")
        self.stop.setEnabled(False)
        self.clear = QPushButton("Clear")
        self.summary = QLabel()
        for control in (self.scan, self.stop, self.clear):
            actions.addWidget(control)
        actions.addStretch()
        actions.addWidget(self.summary)
        layout.addLayout(actions)

        self.results = QPlainTextEdit()
        self.results.setAccessibleName("Gallery links")
        self.results.setReadOnly(True)
        self.results.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.results.setPlaceholderText("Review the links found by gallery-dl before sending them to Links.")
        layout.addWidget(self.results, 1)
        self.send = QPushButton("Send to Links")
        layout.addWidget(self.send, 0, Qt.AlignRight)
        self.busy = False
        self.input.textChanged.connect(self.reset)
        self.clear.clicked.connect(self.input.clear)
        self.scan.clicked.connect(self.reset)
        self.scan.clicked.connect(lambda: self.scan_requested.emit(self.inputs))
        self.send.clicked.connect(lambda: self.send_requested.emit(self.urls))
        self.reset()

    def reset(self):
        self.inputs = input_urls(self.input)
        self.urls = []
        self.results.clear()
        self.summary.clear()
        self.controls(self.busy)

    def show_results(self, urls):
        self.urls = urls
        self.results.setPlainText("\n".join(urls))
        self.summary.setText("1 gallery link" if len(urls) == 1 else f"{len(urls)} gallery links")
        self.controls(self.busy)

    def controls(self, busy):
        self.busy = busy
        self.input.setReadOnly(busy)
        self.scan.setEnabled(bool(self.inputs) and not busy)
        self.clear.setEnabled(not self.input.document().isEmpty() and not busy)
        self.send.setEnabled(bool(self.urls) and not busy)


class LinksTab(QWidget):
    scan_requested = Signal(list)
    check_requested = Signal(list)
    download_requested = Signal(list)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        query_row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setAccessibleName("Links query")
        self.query.setPlaceholderText("Optional · Leave blank for a numbered collection")
        self.query.setClearButtonEnabled(True)
        query_row.addWidget(QLabel("Query"))
        query_row.addWidget(self.query)
        layout.addLayout(query_row)
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Paste page URLs or direct links, one per line")
        self.input.setAccessibleName("Links, one per line")
        self.input.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.input.setTabChangesFocus(True)
        self.input.setFixedHeight(5 * self.input.fontMetrics().lineSpacing() + 32)
        layout.addWidget(self.input)

        self.provider_warning = QWidget()
        warning = QVBoxLayout(self.provider_warning)
        warning.setContentsMargins(0, 0, 0, 0)
        self.provider_message = QLabel()
        self.provider_message.setWordWrap(True)
        warning.addWidget(self.provider_message)
        self.auto_enable = QCheckBox("Automatically add and enable detected providers in the future")
        warning.addWidget(self.auto_enable)
        buttons = QHBoxLayout()
        self.enable_providers = QPushButton("Add and enable providers")
        dismiss = QPushButton("Dismiss")
        buttons.addWidget(self.enable_providers)
        buttons.addWidget(dismiss)
        buttons.addStretch()
        warning.addLayout(buttons)
        dismiss.clicked.connect(self.provider_warning.hide)
        dismiss.clicked.connect(lambda: self.auto_enable.setChecked(False))
        self.provider_warning.hide()
        layout.addWidget(self.provider_warning)

        actions = QHBoxLayout()
        self.scan = QPushButton("Scan for Links")
        self.scan.setToolTip("Scan provider pages, keep direct links and check discovered URLs with gallery-dl.")
        self.stop = QPushButton("Stop")
        self.stop.setEnabled(False)
        self.clear = QPushButton("Clear")
        self.summary = QLabel()
        for control in (self.scan, self.stop, self.clear):
            actions.addWidget(control)
        actions.addStretch()
        actions.addWidget(self.summary)
        layout.addLayout(actions)

        self.host_bar = QScrollArea()
        self.host_bar.setWidgetResizable(True)
        self.host_bar.setFrameShape(QScrollArea.NoFrame)
        self.host_bar.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.host_bar.setAccessibleName("Image hosts")
        layout.addWidget(self.host_bar)

        self.results = QTableWidget(0, 2)
        self.results.setHorizontalHeaderLabels(["Status", "Link"])
        self.results.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.results.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.results.verticalHeader().hide()
        self.results.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.results.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.results.setWordWrap(False)
        layout.addWidget(self.results, 1)
        bottom = QHBoxLayout()
        self.check = QPushButton("Check links")
        self.check.setToolTip("Check for gallery-dl support without opening pages.")
        self.download = QPushButton("Download")
        bottom.addWidget(self.check)
        bottom.addStretch()
        bottom.addWidget(self.download)
        layout.addLayout(bottom)
        self.input.textChanged.connect(self.reset)
        self.results.itemChanged.connect(self.update_download)
        self.clear.clicked.connect(self.input.clear)
        self.clear.clicked.connect(self.query.clear)
        self.query.textChanged.connect(self.update_clear)
        self.scan.clicked.connect(lambda: self.scan_requested.emit(self.inputs))
        self.check.clicked.connect(lambda: self.check_requested.emit(self.urls))
        self.download.clicked.connect(lambda: self.download_requested.emit(self.selected()))
        self.busy = self.has_folder = False
        self.reset()

    def reset(self):
        self.host_bar.hide()
        self.host_filters = {}
        self.results.setRowCount(0)
        self.inputs = input_urls(self.input)
        self.urls = self.inputs
        count = len(self.urls)
        self.summary.setText("1 link" if count == 1 else f"{count} links" if count else "")
        self.controls(self.busy, self.has_folder)

    def controls(self, busy, has_folder):
        self.busy = busy
        self.has_folder = has_folder
        self.query.setReadOnly(busy)
        self.input.setReadOnly(busy)
        self.provider_warning.setEnabled(not busy)
        self.host_bar.setEnabled(not busy)
        self.results.setEnabled(not busy)
        self.scan.setEnabled(bool(self.inputs) and not busy)
        self.check.setEnabled(bool(self.urls) and not busy)
        self.update_clear()
        self.update_download()

    def update_clear(self):
        self.clear.setEnabled(not self.busy and bool(self.query.text() or self.input.toPlainText()))

    def show_scanned(self, links):
        self.urls = links
        self.show_checked(links)
        self.summary.setText(f"Found {len(links)} supported links")

    def append_scanned(self, links):
        start = len(self.urls)
        self.urls.extend(links)
        self.fill_rows(start, links, set(links))
        self.summary.setText(f"Found {len(self.urls)} supported links")

    def show_checked(self, supported):
        matches = set(supported)
        self.row_hosts = [image_domain(urlsplit(url).hostname) if url in matches else None for url in self.urls]
        counts = Counter(host for host in self.row_hosts if host)
        panel = QWidget()
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("Image hosts"))
        self.host_filters = {}
        for host, count in sorted(counts.items()):
            checkbox = QCheckBox(f"{host} ({count})")
            checkbox.setChecked(True)
            checkbox.toggled.connect(self.filter_hosts)
            layout.addWidget(checkbox)
            self.host_filters[host] = checkbox
        layout.addStretch()
        self.host_bar.setWidget(panel)
        self.host_bar.setFixedHeight(panel.sizeHint().height() + self.host_bar.horizontalScrollBar().sizeHint().height())
        self.host_bar.setVisible(bool(counts))
        self.fill_rows(0, self.urls, matches)
        self.summary.setText(f"{len(matches)} of {len(self.urls)} supported")
        self.filter_hosts()

    def fill_rows(self, start, urls, matches):
        with QSignalBlocker(self.results):
            self.results.setRowCount(len(self.urls))
            for i, url in enumerate(urls, start):
                status = QTableWidgetItem("Supported" if url in matches else "Unsupported")
                if url in matches:
                    status.setCheckState(Qt.Checked)
                link = QTableWidgetItem(url)
                link.setToolTip(url)
                self.results.setItem(i, 0, status)
                self.results.setItem(i, 1, link)

    def filter_hosts(self):
        enabled = {host for host, box in self.host_filters.items() if box.isChecked()}
        all_hosts = len(enabled) == len(self.host_filters)
        for i, host in enumerate(self.row_hosts):
            self.results.setRowHidden(i, not all_hosts and host not in enabled)
        self.update_download()

    def selected(self):
        return [self.urls[i] for i in range(self.results.rowCount())
                if not self.results.isRowHidden(i) and self.results.item(i, 0).checkState() == Qt.Checked]

    def update_download(self):
        count = len(self.selected())
        self.download.setText(f"Download ({count})" if count else "Download")
        self.download.setEnabled(bool(count and self.has_folder and not self.busy))
