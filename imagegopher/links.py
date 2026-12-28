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


def selection_buttons(layout, select_all, select_none, invert):
    buttons = []
    for label, action in (("Select All", select_all), ("Select None", select_none), ("Invert Selection", invert)):
        button = QPushButton(label)
        button.clicked.connect(action)
        layout.addWidget(button)
        buttons.append(button)
    return buttons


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
        self.select_all, self.select_none, self.invert_selection = selection_buttons(
            header, lambda: self.set_all_checked(True), lambda: self.set_all_checked(False),
            lambda: self.set_all_checked(None))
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
    counts_changed = Signal()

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
        self.counts = Counter()
        self.itemChanged.connect(self.checks_changed)

    def add_to(self, layout):
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Visible results"))
        self.selection_count = QLabel()
        controls.addWidget(self.selection_count)
        self.select_all, self.select_none, self.invert_selection = selection_buttons(
            controls, lambda: self.set_visible_checks(Qt.Checked), lambda: self.set_visible_checks(Qt.Unchecked),
            lambda: self.set_visible_checks(None))
        controls.addStretch()
        layout.addLayout(controls)
        layout.addWidget(self, 1)

    def visible_items(self):
        return (self.item(row, 0) for row in range(self.rowCount()) if not self.isRowHidden(row))

    def update_counts(self):
        counts = Counter()
        checked = visible = 0
        for item in self.visible_items():
            counts[self.item(item.row(), 1).text()] += 1
            visible += 1
            checked += item.checkState() == Qt.Checked
        if counts != self.counts:
            self.counts = counts
            self.counts_changed.emit()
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
        for widget in (self.query, self.search):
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
        self.excluded_words.setToolTip("Matches parts of titles as you type. 'and' matches only a whole word.")
        exclusions.addWidget(QLabel("Hide titles containing"))
        exclusions.addWidget(self.excluded_words)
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
        self.excluded_words.textChanged.connect(self.apply_exclusions)
        self.excluded_words.textChanged.connect(
            lambda text: settings.setValue("forums/excluded_words", text))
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
            re.compile(r"\band\b" if word.casefold() == "and" else re.escape(word), re.I)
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

        actions = QHBoxLayout()
        self.scan = QPushButton("Scan for Links")
        self.scan.setToolTip("Expand gallery lists, scan pages and keep links supported by gallery-dl.")
        self.clear = QPushButton("Clear")
        self.summary = QLabel()
        for control in (self.scan, self.clear):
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
        self.revision = 0
        self.busy = self.has_folder = False
        self.reset()

    def reset(self):
        self.host_bar.clear()
        self.results.setRowCount(0)
        self.revision += 1
        self.inputs = input_urls(self.input)
        self.urls = self.inputs.copy()
        count = len(self.urls)
        self.summary.setText("1 link" if count == 1 else f"{count} links" if count else "")
        self.controls(self.busy, self.has_folder)

    def remove_queued(self, queued):
        # A scanned page can expand to many URLs. Keep only the pending URLs
        # as inputs so scanning again cannot expand the original page again.
        remaining = [url for url in self.urls if url not in queued]
        if not remaining:
            self.input.setPlainText("")
            return
        hidden = {host for host, box in self.host_filters.items() if not box.isChecked()}
        with QSignalBlocker(self.results):
            for row in reversed(range(self.results.rowCount())):
                if self.results.item(row, 0).data(Qt.UserRole) in queued:
                    self.results.removeRow(row)
        with QSignalBlocker(self.input):
            self.input.setPlainText("\n".join(remaining))
        self.revision += 1
        self.inputs = remaining
        self.urls = remaining.copy()
        self.host_bar.clear()
        self.host_bar.add_hosts(self.results.hosts())
        for host in hidden.intersection(self.host_filters):
            self.host_filters[host].setChecked(False)
        self.filter_hosts()
        self.summary.setText(f"{len(remaining)} remaining" if remaining else "")
        self.controls(self.busy, self.has_folder)

    def controls(self, busy, has_folder):
        self.busy = busy
        self.has_folder = has_folder
        self.query.setReadOnly(busy)
        self.input.setReadOnly(busy)
        self.host_bar.setEnabled(not busy)
        self.results.setEnabled(not busy)
        self.results.select_all.setEnabled(not busy)
        self.results.select_none.setEnabled(not busy)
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
