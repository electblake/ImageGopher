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


class HostBar(QWidget):
    changed = Signal()

    def __init__(self, title):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        header.addWidget(QLabel(title))
        self.selection_count = QLabel()
        header.addWidget(self.selection_count)
        self.select_all = QPushButton("Select All")
        self.deselect_all = QPushButton("Deselect All")
        self.invert_selection = QPushButton("Invert Selection")
        self.select_all.clicked.connect(lambda: self.set_all_checked(True))
        self.deselect_all.clicked.connect(lambda: self.set_all_checked(False))
        self.invert_selection.clicked.connect(lambda: self.set_all_checked(None))
        header.addWidget(self.select_all)
        header.addWidget(self.deselect_all)
        header.addWidget(self.invert_selection)
        header.addStretch()
        layout.addLayout(header)
        self.area = QScrollArea()
        self.area.setAccessibleName(title)
        self.area.setFrameShape(QScrollArea.NoFrame)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.area)
        self.boxes = {}
        self.counts = Counter()
        self.changed.connect(self.update_count)

    def update_count(self):
        selected = sum(box.isChecked() for box in self.boxes.values())
        self.selection_count.setText(f"({selected}/{len(self.boxes)})")

    def set_all_checked(self, checked):
        for box in self.boxes.values():
            with QSignalBlocker(box):
                box.setChecked(not box.isChecked() if checked is None else checked)
        self.changed.emit()

    def clear(self):
        self.hide()
        self.boxes.clear()
        self.counts.clear()
        self.update_count()
        self.area.setWidget(QWidget())

    def add_hosts(self, hosts):
        self.counts.update(hosts)
        for host, count in sorted(self.counts.items()):
            if host not in self.boxes:
                box = QCheckBox(self.area.widget())
                box.setChecked(True)
                box.toggled.connect(self.changed)
                self.boxes[host] = box
                box.show()
            self.boxes[host].setText(f"{host} ({count})")
        self.update_count()
        self.reflow()
        self.setVisible(bool(self.boxes))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow()

    def reflow(self):
        if not self.boxes:
            return
        width = self.width() - self.area.verticalScrollBar().sizeHint().width()
        gap = self.layout().spacing()
        height = max(box.sizeHint().height() for box in self.boxes.values())
        x = y = 0
        for host in sorted(self.boxes):
            box = self.boxes[host]
            size = box.sizeHint().width()
            if x and x + size > width:
                x = 0
                y += height + gap
            box.setGeometry(x, y, size, height)
            x += size + 2 * gap
        self.area.widget().resize(width, y + height)
        self.area.setFixedHeight(min(y + height, 4 * height + 3 * gap))


class ResultTable(QTableWidget):
    checks_changed = Signal()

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
        self.itemChanged.connect(self.checks_changed)
        self.select_all = QPushButton("Select All")
        self.deselect_all = QPushButton("Deselect All")
        self.invert_selection = QPushButton("Invert Selection")
        self.select_all.clicked.connect(lambda: self.set_visible_checks(Qt.Checked))
        self.deselect_all.clicked.connect(lambda: self.set_visible_checks(Qt.Unchecked))
        self.invert_selection.clicked.connect(lambda: self.set_visible_checks(None))

    def add_to(self, layout):
        layout.addWidget(self, 1)
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Visible results"))
        self.selection_count = QLabel()
        controls.addWidget(self.selection_count)
        controls.addWidget(self.select_all)
        controls.addWidget(self.deselect_all)
        controls.addWidget(self.invert_selection)
        controls.addStretch()
        layout.addLayout(controls)

    def visible_items(self):
        return (self.item(row, 0) for row in range(self.rowCount()) if not self.isRowHidden(row))

    def update_counts(self):
        checked = visible = 0
        for item in self.visible_items():
            visible += 1
            checked += item.checkState() == Qt.Checked
        self.selection_count.setText(f"({checked}/{visible})")
        return checked, visible

    def set_visible_checks(self, state):
        with QSignalBlocker(self):
            for item in self.visible_items():
                if state is None:
                    item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)
                else:
                    item.setCheckState(state)
        self.checks_changed.emit()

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

    def hosts(self, start=0):
        return (self.item(row, 1).text() for row in range(start, self.rowCount()))

    def checked_urls(self):
        return [item.data(Qt.UserRole) for item in self.visible_items() if item.checkState() == Qt.Checked]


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
        self.host_bar = HostBar("Hosts")
        self.host_filters = self.host_bar.boxes
        self.host_bar.changed.connect(self.apply_filter)
        layout.addWidget(self.host_bar)
        self.results = ResultTable("Title")
        self.results.setAccessibleName("Forum threads, boards and galleries")
        self.results.add_to(layout)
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
        self.results.checks_changed.connect(self.update_selection)
        self.send.clicked.connect(lambda: self.send_requested.emit(self.selected()))
        self.reset()
        self.apply_exclusions()

    def reset(self):
        self.entries = []
        self.host_bar.clear()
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
        self.host_bar.add_hosts(self.results.hosts(start))
        self.filter_rows(start)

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
        self.filter_rows(0)

    def filter_rows(self, start):
        term = self.keyword().casefold() if self.filter_titles.isChecked() else ""
        for row, host in enumerate(self.results.hosts(start), start):
            hidden = not self.host_filters[host].isChecked() or self.hide_title(self.entries[row][1], term)
            self.results.setRowHidden(row, hidden)
        self.update_selection()

    def selected(self):
        return self.results.checked_urls()

    def update_selection(self):
        count, visible = self.results.update_counts()
        self.summary.setText(f"{count} checked - {visible} of {len(self.entries)} results")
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
        self.query.setPlaceholderText("Optional - Leave blank for a numbered collection")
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

        self.host_bar = HostBar("Image hosts")
        self.host_filters = self.host_bar.boxes
        self.host_bar.changed.connect(self.filter_hosts)
        layout.addWidget(self.host_bar)

        self.results = ResultTable("Link")
        self.results.add_to(layout)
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
        self.results.checks_changed.connect(self.update_download)
        self.clear.clicked.connect(self.input.clear)
        self.clear.clicked.connect(self.query.clear)
        self.query.textChanged.connect(self.update_clear)
        self.scan.clicked.connect(lambda: self.scan_requested.emit(self.inputs))
        self.check.clicked.connect(lambda: self.check_requested.emit(self.urls))
        self.download.clicked.connect(lambda: self.download_requested.emit(self.selected()))
        self.busy = self.has_folder = False
        self.reset()

    def reset(self):
        self.host_bar.clear()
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
        self.results.select_all.setEnabled(not busy)
        self.results.deselect_all.setEnabled(not busy)
        self.results.invert_selection.setEnabled(not busy)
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
        self.update_download()
        self.summary.setText(f"Found {len(self.urls)} supported links")

    def show_checked(self, supported):
        self.results.setRowCount(0)
        self.results.append_entries([(url, url) for url in supported])
        self.host_bar.clear()
        self.host_bar.add_hosts(self.results.hosts())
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
        count, _ = self.results.update_counts()
        self.download.setText(f"Download ({count})" if count else "Download")
        self.download.setEnabled(bool(count and self.has_folder and not self.busy))
