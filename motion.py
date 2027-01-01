"""Reusable motion and list widgets for the glass UI.

This module is deliberately view-only: it never reads or writes catalog,
mark, face or preference data.  Animations can be disabled globally when the
user chooses reduced motion or turns motion off.
"""
from __future__ import annotations

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QEvent,
    QPoint,
    QPropertyAnimation,
    QRectF,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QGraphicsOpacityEffect, QListWidget, QPushButton, QWidget

_motion_enabled = True


def set_motion_enabled(enabled: bool) -> None:
    global _motion_enabled
    _motion_enabled = bool(enabled)


def motion_enabled() -> bool:
    return _motion_enabled


def fade_in(widget: QWidget, duration: int = 170) -> QPropertyAnimation | None:
    """Fade a page in. Existing non-opacity graphics effects are left alone."""
    if widget is None or not _motion_enabled:
        return None
    effect = widget.graphicsEffect()
    if not isinstance(effect, QGraphicsOpacityEffect):
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
    effect.setOpacity(0.0)
    animation = QPropertyAnimation(effect, b"opacity", widget)
    animation.setDuration(duration)
    animation.setStartValue(0.0)
    animation.setEndValue(1.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    def cleanup():
        # Only remove the effect if this animation still owns it.
        if widget.graphicsEffect() is effect:
            widget.setGraphicsEffect(None)

    animation.finished.connect(cleanup)
    animation.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)
    return animation


class SlidingNavIndicator(QWidget):
    """A thin accent bar that slides between exclusive text navigation buttons.

    The app deliberately avoids a filled selected capsule; this indicator is
    only a 3px rail, while the button text supplies the selected emphasis.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._accent = QColor("#dc4c68")
        self._buttons: list[QPushButton] = []
        self._bar_height = 18
        self._x = 3
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hide()
        self._animation = QPropertyAnimation(self, b"pos", self)
        self._animation.setDuration(170)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    def set_accent(self, color) -> None:
        self._accent = QColor(color)
        self.update()

    def attach(self, buttons: list[QPushButton]) -> None:
        self._buttons = list(buttons)
        for button in self._buttons:
            button.toggled.connect(self._on_button_toggled)
        self.sync_to_checked(animate=False)

    def _on_button_toggled(self, checked: bool) -> None:
        if checked:
            self.move_to_button(self.sender(), animate=True)

    def checked_button(self):
        return next((b for b in self._buttons if b.isChecked()), None)

    def target_pos(self, button: QPushButton) -> QPoint:
        top_left = button.mapTo(self.parentWidget(), QPoint(0, 0))
        y = top_left.y() + max(0, (button.height() - self._bar_height) // 2)
        return QPoint(self._x, y)

    def move_to_button(self, button, *, animate: bool = True) -> None:
        if button is None or self.parentWidget() is None:
            self.hide()
            return
        target = self.target_pos(button)
        self.resize(3, self._bar_height)
        self.show()
        self.raise_()
        if not animate or not _motion_enabled or self.pos().isNull():
            self._animation.stop()
            self.move(target)
            return
        self._animation.stop()
        self._animation.setStartValue(QPoint(self.pos()))
        self._animation.setEndValue(target)
        self._animation.start()

    def sync_to_checked(self, *, animate: bool = False) -> None:
        button = self.checked_button()
        if button is None:
            self.hide()
        else:
            self.move_to_button(button, animate=animate)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = QColor(self._accent)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(self.rect(), 1.5, 1.5)
        painter.end()


class ComboList(QListWidget):
    """QListWidget with the small QComboBox-compatible API used by MainWindow.

    It lets folder/people selectors live as persistent lists while keeping the
    existing data flow (currentData/findData/itemText/... ) unchanged.
    """

    currentIndexChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setUniformItemSizes(True)
        self.currentRowChanged.connect(self._emit_index)

    def _emit_index(self, row: int) -> None:
        self.currentIndexChanged.emit(row)

    # ---- QComboBox-compatible API ----
    def addItem(self, text: str, data=None) -> None:  # type: ignore[override]
        super().addItem(text)
        if data is not None:
            self.item(self.count() - 1).setData(Qt.ItemDataRole.UserRole, data)

    def itemData(self, index: int, role=Qt.ItemDataRole.UserRole):
        item = self.item(index)
        return None if item is None else item.data(role)

    def currentData(self, role=Qt.ItemDataRole.UserRole):
        item = self.currentItem()
        return None if item is None else item.data(role)

    def findData(self, data, role=Qt.ItemDataRole.UserRole) -> int:
        for i in range(self.count()):
            if self.itemData(i, role) == data:
                return i
        return -1

    def currentIndex(self) -> int:
        return self.currentRow()

    def setCurrentIndex(self, index: int) -> None:
        self.setCurrentRow(index)

    def itemText(self, index: int) -> str:
        item = self.item(index)
        return "" if item is None else item.text()

    def currentText(self) -> str:
        item = self.currentItem()
        return "" if item is None else item.text()


class SlidingList(ComboList):
    """List with a custom rounded selection pill that slides between rows."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._accent = QColor("#7aa7ff")
        self._pill = QRectF()
        self._flat_text = False
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_frame)
        self.currentRowChanged.connect(self._slide_to_row)

    def set_accent(self, color) -> None:
        self._accent = QColor(color)
        self.viewport().update()

    def set_flat_text(self, enabled: bool) -> None:
        self._flat_text = bool(enabled)
        self._pill = QRectF()
        self.viewport().update()

    def _row_rect(self, row: int) -> QRectF:
        if row < 0 or row >= self.count():
            return QRectF()
        rect = self.visualItemRect(self.item(row))
        if rect.isNull():
            return QRectF()
        return QRectF(rect).adjusted(3, 1, -3, -1)

    def _on_frame(self, value) -> None:
        if isinstance(value, QRectF):
            self._pill = QRectF(value)
            self.viewport().update()

    def _slide_to_row(self, row: int) -> None:
        target = self._row_rect(row)
        if target.isNull():
            self._pill = QRectF()
            self.viewport().update()
            return
        if not _motion_enabled or self._pill.isNull():
            self._pill = target
            self.viewport().update()
            return
        self._anim.stop()
        self._anim.setStartValue(QRectF(self._pill))
        self._anim.setEndValue(target)
        self._anim.start()

    def sync_pill(self) -> None:
        """Snap the pill to the current row after batched population."""
        self._anim.stop()
        self._pill = self._row_rect(self.currentRow())
        self.viewport().update()

    def setCurrentIndex(self, index: int) -> None:
        super().setCurrentIndex(index)
        # Layout/visual rects are only valid after the next event-loop pass.
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self.sync_pill)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sync_pill()

    def paintEvent(self, event):
        if not self._flat_text and not self._pill.isNull():
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            fill = QColor(self._accent)
            fill.setAlpha(34)
            edge = QColor(self._accent)
            edge.setAlpha(96)
            painter.setPen(edge)
            painter.setBrush(fill)
            painter.drawRoundedRect(self._pill, 9, 9)
            painter.end()
        super().paintEvent(event)


class SmoothScrollMixin:
    """Pixel-smooth wheel scrolling with an OutCubic easing animation.

    Consecutive wheel events accumulate into the current target so held or
    rapid scrolling stays smooth instead of restarting from the current frame.
    """

    def __init__(self, *args, scroll_step: int = 104,
                 scroll_duration: int = 190, **kwargs):
        super().__init__(*args, **kwargs)
        self._scroll_step = max(24, int(scroll_step))
        self._scroll_duration = max(60, int(scroll_duration))
        self._scroll_target = None
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self._scroll_animation = QPropertyAnimation(
            self.verticalScrollBar(), b"value", self
        )
        self._scroll_animation.setDuration(self._scroll_duration)
        self._scroll_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._scroll_animation.finished.connect(self._scroll_finished)

    def _scroll_finished(self):
        bar = self.verticalScrollBar()
        if self._scroll_target is not None and bar.value() == self._scroll_target:
            self._scroll_target = None

    def is_scroll_animating(self) -> bool:
        return self._scroll_animation.state() == QAbstractAnimation.State.Running

    def scroll_by_pixels(self, delta: float, *, animate: bool = True) -> bool:
        """Scroll vertically by a pixel delta; returns False when there is no range."""
        bar = self.verticalScrollBar()
        if bar.maximum() <= bar.minimum():
            return False
        running = (
            self._scroll_animation.state() == QAbstractAnimation.State.Running
        )
        base = self._scroll_target if running and self._scroll_target is not None else bar.value()
        target = max(bar.minimum(), min(bar.maximum(), int(round(base + delta))))
        self._scroll_animation.stop()
        if not animate or not _motion_enabled or target == bar.value():
            self._scroll_target = None
            bar.setValue(target)
            return True
        self._scroll_target = target
        self._scroll_animation.setStartValue(bar.value())
        self._scroll_animation.setEndValue(target)
        self._scroll_animation.start()
        return True

    def wheelEvent(self, event):
        bar = self.verticalScrollBar()
        if not _motion_enabled or bar.maximum() <= bar.minimum():
            super().wheelEvent(event)
            return
        pixel_delta = event.pixelDelta().y()
        angle_delta = event.angleDelta().y()
        if pixel_delta:
            delta = -pixel_delta * 1.6
        elif angle_delta:
            delta = -(angle_delta / 120.0) * self._scroll_step
        else:
            super().wheelEvent(event)
            return
        self.scroll_by_pixels(delta)
        event.accept()


class AnimatedList(SmoothScrollMixin, QListWidget):
    """Standard QListWidget with animated pixel scrolling."""


class AnimatedSlidingList(SmoothScrollMixin, SlidingList):
    """Sliding-selection list with animated pixel scrolling."""
