from PySide6.QtCore import QItemSelection, QItemSelectionModel, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QListWidget, QStyle, QStyledItemDelegate


SAVED_ROLE = Qt.UserRole + 4
TILE_WIDTH = 208


class ThumbnailDelegate(QStyledItemDelegate):
    width = TILE_WIDTH
    masonry = False

    def sizeHint(self, option, index):
        height = self.width * 3 // 4
        icon = index.data(Qt.DecorationRole)
        if self.masonry and not icon.isNull():
            size = icon.availableSizes()[0]
            height = round(self.width * size.height() / size.width())
        return QSize(self.width, height + self.caption_height(option))

    @staticmethod
    def caption_height(option):
        return 2 * option.fontMetrics.height() + 8

    def paint(self, painter, option, index):
        painter.save()
        palette = option.palette
        saved = index.data(SAVED_ROLE)
        selected = not saved and option.state & QStyle.State_Selected
        preview = option.rect.adjusted(0, 0, 0, -self.caption_height(option))
        painter.fillRect(option.rect, palette.base())
        area = preview
        if selected:
            painter.fillRect(preview, palette.highlight())
            area = preview.adjusted(3, 3, -3, -3)
            painter.fillRect(area, palette.base())

        icon = index.data(Qt.DecorationRole)
        bounds = area
        if not icon.isNull():
            pixmap = icon.pixmap(icon.availableSizes()[0])
            size = pixmap.size().scaled(area.size(), Qt.KeepAspectRatio)
            bounds = QStyle.alignedRect(option.direction, Qt.AlignCenter, size, area)
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawPixmap(bounds, pixmap)

        painter.setFont(option.font)
        painter.setPen(palette.text().color())
        line = QRect(preview.left() + 3, preview.bottom() + 5, preview.width() - 6, option.fontMetrics.height())
        for text in index.data(Qt.DisplayRole).splitlines():
            painter.drawText(line, Qt.AlignCenter, option.fontMetrics.elidedText(text, Qt.ElideRight, line.width()))
            line.translate(0, line.height())

        self.paint_status(painter, palette, area, bounds, saved)
        painter.restore()

    @staticmethod
    def paint_status(painter, palette, area, bounds, saved):
        # Anchor to the image, keeping the badge within very narrow or shallow previews.
        side = min(24, area.width(), area.height())
        x = max(area.left(), bounds.right() + 1 - side - 5)
        y = min(area.bottom() + 1 - side, bounds.top() + 5)
        painter.translate(x, y)
        painter.scale(side / 24, side / 24)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(palette.highlight() if saved else palette.base())
        painter.drawEllipse(0, 0, 24, 24)
        ink = palette.highlightedText() if saved else palette.text()
        painter.setPen(QPen(ink, 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        if saved:
            painter.drawPolyline([QPoint(6, 12), QPoint(10, 16), QPoint(18, 8)])
        else:
            painter.drawLine(12, 5, 12, 14)
            painter.drawPolyline([QPoint(8, 10), QPoint(12, 14), QPoint(16, 10)])
            painter.drawPolyline([QPoint(6, 15), QPoint(6, 18), QPoint(18, 18), QPoint(18, 15)])


class ThumbnailGrid(QListWidget):
    def __init__(self):
        super().__init__()
        self.thumbnails = ThumbnailDelegate(self)
        self.setItemDelegate(self.thumbnails)
        self.setViewMode(QListWidget.IconMode)
        self.setMovement(QListWidget.Free)
        self.setDragDropMode(QListWidget.NoDragDrop)
        self.setResizeMode(QListWidget.Adjust)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setSelectionMode(QListWidget.ExtendedSelection)

    def set_layout(self, mode):
        self.thumbnails.masonry = mode == "Masonry"
        self.doItemsLayout()

    def doItemsLayout(self):
        gap = 6
        width = self.viewport().width()
        columns = max(1, round((width + gap) / (TILE_WIDTH + gap)))
        self.thumbnails.width = (width + gap) // columns - gap
        super().doItemsLayout()
        heights = [0] * columns
        for row in range(self.count()):
            if self.isRowHidden(row):
                continue
            index = self.model().index(row, 0)
            column = heights.index(min(heights))
            x = column * (self.thumbnails.width + gap)
            self.setPositionForIndex(QPoint(x, heights[column]), index)
            heights[column] += self.rectForIndex(index).height() + gap
        self.resizeContents(width, max(0, max(heights) - gap))
        self.updateGeometries()

    def set_select_mode(self, enabled):
        self.setSelectionMode(QListWidget.MultiSelection if enabled else QListWidget.ExtendedSelection)

    def eligible(self, row):
        return not self.isRowHidden(row) and bool(self.item(row).flags() & Qt.ItemIsSelectable)

    def eligible_selection(self, first, last):
        selection = QItemSelection()
        model = self.model()
        start = first
        for row in range(first, last + 2):
            if row > last or not self.eligible(row):
                if start < row:
                    selection.select(model.index(start, 0), model.index(row - 1, 0))
                start = row + 1
        return selection

    def selectAll(self):
        selection = self.eligible_selection(0, self.count() - 1)
        self.selectionModel().select(selection, QItemSelectionModel.ClearAndSelect)

    def invert_selection(self):
        self.selectionModel().select(self.eligible_selection(0, self.count() - 1), QItemSelectionModel.Toggle)

    def mousePressEvent(self, event):
        # Qt's icon view uses a geometric rectangle for Shift. Search ranges follow model order.
        if (self.selectionMode() == QListWidget.ExtendedSelection and event.button() == Qt.LeftButton
                and event.modifiers() == Qt.ShiftModifier and self.currentRow() >= 0):
            target = self.indexAt(event.position().toPoint())
            if target.isValid() and self.eligible(target.row()):
                first, last = sorted((self.currentRow(), target.row()))
                selection = self.eligible_selection(first, last)
                self.selectionModel().select(selection, QItemSelectionModel.ClearAndSelect)
                return
        super().mousePressEvent(event)
