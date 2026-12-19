from collections import deque
from time import monotonic

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QHBoxLayout, QProgressBar, QPushButton, QSizePolicy, QWidget
from tqdm import tqdm


class ProgressBar(QProgressBar):
    """Draw the same readable label on both sides of the fill, including busy bars."""

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.timer = QTimer(self, interval=250)
        self.timer.timeout.connect(self.refresh)
        self.ticks = 0
        self.label = ""

    def begin(self, message, total=0):
        self.message = message
        self.detail = ""
        self.completed = 0
        self.started = monotonic()
        self.paused_at = None
        self.samples = deque([(0, 0)])
        self.setRange(0, total)
        self.setValue(0)
        self.refresh()
        self.timer.start()

    def pause(self, paused):
        if paused and self.paused_at is None:
            self.paused_at = monotonic()
        elif not paused and self.paused_at is not None:
            self.started += monotonic() - self.paused_at
            self.paused_at = None
        self.refresh()

    def report(self, completed, detail="", total=None):
        if total is not None:
            self.setMaximum(total)
        self.completed = completed
        self.detail = detail
        if self.maximum():
            self.setValue(completed)
        self.refresh()

    def refresh(self):
        paused = self.paused_at is not None
        elapsed = (self.paused_at if paused else monotonic()) - self.started
        if elapsed > self.samples[-1][0]:
            self.samples.append((elapsed, self.completed))
        while len(self.samples) > 1 and self.samples[1][0] <= elapsed - 30:
            self.samples.popleft()
        since, previous = self.samples[0]
        total = self.maximum()
        fields = [f"{self.completed * 100 // total}%"] if total else []
        fields.append(self.message)
        if self.detail:
            fields.append(self.detail)
        if total:
            fields.append(f"{self.completed:,}/{total:,}")
        if elapsed > since:
            rate = (self.completed - previous) / (elapsed - since)
            fields.append(f"{rate:.2f} it/s")
        fields.append(tqdm.format_interval(int(elapsed)))
        if total:
            left = total - self.completed
            fields.append(f"{left:,} left")
            if elapsed > since and rate and left and not paused:
                fields.append("ETA " + tqdm.format_interval(round(left / rate)))
        self.label = "   ".join(fields)
        self.setAccessibleName(self.label)
        if not paused:
            self.ticks += 1
        self.resize_label()
        self.update()

    def text(self):
        return self.label

    def resize_label(self):
        bounds = self.fontMetrics().boundingRect(0, 0, max(1, self.width() - 16), 1000,
                                                 Qt.TextWordWrap, self.label)
        self.setFixedHeight(bounds.height() + 10)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resize_label()

    def paintEvent(self, event):
        painter = QPainter(self)
        palette = self.palette()
        area = self.rect()
        painter.fillRect(area, palette.base())
        if self.maximum():
            fill = area.width() * self.value() // self.maximum()
            span = area.adjusted(0, 0, fill - area.width(), 0)
        else:
            width = area.width() // 4
            x = (self.ticks * 12) % (area.width() + width) - width
            span = area.adjusted(x, 0, x + width - area.width(), 0)
        flags = Qt.AlignCenter | Qt.TextWordWrap
        painter.setPen(palette.text().color())
        painter.drawText(area.adjusted(8, 0, -8, 0), flags, self.label)
        painter.setClipRect(span)
        painter.fillRect(area, palette.highlight())
        painter.setPen(palette.highlightedText().color())
        painter.drawText(area.adjusted(8, 0, -8, 0), flags, self.label)
        painter.end()


class QueueRow(QWidget):
    def __init__(self, layout, pause, stop, clear):
        super().__init__()
        controls = QHBoxLayout(self)
        controls.setContentsMargins(0, 0, 0, 0)
        self.pause = QPushButton("Pause", checkable=True)
        self.stop = QPushButton("Stop")
        self.clear = QPushButton("Clear")
        self.bar = ProgressBar()
        for widget in (self.pause, self.stop, self.clear, self.bar):
            controls.addWidget(widget)
        self.pause.clicked.connect(pause)
        self.stop.clicked.connect(stop)
        if clear is None:
            self.clear.setEnabled(False)
        else:
            self.clear.clicked.connect(clear)
        layout.addWidget(self)
        self.hide()

    def begin(self, message, total=0):
        self.setEnabled(True)
        self.pause.setChecked(False)
        self.pause.setText("Pause")
        self.bar.begin(message, total)
        self.show()

    def set_paused(self, paused):
        self.pause.setText("Resume" if self.pause.isChecked() else "Pause")
        self.bar.pause(paused)

    def finish(self):
        self.bar.timer.stop()
        self.hide()
