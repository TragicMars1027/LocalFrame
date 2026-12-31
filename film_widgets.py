from html import escape
from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QPushButton,
                               QStyle, QStyledItemDelegate, QToolTip, QWidget)
from PySide6.QtWidgets import QStyleOptionViewItem


class FilmCaptionDelegate(QStyledItemDelegate):
    """Keep both caption lines inside the padded film cell, not the model."""
    marker_color = None

    def paint(self, painter, option, index):
        view = self.parent()
        if view.isWrapping() and view.viewMode() == view.ViewMode.IconMode:
            self.paint_grid_card(painter, option, index)
            return
        if view.isWrapping() or view.flow() != view.Flow.LeftToRight:
            super().paint(painter, option, index)
            return
        from PySide6.QtGui import QIcon
        self.initStyleOption(option, index)
        source_text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        lines = source_text.splitlines()
        base = QStyleOptionViewItem(option)
        base.text = ""
        base.icon = QIcon()
        view.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, base, painter, view)
        rect = option.rect.adjusted(8, 5, -8, -5)
        icon_size = view.iconSize()
        icon_rect = QRect(rect.center().x() - icon_size.width() // 2, rect.top(), icon_size.width(), icon_size.height())
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(icon, QIcon) and not icon.isNull():
            mode = QIcon.Mode.Selected if option.state & QStyle.State_Selected else QIcon.Mode.Normal
            pixmap = icon.pixmap(icon_size, mode, QIcon.State.On if option.state & QStyle.State_Selected else QIcon.State.Off)
            if not pixmap.isNull():
                fitted=pixmap.scaled(icon_rect.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                target=QRect(icon_rect.center().x()-fitted.width()//2, icon_rect.center().y()-fitted.height()//2, fitted.width(), fitted.height())
                painter.drawPixmap(target, fitted)
        icon_rect = icon_rect.intersected(rect)
        text_rect = QRect(rect.left(), icon_rect.bottom() + 2, rect.width(), max(1, rect.bottom() - icon_rect.bottom() - 2))
        line_height = option.fontMetrics.lineSpacing()
        painter.save()
        painter.setFont(option.font)
        color = option.palette.color(option.palette.ColorRole.HighlightedText if option.state & QStyle.State_Selected else option.palette.ColorRole.Text)
        painter.setPen(color)
        first = lines[0] if lines else ""
        second = lines[1] if len(lines) > 1 else ""
        painter.drawText(QRect(text_rect.left(), text_rect.top(), text_rect.width(), line_height), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, first)
        painter.drawText(QRect(text_rect.left(), text_rect.top() + line_height, text_rect.width(), line_height), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, second)
        painter.restore()

        if (option.state & QStyle.State_Selected and not view.isWrapping()
                and view.flow() == view.Flow.LeftToRight):
            rect = option.rect
            width = min(24, rect.width())
            ink = self.marker_color or option.palette.highlight().color()
            painter.fillRect(rect.x() + (rect.width() - width) // 2, rect.bottom() - 3, width, 2, ink)

    def paint_grid_card(self, painter, option, index):
        """Fixed photo card: complete fitted image plus two filename lines."""
        from PySide6.QtGui import QIcon
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = option.rect.adjusted(5, 5, -5, -5)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        if selected:
            fill = QColor(self.marker_color or option.palette.highlight().color())
            fill.setAlpha(46)
            edge = QColor(self.marker_color or option.palette.highlight().color())
            edge.setAlpha(150)
            painter.setPen(edge)
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, 14, 14)
        elif hovered:
            fill = QColor(255, 255, 255, 18)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(rect, 14, 14)

        lines = str(index.data(Qt.ItemDataRole.DisplayRole) or "").splitlines()
        first = lines[0] if lines else ""
        second = lines[1] if len(lines) > 1 else ""
        line_height = option.fontMetrics.lineSpacing()
        text_h = line_height * 2 + 4
        image_rect = QRect(rect.x() + 9, rect.y() + 9,
                           rect.width() - 18, rect.height() - text_h - 18)

        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(icon, QIcon) and not icon.isNull() and image_rect.width() > 0:
            mode = QIcon.Mode.Selected if selected else QIcon.Mode.Normal
            pixmap = icon.pixmap(image_rect.size(), mode,
                                 QIcon.State.On if selected else QIcon.State.Off)
            if not pixmap.isNull():
                fitted = pixmap.scaled(image_rect.size(),
                                       Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation)
                target = QRect(image_rect.center().x() - fitted.width() // 2,
                               image_rect.center().y() - fitted.height() // 2,
                               fitted.width(), fitted.height())
                painter.drawPixmap(target, fitted)

        text_color = option.palette.color(
            option.palette.ColorRole.HighlightedText if selected else option.palette.ColorRole.Text)
        muted = QColor(text_color)
        muted.setAlpha(170)
        text_rect = QRect(rect.x() + 10, image_rect.bottom() + 5,
                          rect.width() - 20, line_height)
        painter.setFont(option.font)
        painter.setPen(text_color)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         option.fontMetrics.elidedText(first, Qt.TextElideMode.ElideMiddle, text_rect.width()))
        painter.setPen(muted)
        second_rect = QRect(text_rect.x(), text_rect.y() + line_height,
                            text_rect.width(), line_height)
        painter.drawText(second_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         option.fontMetrics.elidedText(second, Qt.TextElideMode.ElideMiddle, second_rect.width()))
        painter.restore()

    def sizeHint(self, option, index):
        view = self.parent()
        if view.isWrapping() and view.viewMode() == view.ViewMode.IconMode:
            grid_size = view.gridSize()
            if grid_size.isValid() and grid_size.width() > 1 and grid_size.height() > 1:
                return grid_size
            return QSize(224, 190)
        if view.isWrapping() or view.flow() != view.Flow.LeftToRight:
            return super().sizeHint(option, index)
        metrics = view.fontMetrics()
        lines = str(index.data() or "").splitlines()
        width = max([view.iconSize().width()] + [metrics.horizontalAdvance(t) for t in lines])
        return QSize(width + 24, film_cell_height(view))

    def helpEvent(self, event, view, option, index):
        if index.isValid() and event.type() == event.Type.ToolTip:
            QToolTip.showText(event.globalPos(), "<pre>" + escape(str(index.data())) + "</pre>", view)
            return True
        return super().helpEvent(event, view, option, index)


def film_cell_height(view):
    return view.iconSize().height() + 2 * view.fontMetrics().lineSpacing() + 18


def size_filmstrip(view, frame, thumb):
    view.setIconSize(QSize(thumb + 28, max(42, int(thumb * .64))))
    view.setUniformItemSizes(False)
    view.setGridSize(QSize())  # each cell can grow to fit its own filename
    view.setHorizontalScrollMode(view.ScrollMode.ScrollPerPixel)
    margins = frame.layout().contentsMargins() if frame.layout() else frame.contentsMargins()
    view.ensurePolished()
    scrollbar = view.style().pixelMetric(QStyle.PM_ScrollBarExtent, None, view)
    frame.setMinimumHeight(film_cell_height(view) + scrollbar + 2 * view.frameWidth()
                           + margins.top() + margins.bottom() + 4)
    view.scheduleDelayedItemsLayout()


class FormatButton(QPushButton):
    """Format switch button with a distinct double-click activation gesture."""

    doubleClicked = Signal()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.doubleClicked.emit()
            return
        super().mouseDoubleClickEvent(event)


class FormatButtons(QWidget):
    """All format buttons stay visible; format counts are small and fixed."""
    currentIndexChanged = Signal(int)
    fileActivated = Signal(int)

    def __init__(self):
        super().__init__()
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(6)
        self.group = QButtonGroup(self)
        self.group.idClicked.connect(self.setCurrentIndex)
        self._index = -1
        self.setSizePolicy(self.sizePolicy().horizontalPolicy(), self.sizePolicy().verticalPolicy())

    def count(self):
        return len(self.group.buttons())

    def clear(self):
        for button in self.group.buttons():
            self.group.removeButton(button)
            self.row.removeWidget(button)
            button.hide()
            button.deleteLater()
        self._index = -1

    def addItem(self, label, tooltip, path=None):
        button = FormatButton(label)
        button.setObjectName("formatButton")
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip.split("\n")[0])
        button.setCheckable(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setProperty("filePath", str(path) if path is not None else "")
        self.group.addButton(button, self.count())
        self.row.addWidget(button)
        button.doubleClicked.connect(
            lambda index=self.group.id(button): self.fileActivated.emit(index)
        )

    def currentIndex(self):
        return self._index

    def setCurrentIndex(self, index):
        button = self.group.button(index)
        if button is None or self._index == index:
            return
        self._index = index
        button.setChecked(True)
        self.currentIndexChanged.emit(index)
