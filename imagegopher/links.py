import re
from collections import Counter

from PySide6.QtCore import QSignalBlocker, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .outputs import image_domain


def input_urls(field):
    return list(dict.fromkeys(line.strip() for line in field.toPlainText().splitlines() if line.strip()))


class ResultTable(QTableWidget):
    def __init__(self, header):
        super().__init__(0, 4)
        self.setHorizontalHeaderLabels(["", "Host", header, "Open"])
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.verticalHeader().hide()
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setWordWrap(False)
        self.cellClicked.connect(self.open_result)

    def open_result(self, row, column):
        if column == 3:
            QDesktopServices.openUrl(QUrl(self.item(row, 0).data(Qt.UserRole)))

    def append_entries(self, entries):
        start = self.rowCount()
        with QSignalBlocker(self):
            self.setRowCount(start + len(entries))
            for row, (url, label) in enumerate(entries, start):
                item = QTableWidgetItem()
                item.setData(Qt.UserRole, url)
                item.setToolTip(url)
                item.setCheckState(Qt.Checked)
                self.setItem(row, 0, item)
                self.setItem(row, 1, QTableWidgetItem(image_domain(QUrl(url).host())))
                title = QTableWidgetItem(label)
                title.setToolTip(url)
                self.setItem(row, 2, title)
                link = QTableWidgetItem("Open")
                font = self.font()
                font.setUnderline(True)
                link.setFont(font)
                link.setForeground(self.palette().link())
                link.setTextAlignment(Qt.AlignCenter)
                link.setToolTip(url)
                self.setItem(row, 3, link)

    def hosts(self):
        return (self.item(row, 1).text() for row in range(self.rowCount()))

    def checked_urls(self):
        return [self.item(row, 0).data(Qt.UserRole) for row in range(self.rowCount())
                if not self.isRowHidden(row) and self.item(row, 0).checkState() == Qt.Checked]


class ForumsTab(QWidget):
    send_requested = Signal(list)

    def __init__(self, settings):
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
        exclusions = QHBoxLayout()
        self.excluded_words = QLineEdit(settings.value("forums/excluded_words", "fake;&;and;tribute;others"))
        self.excluded_words.setAccessibleName("Excluded title words")
        self.excluded_words.setPlaceholderText("Separate words with semicolons")
        self.excluded_words.setClearButtonEnabled(True)
        self.filter_button = QPushButton("Filter")
        exclusions.addWidget(QLabel("Hide titles containing"))
        exclusions.addWidget(self.excluded_words)
        exclusions.addWidget(self.filter_button)
        layout.addLayout(exclusions)
        self.results = ResultTable("Title")
        self.results.setAccessibleName("Forum threads, boards and galleries")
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
        self.filter_button.clicked.connect(self.apply_exclusions)
        self.filter_button.clicked.connect(
            lambda: settings.setValue("forums/excluded_words", self.excluded_words.text()))
        self.results.itemChanged.connect(self.update_selection)
        self.send.clicked.connect(lambda: self.send_requested.emit(self.selected()))
        self.reset()
        self.apply_exclusions()

    def reset(self):
        self.entries = []
        self.results.setRowCount(0)
        self.update_selection()

    def keyword(self):
        return self.query.text().strip().strip('"').strip()

    def show_results(self, entries):
        self.reset()
        self.append_results(entries)

    def append_results(self, entries):
        start = len(self.entries)
        self.entries.extend(entries)
        self.results.append_entries(entries)
        term = self.keyword().casefold() if self.filter_titles.isChecked() else ""
        for row, (_, title) in enumerate(entries, start):
            self.results.setRowHidden(row, self.hide_title(title, term))
        self.update_selection()

    def apply_exclusions(self):
        words = (part.strip() for part in self.excluded_words.text().split(";"))
        self.exclusions = [
            re.compile(r"\b" + re.escape(word) + r"\b" if word.isalnum() else re.escape(word), re.I)
            for word in words if word
        ]
        self.apply_filter()

    def hide_title(self, title, term):
        return term not in title.casefold() or any(pattern.search(title) for pattern in self.exclusions)

    def apply_filter(self):
        term = self.keyword().casefold() if self.filter_titles.isChecked() else ""
        for row, (_, title) in enumerate(self.entries):
            self.results.setRowHidden(row, self.hide_title(title, term))
        self.update_selection()

    def selected(self):
        return self.results.checked_urls()

    def update_selection(self):
        count = len(self.selected())
        visible = sum(not self.results.isRowHidden(i) for i in range(len(self.entries)))
        self.summary.setText(f"{count} checked · {visible} of {len(self.entries)} results")
        self.send.setEnabled(bool(count) and not self.busy)

    def controls(self, busy, ready):
        self.busy = busy
        self.query.setReadOnly(busy)
        self.search.setEnabled(bool(self.keyword() and ready and not busy))
        self.update_selection()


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
        self.input.setPlaceholderText("Paste gallery lists, pages or direct links, one per line")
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
        self.scan.setToolTip("Expand gallery lists, scan pages and keep links supported by gallery-dl.")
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

        self.results = ResultTable("Link")
        layout.addWidget(self.results, 1)
        bottom = QHBoxLayout()
        self.check = QPushButton("Check links")
        self.check.setToolTip("Check for gallery-dl support without opening pages.")
        self.auto_download = QCheckBox("Automatically download after scan")
        self.download = QPushButton("Download")
        bottom.addWidget(self.check)
        bottom.addStretch()
        bottom.addWidget(self.auto_download)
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
        self.urls.extend(links)
        self.results.append_entries([(url, url) for url in links])
        self.summary.setText(f"Found {len(self.urls)} supported links")

    def show_checked(self, supported):
        self.results.setRowCount(0)
        self.results.append_entries([(url, url) for url in supported])
        counts = Counter(self.results.hosts())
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
        self.summary.setText(f"{len(supported)} of {len(self.urls)} supported")
        self.filter_hosts()

    def filter_hosts(self):
        enabled = {host for host, box in self.host_filters.items() if box.isChecked()}
        for i, host in enumerate(self.results.hosts()):
            self.results.setRowHidden(i, host not in enabled)
        self.update_download()

    def selected(self):
        return self.results.checked_urls()

    def update_download(self):
        count = len(self.selected())
        self.download.setText(f"Download ({count})" if count else "Download")
        self.download.setEnabled(bool(count and self.has_folder and not self.busy))
