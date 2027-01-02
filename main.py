from __future__ import annotations
import sys, os, math
from collections import Counter
from bisect import bisect_left, bisect_right
from urllib.parse import quote
from pathlib import Path
from preferences import PreviewPreferences
from app_storage import data_root, settings_path, remove_legacy_root_file
import updater
from mark_session import MarkSession, read_card
from archive_core import Catalog, MediaCard, MarkState, decode_image, scan_media, format_bytes, format_timestamp, normalized_path
from face_groups import normalize_person_name, orient_face_box
try:
    from PySide6.QtCore import Qt, QEvent, QThread, Signal, QSize, QTimer, QDateTime, QPropertyAnimation, QEasingCurve, QRect, QRectF, QPoint, QPointF, QUrl
    from PySide6.QtGui import QPixmap, QIcon, QKeySequence, QAction, QShortcut, QColor, QPainter, QLinearGradient, QRadialGradient, QPen, QPainterPath, QBrush, QPalette, QFont, QDesktopServices, QStandardItemModel, QStandardItem, QCursor
    from PySide6.QtWidgets import QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QBoxLayout, QGridLayout, QPushButton, QLabel, QListWidget, QListWidgetItem, QFileDialog, QComboBox, QCompleter, QLineEdit, QCheckBox, QMessageBox, QSplitter, QDialog, QInputDialog, QStackedWidget, QProgressBar, QStatusBar, QFrame, QButtonGroup, QSlider, QFormLayout, QDialogButtonBox, QSizePolicy, QGraphicsOpacityEffect, QGraphicsDropShadowEffect, QScrollArea, QStyle
    from PySide6.QtCore import QSettings
    from line_icons import LineLabel, line_icon
    from film_widgets import FilmCaptionDelegate, FormatButtons, size_filmstrip
    from folder_selector_widgets import FolderTreeSelector
    from folder_organizer import (
    SkippedCard,
    apply_plan as apply_folder_plan,
    available_common_stem,
    build_plan as build_folder_plan,
    retarget_card_move,
    unique_folder_name,
)
    from predictive_menu import PredictiveMenu
    from motion import AnimatedList, AnimatedSlidingList, SlidingNavIndicator, fade_in, set_motion_enabled
except ImportError as exc:
    raise SystemExit('缺少 PySide6。请安装 requirements.txt 后重试。') from exc

UI_TOKENS = {"size_icon": 16, "size_control": 38, "space_1": 4, "space_2": 8, "space_3": 12, "space_4": 14, "space_5": 18, "space_6": 24, "radius_small": 10, "radius_medium": 14, "radius_large": 22, "sidebar_pad": 16, "section_gap": 14}
FILTER_PANEL_WIDTH = 272
FILTER_FLYOUT_WIDTH = 172
FILTER_FLYOUT_GAP = 12
APP_VERSION = "1.0.6"
APP_AUTHOR = "TragicMars"
APP_LICENSE = "GPL-3.0"
APP_REPOSITORY = "https://github.com/TragicMars1027/LocalFrame"

def adjusted_accent_color(base_color, hue_offset, saturation, lightness):
    color = QColor(base_color)
    hue, _, _, _ = color.getHslF()
    if hue < 0:
        hue = 0.60
    return QColor.fromHslF((hue + float(hue_offset) / 360.0) % 1.0,
                           max(0.0, min(1.0, float(saturation) / 100.0)),
                           max(0.0, min(1.0, float(lightness) / 100.0)))

def nested_radius(outer, inset):
    return max(0, outer - inset)

def _luminance(color):
    def linear(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    rgb = QColor(color).getRgbF()
    return sum(w * linear(c) for w, c in zip((0.2126, 0.7152, 0.0722), rgb))


def accent_foreground(color):
    luminance = _luminance(color) + 0.05
    return "#000000" if luminance / 0.05 >= 1.05 / luminance else "#ffffff"


def _accent_ink(color, background):
    """Retain the selected hue while making small marks readable on this surface."""
    source = QColor(color)
    bg = _luminance(background) + 0.05
    endpoint = 255 if accent_foreground(background) == "#ffffff" else 0
    for step in range(101):
        ink = QColor(*(round(c + (endpoint - c) * step / 100) for c in source.getRgb()[:3]))
        lum = _luminance(ink) + 0.05
        if max(lum, bg) / min(lum, bg) >= 4.5:
            return ink.name()
    return accent_foreground(background)


def window_color(dark):
    return "#14171f" if dark else "#eef2f9"


class AmbientRoot(QWidget):
    """Painted color field behind translucent glass panels (dark theme only)."""

    def __init__(self):
        super().__init__()
        self.setObjectName("appRoot")
        self._dark = True
        self._accent = QColor("#586fe8")

    def set_theme(self, dark, accent):
        self._dark = bool(dark)
        self._accent = QColor(accent)
        self.update()

    def _glow(self, painter, cx, cy, radius, color, alpha):
        gradient = QRadialGradient(cx, cy, radius)
        center = QColor(color)
        center.setAlpha(alpha)
        edge = QColor(color)
        edge.setAlpha(0)
        gradient.setColorAt(0.0, center)
        gradient.setColorAt(1.0, edge)
        painter.fillRect(self.rect(), QBrush(gradient))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.rect()
        if not self._dark:
            base = QLinearGradient(0, 0, 0, rect.height())
            base.setColorAt(0.0, QColor("#f8fafd"))
            base.setColorAt(1.0, QColor("#eef2f9"))
            painter.fillRect(rect, QBrush(base))
            span = max(rect.width(), rect.height())
            self._glow(painter, rect.width() * 0.08, rect.height() * 0.04, span * 0.55, self._accent, 26)
            self._glow(painter, rect.width() * 0.94, rect.height() * 0.12, span * 0.50, QColor("#6d9bff"), 22)
            self._glow(painter, rect.width() * 0.76, rect.height() * 1.04, span * 0.54, QColor("#f2a273"), 14)
            painter.end()
            return
        base = QLinearGradient(0, 0, 0, rect.height())
        base.setColorAt(0.0, QColor("#151823"))
        base.setColorAt(1.0, QColor("#0e1017"))
        painter.fillRect(rect, QBrush(base))
        span = max(rect.width(), rect.height())
        self._glow(painter, rect.width() * 0.10, rect.height() * 0.06, span * 0.58, self._accent, 64)
        self._glow(painter, rect.width() * 0.94, rect.height() * 0.16, span * 0.52, QColor("#5b8cff"), 44)
        self._glow(painter, rect.width() * 0.72, rect.height() * 1.04, span * 0.58, QColor("#d98a5f"), 26)
        painter.end()


class GlassFrame(QFrame):
    """Glass panel: QSS supplies fill/radius; this adds a bright top specular edge."""

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, float(UI_TOKENS["radius_large"]), float(UI_TOKENS["radius_large"]))
        edge = QLinearGradient(0, rect.top(), 0, rect.bottom())
        edge.setColorAt(0.0, QColor(255, 255, 255, 64))
        edge.setColorAt(0.16, QColor(255, 255, 255, 14))
        edge.setColorAt(1.0, QColor(255, 255, 255, 6))
        painter.setPen(QPen(edge, 1))
        painter.drawPath(path)
        painter.end()


class ElidedLabel(QLabel):
    """Single-line filename label that ellipsizes instead of wrapping."""

    def __init__(self, text=""):
        super().__init__(text)
        self.setWordWrap(False)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

    def paintEvent(self, event):
        painter = QPainter(self)
        rect = self.contentsRect()
        elided = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, rect.width())
        painter.setFont(self.font())
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        painter.drawText(rect, int(self.alignment()), elided)
        painter.end()


class TimedStatusBar(QStatusBar):
    messageRequested = Signal(str, int)

    def showMessage(self, text, timeout=0):
        super().showMessage(text, timeout)
        if text:
            self.messageRequested.emit(str(text), int(timeout or 0))


class ToastCard(QLabel):
    """Compact notification card; short text is one line, long text uses at most two."""

    MIN_HEIGHT = 40
    MAX_WIDTH = 560
    PADDING_X = 16
    PADDING_Y = 7
    BORDER = 1
    H_INSET = 2 * (PADDING_X + BORDER)
    V_INSET = 2 * (PADDING_Y + BORDER)
    TEXT_SAFETY = 4

    def __init__(self, text, accent, dark, parent=None):
        super().__init__(parent)
        self.full_text = str(text or "").strip()
        self._accent = accent or "#586fe8"
        self._dark = bool(dark)
        self.setObjectName("appToast")
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._apply_style()
        self._resize_to_text()

    def configure_theme(self, accent, dark):
        self._accent = accent or "#586fe8"
        self._dark = bool(dark)
        self._apply_style()
        self._resize_to_text()

    def _apply_style(self):
        accent = QColor(self._accent)
        hue, saturation, _, _ = accent.getHslF()
        if hue < 0:
            hue = 0.60
        background = QColor.fromHslF(
            hue,
            max(0.34, min(0.72, saturation * 0.72)),
            0.82 if self._dark else 0.88,
        )
        border = QColor(accent)
        border.setAlpha(165)
        self.setStyleSheet(
            f"QLabel#appToast {{"
            f"background: {background.name(QColor.NameFormat.HexRgb)};"
            f"color: #172033;"
            f"border: 1px solid {border.name(QColor.NameFormat.HexArgb)};"
            f"border-radius: 12px;"
            f"padding: {self.PADDING_Y}px {self.PADDING_X}px;"
            f"font-size: 13px;"
            f"font-weight: 650;"
            f"}}"
        )

    def _resize_to_text(self):
        self.ensurePolished()
        fm = self.fontMetrics()
        full = self.full_text
        # QLabel reserves stylesheet padding AND border inside its fixed size.
        max_text_width = self.MAX_WIDTH - self.H_INSET - 2
        one_line_width = fm.horizontalAdvance(full)
        truncated = False

        if one_line_width <= max_text_width:
            width = min(
                self.MAX_WIDTH,
                max(220, one_line_width + self.H_INSET + self.TEXT_SAFETY),
            )
            self.setWordWrap(False)
            display_text = full
            self.setText(display_text)
        else:
            width = self.MAX_WIDTH
            self.setWordWrap(True)
            line_limit = max(1, fm.lineSpacing()) * 2 + 1
            lo, hi, best = 1, len(full), 0
            while lo <= hi:
                mid = (lo + hi) // 2
                candidate = full[:mid].rstrip()
                if mid < len(full):
                    candidate += "…"
                rect = fm.boundingRect(
                    0, 0, int(max_text_width), 10000,
                    int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft),
                    candidate,
                )
                if rect.height() <= line_limit:
                    best = mid
                    lo = mid + 1
                else:
                    hi = mid - 1
            best = max(1, best)
            display_text = full[:best].rstrip()
            if best < len(full):
                display_text += "…"
                truncated = True
            self.setText(display_text)

        self.setFixedWidth(width)
        needed = self.heightForWidth(width)
        if not needed or needed <= 0:
            lines = 2 if truncated else 1
            needed = fm.lineSpacing() * lines + 2 * self.PADDING_Y
        self.setFixedHeight(
            max(self.MIN_HEIGHT, int(needed) + 2 * self.BORDER + self.TEXT_SAFETY)
        )
        self.setToolTip(full if truncated or display_text != full else "")


class ToastStack(QWidget):
    """Animated top-centered stack; newest card stays at the lower anchor."""

    GAP = 8
    MAX_VISIBLE = 4
    MOVE_MS = 230
    EXIT_MS = 180

    def __init__(self, parent, anchor_widget=None):
        super().__init__(parent)
        self.setObjectName("toastStack")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setStyleSheet("QWidget#toastStack { background: transparent; }")
        self.anchor_widget = anchor_widget
        self._cards = []
        self._accent = "#586fe8"
        self._dark = False
        self.setGeometry(parent.rect())
        parent.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(self.parentWidget().rect())
            self.relayout(animate=False)
        return False

    def configure_theme(self, accent, dark):
        self._accent = accent or "#586fe8"
        self._dark = bool(dark)
        for card in self._cards:
            card.configure_theme(self._accent, self._dark)

    def cards(self):
        return list(self._cards)

    def show_message(self, text, duration=3200):
        text = str(text or "").strip()
        if not text:
            return None
        for card in self._cards:
            if card.full_text == text and getattr(card, "_toast_closing", False) is False:
                timer = getattr(card, "_hide_timer", None)
                if timer is not None:
                    timer.start(max(1200, min(int(duration), 8000)))
                self._bring_to_anchor(card)
                return card

        while len([c for c in self._cards if not getattr(c, "_toast_closing", False)]) >= self.MAX_VISIBLE:
            oldest = next((c for c in self._cards if not getattr(c, "_toast_closing", False)), None)
            if oldest is None:
                break
            self._dismiss(oldest, animated=True)

        card = ToastCard(text, self._accent, self._dark, self)
        card._toast_closing = False
        effect = QGraphicsOpacityEffect(card)
        effect.setOpacity(0.0)
        card.setGraphicsEffect(effect)
        timer = QTimer(card)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda c=card: self._dismiss(c))
        card._hide_timer = timer
        self._cards.append(card)

        target = self._target_positions()[-1]
        start = target + QPoint(0, 14)
        card.move(start)
        card.show()
        card.raise_()
        timer.start(max(1200, min(int(duration), 8000)))

        self.relayout(animate=True, entering=card)
        fade_in = QPropertyAnimation(effect, b"opacity", card)
        fade_in.setDuration(self.MOVE_MS)
        fade_in.setStartValue(0.0)
        fade_in.setEndValue(1.0)
        fade_in.setEasingCurve(QEasingCurve.Type.OutCubic)
        card._fade_anim = fade_in
        fade_in.start()
        return card

    def _anchor_bottom_y(self):
        parent = self.parentWidget()
        fallback_height = parent.height() if parent is not None else self.height()
        if self.anchor_widget is not None and self.anchor_widget.isVisible():
            try:
                top_left = self.anchor_widget.mapTo(parent, QPoint(0, 0))
                if top_left.y() > 40:
                    return top_left.y() - 10
            except Exception:
                pass
        return max(118, min(int(fallback_height * 0.78), fallback_height - 24))

    def _target_positions(self):
        parent = self.parentWidget()
        width = parent.width() if parent is not None else self.width()
        bottom_y = self._anchor_bottom_y()
        active = [c for c in self._cards if not getattr(c, "_toast_closing", False)]
        positions_by_card = {}
        cursor_y = bottom_y
        for card in reversed(active):
            x = max(12, (width - card.width()) // 2)
            y = cursor_y - card.height()
            positions_by_card[id(card)] = QPoint(x, y)
            cursor_y = y - self.GAP
        return [positions_by_card[id(card)] for card in active]

    def _bring_to_anchor(self, card):
        positions = self._target_positions()
        active = [c for c in self._cards if not getattr(c, "_toast_closing", False)]
        if card in active and positions:
            self._animate_move(card, positions[active.index(card)])

    def relayout(self, animate=True, entering=None):
        positions = self._target_positions()
        active = [c for c in self._cards if not getattr(c, "_toast_closing", False)]
        for card, target in zip(active, positions):
            if card is entering:
                self._animate_move(card, target)
            elif animate and card.isVisible():
                self._animate_move(card, target)
            else:
                card.move(target)

    def _animate_move(self, card, target):
        if card.pos() == target:
            return
        animation = QPropertyAnimation(card, b"pos", self)
        animation.setDuration(self.MOVE_MS)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.setEndValue(target)
        card._move_anim = animation
        animation.start()

    def _dismiss(self, card, animated=True):
        if card not in self._cards or getattr(card, "_toast_closing", False):
            return
        card._toast_closing = True
        timer = getattr(card, "_hide_timer", None)
        if timer is not None:
            timer.stop()

        def remove():
            if card in self._cards:
                self._cards.remove(card)
            card.hide()
            card.deleteLater()
            self.relayout(animate=True)

        if not animated:
            remove()
            return

        effect = card.graphicsEffect()
        fade_out = QPropertyAnimation(effect, b"opacity", card)
        fade_out.setDuration(self.EXIT_MS)
        fade_out.setStartValue(effect.opacity() if effect is not None else 1.0)
        fade_out.setEndValue(0.0)
        fade_out.setEasingCurve(QEasingCurve.Type.InCubic)

        move_out = QPropertyAnimation(card, b"pos", card)
        move_out.setDuration(self.EXIT_MS)
        move_out.setEndValue(card.pos() + QPoint(0, -8))
        move_out.setEasingCurve(QEasingCurve.Type.InCubic)

        fade_out.finished.connect(remove)
        card._exit_anims = [fade_out, move_out]
        fade_out.start()
        move_out.start()


def build_style(dark=False, accent="#586fe8", glass=55):
    base = window_color(dark)
    if dark:
        surface = "#1e2230"
        field = "rgba(255,255,255,15)"
        text, muted = ("#eef1f8", "#a8b0c4")
        border = "rgba(255,255,255,26)"
        hover = "rgba(255,255,255,24)"
        selected = "#2c3550"
        panel_rgb = "27,31,44"
    else:
        surface, field = ("#ffffff", "#f7f9fd")
        text, muted = ("#1f2637", "#5d667a")
        border, hover, selected = ("#dbe2ee", "#edf1f8", "#e3e9fb")
        panel_rgb = "255,255,255"
    alpha = 222 - round(max(0, min(100, glass)) * 1.15)
    panel = f"rgba({panel_rgb}, {alpha})"
    fill = QColor(accent).name()
    fill_hover = QColor(fill).lighter(112).name()
    a = _accent_ink(fill, selected)
    on_fill = accent_foreground(fill)
    r8, r10, r12, r16 = UI_TOKENS["radius_small"], 10, UI_TOKENS["radius_medium"], UI_TOKENS["radius_large"]
    preview_r = nested_radius(r16, UI_TOKENS["space_1"])
    return f"""
    QWidget {{ font-family: 'Microsoft YaHei UI', 'Segoe UI', 'Noto Sans CJK SC'; font-size: 13px; color: {text}; background: transparent; selection-background-color: {selected}; selection-color: {text}; }}
    QMainWindow, QDialog {{ background: {base}; }}
    QWidget#appRoot {{ background: transparent; }}
    QMenuBar {{ background: transparent; color: {muted}; padding: 4px 16px; border: none; }}
    QMenuBar::item {{ padding: 8px 8px; border-radius: {r8}px; }} QMenuBar::item:selected {{ background: {hover}; color: {a}; }}
    QMenu {{ background: {surface}; border: 1px solid {border}; border-radius: {r12}px; padding: 4px; }} QMenu::item {{ padding: 8px 24px; border-radius: {r8}px; }} QMenu::item:selected {{ background: {selected}; color: {a}; }}
    QFrame#panel {{ background: {panel}; border: 1px solid {border}; border-radius: {r16}px; }}
    QFrame#subpanel {{ background: {field}; border: 1px solid {border}; border-radius: {r12}px; }}
    QFrame#settingsNav {{ background: {field}; border: 1px solid {border}; border-radius: {r12}px; }}
    QFrame#settingsRow {{ background: {field}; border: 1px solid {border}; border-radius: {r12}px; }}
    QLabel#settingsRowTitle {{ color: {text}; font-size: 14px; font-weight: 600; }}
    QLabel#settingsRowHint {{ color: {muted}; font-size: 12px; }}
    QLabel#settingsPageTitle {{ color: {text}; font-size: 17px; font-weight: 700; }}
    QLabel#settingsPageHint {{ color: {muted}; font-size: 12px; }}
    QPushButton#settingsCategory {{ color: {muted}; background: transparent; border: 1px solid transparent; border-radius: {r10}px; text-align: left; padding: 10px 12px; min-height: 18px; font-size: 13px; font-weight: 500; }}
    QPushButton#settingsCategory:hover {{ color: {text}; background: {hover}; border-color: transparent; }}
    QPushButton#settingsCategory:checked {{ color: {a}; background: {selected}; border: 1px solid {a}; font-weight: 700; }}
    QStackedWidget#settingsStack {{ background: transparent; border: 0; }}
    QFrame#peoplePreviewOverlay {{ background: rgba(18,22,31,242); border: 1px solid {border}; border-radius: {r12}px; }}
    QLabel#title {{ color: {text}; font-size: 22px; font-weight: 700; }}
    QLabel#brandLogo {{ background: transparent; border: 0; }}
    QLabel#muted {{ color: {muted}; }} QLabel#section {{ color: {muted}; font-size: 12px; font-weight: 600; letter-spacing: 1px; }}
    QPushButton#navButton {{ color: {muted}; background: transparent; border: 0; border-radius: {r10}px; padding: 9px 12px; text-align: left; font-size: 14px; font-weight: 500; }}
    QPushButton#navButton:hover {{ color: {text}; background: {hover}; border: 0; }}
    QPushButton#navButton:checked {{ color: {text}; background: transparent; border: 0; font-weight: 700; }}
    QFrame#sidebar QPushButton {{ color: {muted}; background: transparent; border: 0; border-radius: {r10}px; text-align: left; padding: 8px 12px; }}
    QFrame#sidebar QPushButton:hover {{ color: {text}; background: {hover}; border: 0; }}
    QFrame#sidebar QPushButton:checked {{ border: 0; background: transparent; }}
    QFrame#sidebar QPushButton#primary {{ color: {on_fill}; background: {fill}; border: 1px solid {fill}; font-weight: 700; }}
    QFrame#sidebar QPushButton#primary:hover, QFrame#sidebar QPushButton#primary:focus {{ color: {on_fill}; background: {fill_hover}; border: 1px solid {fill_hover}; }}
    QFrame#sidebar QPushButton#primary:disabled {{ color: {muted}; background: {hover}; border-color: {border}; }}
    QFrame#sidebar QPushButton:focus, QFrame#sidebar QComboBox:focus, QFrame#sidebar QLineEdit:focus {{ border: 0; }}
    QFrame#sidebar QPushButton#navButton:checked {{ border: 0; color: {a}; font-weight: 700; }}
    QFrame#sidebar QComboBox, QFrame#sidebar QLineEdit {{ background: transparent; border: 0; border-radius: {r10}px; padding: 6px 10px; min-height: 20px; }}
    QFrame#sidebar QComboBox:hover, QFrame#sidebar QLineEdit:hover {{ background: {hover}; border: 0; }}
    QFrame#sidebar QComboBox:focus, QFrame#sidebar QLineEdit:focus {{ background: {hover}; border: 0; }}
    QFrame#sidebar QComboBox::drop-down {{ border: 0; width: 20px; }}
    QFrame#textSettingRow {{ background: transparent; border: 0; min-height: 32px; }}
    QFrame#textSettingRow:hover {{ background: {hover}; border-radius: {r10}px; }}
    QLabel#textSettingLabel {{ color: {muted}; background: transparent; }}
    QFrame#filterPopover {{ background: rgba(28,32,44,248); border: 1px solid {border}; border-radius: {r12}px; }}
    QFrame#filterPopover QLabel#section {{ color: {muted}; }}
    QFrame#filterPopover QLabel#filterFlyoutHint {{ color: {muted}; font-size: 11px; }}
    QFrame#filterPopover QLineEdit {{ background: rgba(255,255,255,9); border: 1px solid {border}; border-radius: {r8}px; padding: 7px 10px; }}
    QFrame#filterPopover QPushButton#filterStar {{ background: transparent; border: 0; border-radius: 8px; padding: 0; min-width: 30px; max-width: 30px; min-height: 30px; max-height: 30px; font-size: 18px; color: {muted}; }}
    QFrame#filterPopover QPushButton#filterStar:hover {{ background: {hover}; color: #f4c453; }}
    QFrame#filterPopover QPushButton#filterStar[active="true"] {{ color: #f4c453; background: rgba(244,196,83,22); }}
    QFrame#filterPopover QPushButton#filterStar[active="exclude"] {{ color: #ff9388; background: rgba(255,107,107,24); }}
    QFrame#filterPopover QPushButton#filterOptionButton {{ background: rgba(255,255,255,8); border: 1px solid {border}; border-radius: 8px; padding: 4px 10px; min-height: 18px; font-size: 12px; }}
    QFrame#filterPopover QPushButton#filterOptionButton:hover {{ background: {hover}; }}
    QFrame#filterPopover QPushButton#filterOptionButton[mode="include"]:checked {{ color: {a}; background: {selected}; border-color: {a}; font-weight: 600; }}
    QFrame#filterPopover QPushButton#filterOptionButton[mode="exclude"]:checked {{ color: #ffb1a6; background: rgba(255,107,107,34); border-color: rgba(255,127,116,160); font-weight: 600; }}
    QFrame#filterPopover QPushButton#filterFlyoutAction {{ background: rgba(255,255,255,8); border: 1px solid {border}; border-radius: 8px; padding: 7px 10px; min-height: 18px; }}
    QFrame#filterPopover QPushButton#filterFlyoutAction:hover {{ background: {hover}; }}
    QFrame#filterPopover QPushButton#filterFlyoutAction[action="include"]:checked {{ color: {a}; background: {selected}; border-color: {a}; font-weight: 600; }}
    QFrame#filterPopover QPushButton#filterFlyoutAction[action="exclude"]:checked {{ color: #ffb1a6; background: rgba(255,107,107,34); border-color: rgba(255,127,116,160); font-weight: 600; }}
    QFrame#filterPopover QPushButton#filterResetButton {{ background: transparent; border: 1px solid {border}; border-radius: 8px; padding: 5px 10px; min-height: 18px; color: {muted}; }}
    QFrame#filterPopover QPushButton#filterResetButton:hover {{ color: {text}; background: {hover}; }}
    QFrame#filterPopover QPushButton#filterResetButton:disabled {{ color: {muted}; background: transparent; border-color: {border}; }}
    QFrame#filterDivider {{ background: {border}; border: 0; }}
    QListWidget#personMenuList {{ background: transparent; border: 0; outline: 0; padding: 0; }}
    QListWidget#personMenuList::item {{ color: {text}; background: transparent; border: 0; border-radius: {r8}px; padding: 8px 9px; margin: 1px 0; }}
    QListWidget#personMenuList::item:hover {{ background: {hover}; color: {a}; }}
    QListWidget#personMenuList::item:selected {{ background: transparent; color: {a}; }}
    QPushButton#overlayIconButton {{ min-width: 34px; max-width: 34px; width: 34px; height: 34px; border-radius: 17px; padding: 0; background: transparent; border: 0; }}
    QPushButton#overlayIconButton:hover {{ background: rgba(255,255,255,16); border: 0; }}
    QPushButton#overlayIconButton[active="true"] {{ background: {selected}; border: 1px solid {a}; }}
    QPushButton#helpDot {{ min-width: 22px; max-width: 22px; width: 22px; min-height: 22px; max-height: 22px; height: 22px; padding: 0; border-radius: 11px; font-weight: 700; font-size: 12px; color: {muted}; background: {field}; border: 1px solid {border}; }}
    QPushButton#helpDot:hover, QPushButton#helpDot:focus {{ color: {a}; border-color: {a}; background: {hover}; }}
    QFrame#sidebar QPushButton#helpDot {{ min-width: 22px; max-width: 22px; width: 22px; min-height: 22px; max-height: 22px; height: 22px; padding: 0; text-align: center; border-radius: 11px; color: {muted}; background: transparent; border: 1px solid {border}; }}
    QFrame#sidebar QPushButton#helpDot:hover {{ color: {a}; background: {hover}; border-color: {a}; }}
    QFrame#previewOverlay QPushButton#helpDot {{ min-width: 24px; max-width: 24px; width: 24px; min-height: 24px; max-height: 24px; height: 24px; padding: 0; border-radius: 12px; color: rgba(255,255,255,220); background: rgba(255,255,255,14); border: 1px solid rgba(255,255,255,64); }}
    QFrame#previewOverlay QPushButton#helpDot:hover {{ background: rgba(255,255,255,34); border-color: rgba(255,255,255,140); }}
    QFrame#sidebarRow {{ background: transparent; border: 0; border-radius: {r10}px; min-height: {UI_TOKENS['size_control']}px; }}
    QFrame#sidebarRow:hover {{ background: {hover}; }}
    QFrame#previewOverlay {{ background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 rgba(10,12,18,0), stop:0.38 rgba(10,12,18,118), stop:1 rgba(10,12,18,190)); border: 0; border-bottom-left-radius: {preview_r}px; border-bottom-right-radius: {preview_r}px; }}
    QFrame#previewTopBar {{ background: transparent; border: 0; }}
    QFrame#previewOverlay QPushButton {{ background: rgba(255,255,255,10); border: 1px solid rgba(255,255,255,28); border-radius: {r10}px; }}
    QFrame#previewOverlay QPushButton:hover {{ background: rgba(255,255,255,24); }}
    QFrame#previewOverlay QPushButton:checked {{ background: {selected}; border-color: {a}; }}
    QFrame#previewOverlay QPushButton#star, QFrame#previewOverlay QPushButton#keepFlag, QFrame#previewOverlay QPushButton#rejectFlag {{ background: transparent; border: 0; }}
    QFrame#previewOverlay QPushButton#star:hover, QFrame#previewOverlay QPushButton#keepFlag:hover, QFrame#previewOverlay QPushButton#rejectFlag:hover {{ background: rgba(255,255,255,16); }}
    QFrame#previewOverlay QPushButton#formatButton {{ padding: 6px 13px; font-size: 12px; }}
    QLabel#overlayFileName {{ color: rgba(255,255,255,232); font-family: Consolas, "Microsoft YaHei UI"; font-size: 13px; }}
    QLabel#pill {{ color: {muted}; font-size: 13px; font-family: Consolas, "Microsoft YaHei UI"; }}
    QLabel#preview {{ background: rgba(0,0,0,0); border: 1px solid {border}; border-radius: {preview_r}px; color: {muted}; }}
    QPushButton, QToolButton {{ color: {text}; background: {field}; border: 1px solid {border}; border-radius: {r8}px; padding: 7px 12px; min-height: {UI_TOKENS['size_control']-16}px; font-weight: 500; }}
    QPushButton:hover, QPushButton#quiet:hover, QToolButton:hover {{ background: {hover}; }}
    QPushButton:focus, QPushButton#quiet:focus, QToolButton:focus, QListWidget:focus {{ border: 1px solid {a}; }}
    QPushButton:pressed, QToolButton:pressed {{ background: {selected}; border-color: {a}; }}
    QPushButton:disabled {{ color: {muted}; background: {hover}; border-color: {border}; }}
    QPushButton#primary {{ color: {on_fill}; background: {fill}; border: 1px solid {a}; font-weight: 600; }} QPushButton#primary:hover, QPushButton#primary:focus {{ border: 2px solid {on_fill}; padding: 7px 11px; }}
    QPushButton#primary:disabled {{ color: {muted}; background: {hover}; border: 1px solid {border}; }}
    QPushButton#primaryCompact {{ color: {on_fill}; background: {fill}; border: 1px solid {fill}; font-weight: 600; }}
    QPushButton#primaryCompact:hover, QPushButton#primaryCompact:focus {{ color: {on_fill}; background: {fill_hover}; border-color: {fill_hover}; }}
    QPushButton#primaryCompact:disabled {{ color: {muted}; background: {hover}; border: 1px solid {border}; }}
    QPushButton#quiet {{ background: {field}; }} QPushButton#star {{ min-width: 32px; max-width: 40px; min-height: {UI_TOKENS['size_icon']}; padding: 4px 4px; font-size: 18px; }}
    QFrame#sidebarRow {{ background: transparent; border: 0; border-radius: {r8}px; min-height: {UI_TOKENS['size_control']}px; }}
    QLabel#sidebarIcon {{ color: {muted}; font-size: 12px; font-weight: 600; qproperty-alignment: AlignCenter; }}
    QFrame#sidebarRow:hover {{ background: {hover}; }}
    QPushButton:checked, QPushButton#quiet:checked, QPushButton#star:checked, QPushButton#formatButton:checked {{ color: {a}; background: {selected}; border-color: {a}; }}
    QListWidget {{ color: {text}; background: {field}; border: 1px solid {border}; border-radius: {r12}px; padding: 4px; outline: none; }}
    QListWidget::item {{ padding: 8px 8px; margin: 4px; border: 1px solid transparent; border-radius: {r8}px; }}
    QListWidget::item:hover {{ background: {hover}; border-color: {border}; }} QListWidget::item:selected {{ color: {a}; background: {selected}; border: 1px solid {border}; }}
    QLineEdit, QComboBox {{ color: {text}; background: {field}; border: 1px solid {border}; border-radius: {r8}px; padding: 6px 10px; min-height: 20px; selection-background-color: {selected}; selection-color: {text}; }}
    QLineEdit:hover, QComboBox:hover {{ border-color: {muted}; }} QLineEdit:focus, QComboBox:focus {{ border: 1px solid {a}; }}
    QComboBox::drop-down {{ border: none; width: 24px; }} QComboBox QAbstractItemView {{ background: {surface}; border: 1px solid {border}; border-radius: {r8}px; selection-background-color: {selected}; selection-color: {text}; }}
    QListView#predictivePopup {{ color: {text}; background: {surface}; border: 1px solid {border}; border-radius: {r8}px; padding: 4px; outline: none; }}
    QListView#predictivePopup::item {{ padding: 7px 10px; border-radius: 6px; }}
    QListView#predictivePopup::item:hover {{ background: {hover}; }}
    QListView#predictivePopup::item:selected {{ color: {a}; background: {selected}; }}
    QCheckBox {{ color: {text}; spacing: 8px; background: transparent; border: 0; }} QCheckBox::indicator {{ width: {UI_TOKENS['size_icon']}px; height: {UI_TOKENS['size_icon']}px; border: 1px solid {border}; border-radius: 4px; background: {field}; }} QCheckBox::indicator:checked {{ background: {a}; border-color: {a}; }}
    QFrame#sidebar QCheckBox {{ color: {muted}; spacing: 0; padding: 8px 12px; }} QFrame#sidebar QCheckBox:hover {{ color: {text}; background: {hover}; border-radius: {r10}px; }} QFrame#sidebar QCheckBox:checked {{ color: {a}; font-weight: 700; }} QFrame#sidebar QCheckBox::indicator {{ width: 0; height: 0; border: 0; }}
    QSlider::groove:horizontal {{ height: 4px; border-radius: 2px; background: {border}; }} QSlider::handle:horizontal {{ width: 18px; height: 18px; margin: -8px 0; border: 1px solid {border}; border-radius: 9px; background: #ffffff; }} QSlider::handle:horizontal:hover {{ border: 2px solid {a}; }} QSlider::handle:horizontal:focus {{ border: 2px solid {a}; }} QSlider::sub-page:horizontal {{ background: {a}; border-radius: 2px; }}
    QProgressBar {{ border: 0; border-radius: 5px; background: {border}; height: 8px; text-align: center; }} QProgressBar::chunk {{ border-radius: 5px; background: {a}; }}
    QSplitter::handle {{ background: transparent; width: 8px; }}
    QSplitter#mainSplitter::handle:horizontal {{ width: 10px; margin: 18px 4px; border-radius: 4px; }}
    QSplitter#mainSplitter::handle:horizontal:hover {{ background: {hover}; }}
    QScrollBar:vertical, QScrollBar:horizontal {{ background: transparent; margin: 2px; }} QScrollBar:vertical {{ width: 9px; }} QScrollBar:horizontal {{ height: 9px; }} QScrollBar::handle {{ background: rgba(128,128,128,120); min-width: 26px; min-height: 26px; border-radius: 4px; }} QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QToolTip {{ color: {surface}; background: {text}; border: 1px solid {border}; border-radius: 7px; padding: 5px 8px; }}
    QStatusBar {{ color: {muted}; background: transparent; border: none; }}
    QFrame#vsep {{ background: {border}; max-width: 1px; min-width: 1px; margin: 2px 8px; }}
    QLabel#fileName {{ color: {muted}; font-family: Consolas, "Microsoft YaHei UI"; font-size: 13px; }}
    QPushButton#star {{ background: transparent; border: 1px solid transparent; border-radius: {r8}px; }}
    QPushButton#star:hover {{ background: {hover}; border-color: {border}; }}
    QPushButton#star:checked {{ background: rgba(244,196,83,32); border: 1px solid rgba(244,196,83,96); }}
    QPushButton#keepFlag:checked {{ color: #6fe3a5; background: rgba(82,210,140,40); border: 1px solid rgba(111,227,165,120); }}
    QPushButton#rejectFlag:checked {{ color: #ff8a8a; background: rgba(255,110,110,38); border: 1px solid rgba(255,138,138,120); }}
    QPushButton#formatButton {{ border-radius: 9px; padding: 6px 14px; font-weight: 600; }}
    QPushButton#filmArrow {{ width: 34px; min-width: 34px; max-width: 34px; height: 34px; min-height: 34px; max-height: 34px; border-radius: 17px; padding: 0; font-size: 20px; background: rgba(255,255,255,14); border: 1px solid {border}; color: {text}; }}
    QPushButton#filmArrow:hover {{ background: {hover}; }}
    QListWidget#filmView {{ background: transparent; border: 0; padding: 2px; }}
    QListWidget#filmView::item {{ margin: 2px; }}
    QListWidget#scopeList, QListWidget#groupList, QTreeWidget#scopeTree {{ background: transparent; border: 0; padding: 0; outline: none; }}
    QListWidget#scopeList::item, QListWidget#groupList::item {{ color: {muted}; padding: 8px 10px; margin: 1px 2px; border: 0; border-radius: 9px; }}
    QListWidget#scopeList::item:hover, QListWidget#groupList::item:hover {{ background: {hover}; border: 0; }}
    QListWidget#scopeList::item:selected {{ color: {a}; background: transparent; border: 0; font-weight: 700; }}
    QListWidget#groupList {{ background: transparent; border: 0; outline: none; padding: 2px 0; }}
    QListWidget#groupList::item {{ padding: 0; margin: 0; border: 0; background: transparent; }}
    QListWidget#groupList::item:hover, QListWidget#groupList::item:selected {{ background: transparent; border: 0; }}
    QWidget#personGroupCard {{ background: transparent; border: 1px solid transparent; border-radius: 12px; }}
    QWidget#personGroupCard:hover {{ background: {hover}; border-color: {border}; }}
    QLabel#groupCardName {{ color: {text}; font-size: 12px; font-weight: 600; background: transparent; }}
    QLabel#groupCardThumb {{ background: transparent; border-radius: 14px; }}
    QTreeWidget#scopeTree {{ color: {muted}; }}
    QTreeWidget#scopeTree::item {{ padding: 6px 4px; margin: 1px 2px; border: 0; border-radius: 8px; }}
    QTreeWidget#scopeTree::item:hover {{ background: {hover}; border: 0; }}
    QTreeWidget#scopeTree::item:selected {{ color: {a}; background: transparent; border: 0; font-weight: 700; }}
    QTreeWidget#scopeTree::branch {{ background: transparent; }}
    QMenu#folderRowMenu {{ background: {surface}; border: 1px solid {border}; border-radius: {r12}px; padding: 4px; }}
    QMenu#folderRowMenu::item {{ padding: 8px 18px; border-radius: {r8}px; }}
    QMenu#folderRowMenu::item:selected {{ background: {hover}; color: {text}; }}
    QLabel#formError {{ color: #ff8a8a; font-size: 12px; }}
    QLabel#footerTextAction {{ color: {muted}; padding: 8px 10px; }}
    QLabel#footerTextAction:hover {{ color: {text}; background: {hover}; border-radius: {r8}px; }}

    /* Theme-safe overlays: the filter/person popovers and the preview action
       bar always use a dark translucent surface, so their children must use
       explicit light ink instead of inheriting light-theme text colors. */
    QFrame#filterPopover {{ background: rgba(28,32,44,248); border: 1px solid rgba(255,255,255,34); border-radius: {r12}px; }}
    QFrame#filterPopover QLabel {{ color: #eef1f8; background: transparent; }}
    QFrame#filterPopover QLabel#muted, QFrame#filterPopover QLabel#section,
    QFrame#filterPopover QLabel#filterFlyoutHint {{ color: #aeb8cf; }}
    QFrame#filterPopover QLineEdit {{ color: #f3f6ff; background: rgba(255,255,255,14); border: 1px solid rgba(255,255,255,34); selection-background-color: #4a5aa8; selection-color: #ffffff; }}
    QFrame#filterPopover QLineEdit:focus {{ border: 1px solid #8ea2ff; background: rgba(255,255,255,20); }}
    QFrame#filterPopover QListWidget#personMenuList {{ background: transparent; border: 0; }}
    QFrame#filterPopover QListWidget#personMenuList::item {{ color: #e9edf6; background: transparent; border: 0; }}
    QFrame#filterPopover QListWidget#personMenuList::item:hover {{ background: rgba(255,255,255,22); color: #ffffff; }}
    QFrame#filterPopover QListWidget#personMenuList::item:selected {{ background: rgba(124,146,255,60); color: #ffffff; }}
    QFrame#filterPopover QPushButton#filterStar {{ color: #aeb8cf; }}
    QFrame#filterPopover QPushButton#filterStar:hover {{ background: rgba(255,255,255,22); color: #f4c453; }}
    QFrame#filterPopover QPushButton#filterStar[active="true"] {{ color: #f4c453; background: rgba(244,196,83,28); }}
    QFrame#filterPopover QPushButton#filterStar[active="exclude"] {{ color: #ff9388; background: rgba(255,107,107,30); }}
    QFrame#filterPopover QPushButton#filterOptionButton {{ color: #e9edf6; background: rgba(255,255,255,10); border: 1px solid rgba(255,255,255,36); }}
    QFrame#filterPopover QPushButton#filterOptionButton:hover {{ color: #ffffff; background: rgba(255,255,255,30); }}
    QFrame#filterPopover QPushButton#filterOptionButton[mode="include"]:checked {{ color: #c9d4ff; background: rgba(110,132,255,68); border-color: #8ea2ff; }}
    QFrame#filterPopover QPushButton#filterOptionButton[mode="exclude"]:checked {{ color: #ffc2b8; background: rgba(255,107,107,46); border-color: rgba(255,127,116,180); }}
    QFrame#filterPopover QPushButton#filterFlyoutAction {{ color: #e9edf6; background: rgba(255,255,255,10); border: 1px solid rgba(255,255,255,36); }}
    QFrame#filterPopover QPushButton#filterFlyoutAction:hover {{ color: #ffffff; background: rgba(255,255,255,30); }}
    QFrame#filterPopover QPushButton#filterFlyoutAction[action="include"]:checked {{ color: #c9d4ff; background: rgba(110,132,255,68); border-color: #8ea2ff; }}
    QFrame#filterPopover QPushButton#filterFlyoutAction[action="exclude"]:checked {{ color: #ffc2b8; background: rgba(255,107,107,46); border-color: rgba(255,127,116,180); }}
    QFrame#filterPopover QPushButton#filterResetButton {{ color: #c2cadb; background: transparent; border: 1px solid rgba(255,255,255,36); }}
    QFrame#filterPopover QPushButton#filterResetButton:hover {{ color: #ffffff; background: rgba(255,255,255,24); }}
    QFrame#filterPopover QPushButton#filterResetButton:disabled {{ color: #7e879c; background: transparent; border-color: rgba(255,255,255,22); }}
    QFrame#filterPopover QPushButton#primary {{ color: {on_fill}; background: {fill}; border: 1px solid {a}; }}
    QFrame#filterPopover QPushButton#primary:hover {{ color: {on_fill}; background: {fill_hover}; border-color: {on_fill}; }}
    QFrame#filterPopover QFrame#filterDivider {{ background: rgba(255,255,255,30); border: 0; }}

    QFrame#previewOverlay QPushButton {{ color: #f5f7ff; background: rgba(255,255,255,14); border: 1px solid rgba(255,255,255,44); }}
    QFrame#previewOverlay QPushButton:hover {{ color: #ffffff; background: rgba(255,255,255,30); }}
    QFrame#previewOverlay QPushButton:checked {{ color: #ffffff; background: rgba(255,255,255,38); border-color: rgba(255,255,255,150); }}
    QFrame#previewOverlay QPushButton#overlayIconButton {{ color: #f5f7ff; background: transparent; border: 0; }}
    QFrame#previewOverlay QPushButton#overlayIconButton:hover {{ background: rgba(255,255,255,26); border: 1px solid rgba(255,255,255,64); }}
    QFrame#previewOverlay QPushButton#overlayIconButton[active="true"] {{ background: rgba(124,146,255,86); border: 1px solid rgba(173,190,255,235); }}
    QFrame#previewOverlay QPushButton#star, QFrame#previewOverlay QPushButton#keepFlag, QFrame#previewOverlay QPushButton#rejectFlag {{ background: transparent; border: 0; }}
    QFrame#previewOverlay QPushButton#star:hover, QFrame#previewOverlay QPushButton#keepFlag:hover, QFrame#previewOverlay QPushButton#rejectFlag:hover {{ background: rgba(255,255,255,22); }}
    QFrame#previewOverlay QPushButton#star:checked {{ background: rgba(244,196,83,38); border: 1px solid rgba(244,196,83,120); }}
    QFrame#previewOverlay QPushButton#keepFlag:checked {{ background: rgba(82,210,140,48); border: 1px solid rgba(111,227,165,140); }}
    QFrame#previewOverlay QPushButton#rejectFlag:checked {{ background: rgba(255,110,110,46); border: 1px solid rgba(255,138,138,140); }}
    QFrame#previewOverlay QPushButton#formatButton {{ color: #f0f3ff; background: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,46); }}
    QFrame#previewOverlay QPushButton#formatButton:checked {{ color: #ffffff; background: rgba(124,146,255,82); border-color: rgba(173,190,255,230); }}
    QFrame#previewOverlay QPushButton#helpDot {{ color: #ffffff; background: rgba(255,255,255,20); border: 1px solid rgba(255,255,255,70); }}
    QFrame#previewOverlay QLabel {{ color: #f4f7ff; }}
    QFrame#previewOverlay QLabel#pill {{ color: rgba(255,255,255,214); }}
    QFrame#previewOverlay QFrame#vsep {{ background: rgba(255,255,255,48); border: 0; }}

    QListWidget#filmView {{ background: transparent; border: 0; padding: 0; outline: none; }}
    """

# Native Qt states handle feedback without event-driven widget repolishing.
GlowButton = QPushButton

class AboutDialog(QDialog):
    """Application, license, model and privacy information."""

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        en = host.language == "en"
        self.setWindowTitle("About LocalFrame" if en else "关于 LocalFrame")
        self.setMinimumWidth(540)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 16)
        layout.setSpacing(14)
        title = QLabel(f"LocalFrame v{APP_VERSION}")
        title.setObjectName("title")
        layout.addWidget(title)
        about_body = QLabel(self._body(en))
        about_body.setObjectName("muted")
        about_body.setWordWrap(True)
        about_body.setTextFormat(Qt.TextFormat.RichText)
        about_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        about_body.setOpenExternalLinks(True)
        layout.addWidget(about_body)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        close_button = buttons.button(QDialogButtonBox.StandardButton.Close)
        close_button.setText("Close" if en else "关闭")
        layout.addWidget(buttons)

    @staticmethod
    def _body(en):
        if en:
            return (
                f"<p><b>Author:</b> {APP_AUTHOR}</p>"
                f"<p><b>Code license:</b> GNU General Public License v3.0 ({APP_LICENSE}). "
                f"See the <code>LICENSE</code> file in the application folder for the full terms. "
                f"Source code: <a href='{APP_REPOSITORY}'>{APP_REPOSITORY}</a></p>"
                "<p><b>Face models:</b> InsightFace <code>buffalo_l</code>, provided for non-commercial research use only "
                "(see <code>models/licenses/</code>):<br>"
                "• <code>det_10g.onnx</code> — SCRFD-10G face detection<br>"
                "• <code>w600k_r50.onnx</code> — ArcFace ResNet50 face embedding</p>"
                "<p><b>Privacy:</b> LocalFrame runs offline and never uploads photos or face data. "
                "Face embeddings and indexes are stored only in the local <code>LocalFrameData</code> folder.</p>"
                "<p><b>Third-party components:</b> PySide6, Pillow, NumPy, OpenCV and ONNX Runtime. "
                "Their notices are included under <code>models/licenses/</code>.</p>"
            )
        return (
            f"<p><b>作者：</b>{APP_AUTHOR}</p>"
            f"<p><b>代码许可证：</b>GNU General Public License v3.0（{APP_LICENSE}）。"
            f"完整条款见软件根目录的 <code>LICENSE</code> 文件。"
            f"源码仓库：<a href='{APP_REPOSITORY}'>{APP_REPOSITORY}</a></p>"
            "<p><b>人脸模型：</b>来自 InsightFace <code>buffalo_l</code>，仅供非商业研究用途"
            "（详见 <code>models/licenses/</code>）：<br>"
            "• <code>det_10g.onnx</code> — SCRFD-10G 人脸检测<br>"
            "• <code>w600k_r50.onnx</code> — ArcFace ResNet50 人脸特征提取</p>"
            "<p><b>隐私说明：</b>LocalFrame 离线运行，不上传照片或人脸数据；"
            "人脸特征和索引只保存在本机 <code>LocalFrameData</code> 文件夹中。</p>"
            "<p><b>第三方组件：</b>PySide6、Pillow、NumPy、OpenCV、ONNX Runtime，"
            "许可说明见 <code>models/licenses/</code>。</p>"
        )


TUTORIALS = {
    "navigation": {
        "zh": (
            "文件夹与浏览",
            "<p>从这里选择素材根目录。LocalFrame 只读取原文件，不会移动或修改原图。</p>"
            "<p><b>文件夹范围</b></p>"
            "<ul>"
            "<li>树中只显示当前根目录下的文件夹；单击文件夹即只看该文件夹及其子文件夹。</li>"
            "<li>右键可固定常用根目录、复制路径、新建子文件夹或移除记录；“移除记录”不会删除磁盘文件。</li>"
            "<li>树区域固定显示约 5 行，可内部滚动，不会把下方控件挤走。</li>"
            "</ul>"
            "<p><b>浏览布局</b></p>"
            "<ul>"
            "<li>左侧“图库 / 卡片网格 / 人物”切换视图。大图工作台适合逐张选片，卡片网格适合快速总览。</li>"
            "<li>“整组打标”开启时，同名的 RAW / JPG / PSD 等格式会一起修改评分或旗标；关闭后只改当前格式文件。</li>"
            "<li>缩略图尺寸只改变胶片栏显示大小，不会缩放或改写原图。</li>"
            "</ul>",
        ),
        "en": (
            "Folders and browsing",
            "<p>Choose a source root here. LocalFrame only reads your files and never moves or edits originals.</p>"
            "<p><b>Folder scope</b></p>"
            "<ul>"
            "<li>The tree lists folders under the current root. Click a folder to show that folder and its subfolders.</li>"
            "<li>Right-click to pin a root, copy its path, create a subfolder, or remove it from the list; removing a record does not delete files.</li>"
            "<li>The tree keeps about five rows visible and scrolls internally so controls below stay in place.</li>"
            "</ul>"
            "<p><b>Views and group marks</b></p>"
            "<ul>"
            "<li>Use Library / Grid / People in the sidebar. The workbench is best for culling one by one; grid is for overview.</li>"
            "<li>With “Apply marks to whole group” enabled, matching RAW/JPG/PSD files change rating or flag together; turn it off to change only the current format.</li>"
            "</ul>",
        ),
    },
    "workbench": {
        "zh": (
            "大图工作台教程",
            "<p><b>键盘快捷键</b></p>"
            "<ul>"
            "<li><b>1–5</b>：给当前照片评 1–5 星；<b>0</b>：清除星级。也可以点击底部星标。JPG/TIFF 的星级会写入 Windows“分级”属性，可在资源管理器按星级排序和分组。</li>"
            "<li><b>X</b>：在保留 / 废弃 / 清除旗标之间切换。</li>"
            "<li><b>← / →</b>：上一张 / 下一张；<b>Alt + ← / →</b>：切换同一组照片的 RAW / JPG / PSD 等格式。</li>"
            "<li><b>F</b>：进入或退出全屏预览。</li>"
            "</ul>"
            "<p><b>底部工具条</b></p>"
            "<ul>"
            "<li>星标右侧是“保留 / 废弃”旗标；筛选按钮已移到旗标旁边，点开可按文字或标记筛选素材。</li>"
            "<li>文件名后的格式按钮：单击切换格式，双击用系统关联程序打开当前格式文件。</li>"
            "<li>右上角“人脸”只检测当前大图：点击人脸框可命名归组，也可直接在照片上拖拽框选并命名。</li>"
            "</ul>"
            "<p><b>拖拽更新</b></p>"
            "<ul>"
            "<li>便携版可直接把新版压缩包拖入窗口，确认后自动更新并重启；LocalFrameData 中的人脸与标记数据会保留。</li>"
            "</ul>",
        ),
        "en": (
            "Workbench tutorial",
            "<p><b>Keyboard shortcuts</b></p>"
            "<ul>"
            "<li><b>1–5</b>: rate the current photo 1–5 stars; <b>0</b>: clear the rating. For JPG/TIFF files the rating is saved as Windows “Rating”, so Explorer can sort and group by stars.</li>"
            "<li><b>X</b>: cycle through keep / reject / no flag.</li>"
            "<li><b>← / →</b>: previous / next photo; <b>Alt + ← / →</b>: switch RAW / JPG / PSD formats in the same group.</li>"
            "<li><b>F</b>: enter or leave fullscreen preview.</li>"
            "</ul>"
            "<p><b>Bottom toolbar</b></p>"
            "<ul>"
            "<li>Keep / Reject flags sit next to the stars. The filter button is now beside the flags; click it to filter by text or marks.</li>"
            "<li>Format buttons after the filename: single-click to switch format, double-click to open with the associated app.</li>"
            "<li>Face at the top right detects faces only in the current large preview: click a box to name it, or drag directly on the photo to draw and name a face box. Fit / Fill switches the preview scaling.</li>"
            "</ul>"
            "<p><b>Portable updates</b></p>"
            "<ul>"
            "<li>Drop a newer portable ZIP onto the window, confirm, and LocalFrame updates and restarts while preserving data in LocalFrameData.</li>"
            "</ul>",
        ),
    },
    "filter": {
        "zh": (
            "筛选素材",
            "<p>点击旗标旁的筛选按钮打开筛选面板。</p>"
            "<ul>"
            "<li>在输入框搜索文件名、扩展名或人物姓名，结果会即时更新。</li>"
            "<li>星级筛选按“≥ N 星”生效：把鼠标停靠在星级上，右侧会展开菜单，可选择或排除“≥ N 星”。</li>"
            "<li>“保留 / 废弃 / 未标记”每项都提供“选择”和“排除”；多个条件会同时生效。</li>"
            "<li>有筛选条件时按钮会高亮；点击“重置筛选”即可恢复完整列表。</li>"
            "<li>从人物组进入图库时，如果只有人物筛选，再点一次“图库”可取消；有其他筛选条件时会保留人物筛选。</li>"
            "<li>筛选只影响显示，不会删除或修改原片。</li>"
            "</ul>",
        ),
        "en": (
            "Filter materials",
            "<p>Click the filter button beside the flags to open this panel.</p>"
            "<ul>"
            "<li>Search by filename, extension or person name; results update as you type.</li>"
            "<li>Rating filter uses ≥ N stars: hover over the stars to open a menu on the right, then include or exclude ≥ N stars.</li>"
            "<li>Keep / Reject / Unmarked each offer Include and Exclude; multiple conditions combine.</li>"
            "<li>The button highlights while a filter is active. Click Reset filters to restore the full list.</li>"
            "<li>When arriving from a people group, clicking Library again clears a person-only filter; other active filters stay.</li>"
            "<li>Filtering only changes what is shown and never deletes or edits originals.</li>"
            "</ul>",
        ),
    },
    "people": {
        "zh": (
            "人物分组教程",
            "<p><b>扫描与分组</b></p>"
            "<ul>"
            "<li>选择素材根目录后进入“人物”，启用本地人物分组并点击“扫描人物”。识别在本机离线完成，不会上传照片。</li>"
            "<li>人物组卡片上方显示组内最亮的人脸缩略图，下方显示名称；单击卡片查看组内照片，双击缩略图可回到大图工作台。</li>"
            "<li>“匹配人脸”可用姓名查找当前照片中相似的人脸并自动命名；也可在大图中点击“人脸”后框选并输入名字。</li>"
            "<li>相同规范化姓名会复用同一人物组；命名留空会删除该人脸框，只改索引，不改原图。</li>"
            "</ul>"
            "<p><b>锁定与重扫</b></p>"
            "<ul>"
            "<li>“一键锁定”保护已确认的人物组；重新扫描不会改动锁定组，只会重建未锁定组。</li>"
            "<li>“一键清除”仅删除未锁定的人物组和人脸框索引，不删除原片、评分或边车文件。</li>"
            "<li>重新扫描和清除都会更新本地人脸索引，建议先锁定满意的人物组。</li>"
            "</ul>"
            "<p><b>归档与数据</b></p>"
            "<ul>"
            "<li>“按人物归档到文件夹”会先让你选择目标目录；遇到重名会询问合并、替换或跳过。</li>"
            "<li>人脸索引数据保存在软件根目录的 LocalFrameData\\faces 中，不会随原图移动。</li>"
            "</ul>",
        ),
        "en": (
            "People groups tutorial",
            "<p><b>Scan and group</b></p>"
            "<ul>"
            "<li>Choose a source root, open People, enable local people grouping and click Scan people. Recognition runs offline and never uploads photos.</li>"
            "<li>Each group card shows the brightest face thumbnail above its name. Click a card to view members; double-click a thumbnail to open the workbench.</li>"
            "<li>Match face finds similar faces in the current photo by name. You can also click Face in the workbench, draw a box and name it.</li>"
            "<li>Normalized equal names reuse one group. Leaving a name empty deletes that face box from the index only, never the original file.</li>"
            "</ul>"
            "<p><b>Lock and rescan</b></p>"
            "<ul>"
            "<li>Lock protects confirmed groups. Rescan keeps locked groups and rebuilds only unlocked ones.</li>"
            "<li>Clear removes unlocked groups and face indexes only; originals, ratings and sidecars stay untouched.</li>"
            "</ul>"
            "<p><b>Archive and data</b></p>"
            "<ul>"
            "<li>Archive by person asks for a destination first and prompts for merge, replace or skip on conflicts.</li>"
            "<li>Face indexes live under LocalFrameData\\faces beside the app and are not moved with photos.</li>"
            "</ul>",
        ),
    },
}


def tutorial_content(topic, english=False):
    entry = TUTORIALS.get(topic, TUTORIALS["navigation"])
    return entry["en" if english else "zh"]


class HelpButton(QPushButton):
    """Small circular question mark that opens the matching tutorial."""

    def __init__(self, parent, topic):
        super().__init__("?", parent)
        self.topic = topic
        self.setObjectName("helpDot")
        self.setFixedSize(22, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip("查看使用教程" if getattr(parent, "language", "zh") != "en" else "Open tutorial")
        self.setAccessibleName(self.toolTip())
        self.setProperty("helpTopic", topic)


def make_help_button(host, topic, parent=None):
    button = HelpButton(parent if parent is not None else host, topic)
    en = getattr(host, "language", "zh") == "en"
    button.setToolTip("Open tutorial" if en else "查看使用教程")
    button.setAccessibleName(button.toolTip())
    button.clicked.connect(lambda _checked=False, h=host, t=topic: show_tutorial(h, t))
    return button


def show_tutorial(host, topic):
    dialog = TutorialDialog(host, topic)
    return dialog.exec()


class TutorialDialog(QDialog):
    """Scrollable, topic-specific usage guide."""

    def __init__(self, host, topic):
        super().__init__(host)
        self.host = host
        self.topic = topic
        en = host.language == "en"
        title, body = tutorial_content(topic, en)
        self.setWindowTitle(f"{title} · LocalFrame")
        self.resize(600, 520)
        self.setMinimumSize(480, 360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 16)
        layout.setSpacing(12)
        heading = QLabel(title)
        heading.setObjectName("title")
        layout.addWidget(heading)
        self.body_label = QLabel(body)
        self.body_label.setObjectName("muted")
        self.body_label.setWordWrap(True)
        self.body_label.setTextFormat(Qt.TextFormat.RichText)
        self.body_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        self.body_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.body_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: 0; }")
        scroll.setWidget(self.body_label)
        layout.addWidget(scroll, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self.close_button = buttons.button(QDialogButtonBox.StandardButton.Close)
        self.close_button.setText("Close" if en else "关闭")
        layout.addWidget(buttons)


class UpdateProgressDialog(QDialog):
    """Modal update progress window shown while staging and restarting."""

    def __init__(self, host, version_line="", package_name=""):
        super().__init__(host)
        self.host = host
        self.en = host.language == "en"
        self._can_close = False
        self.setWindowTitle("Updating LocalFrame" if self.en else "正在更新 LocalFrame")
        self.setMinimumWidth(520)
        self.setModal(True)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 18)
        layout.setSpacing(10)

        title = QLabel("Updating LocalFrame" if self.en else "正在更新 LocalFrame")
        title.setObjectName("title")
        layout.addWidget(title)

        subtitle_text = f"LocalFrame {version_line} · {package_name}" if package_name else f"LocalFrame {version_line}"
        subtitle = QLabel(subtitle_text)
        subtitle.setObjectName("muted")
        layout.addWidget(subtitle)

        self.status_label = QLabel("Preparing update…" if self.en else "正在准备更新…")
        self.status_label.setObjectName("section")
        layout.addWidget(self.status_label)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(10)
        layout.addWidget(self.progress)

        detail_row = QHBoxLayout()
        detail_row.setContentsMargins(0, 0, 0, 0)
        detail_row.setSpacing(10)
        self.detail_label = QLabel("")
        self.detail_label.setObjectName("muted")
        self.detail_label.setWordWrap(False)
        detail_row.addWidget(self.detail_label, 1)
        self.percent_label = QLabel("0%")
        self.percent_label.setObjectName("muted")
        self.percent_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        detail_row.addWidget(self.percent_label)
        layout.addLayout(detail_row)

        self.close_button = QPushButton("Close" if self.en else "关闭")
        self.close_button.setObjectName("primary")
        self.close_button.setMinimumWidth(96)
        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(self.close_button)
        layout.addLayout(button_row)
        self.close_button.hide()
        self.close_button.clicked.connect(self._user_close)

    def _short_detail(self, detail, limit=64):
        text = str(detail or "")
        return text if len(text) <= limit else "…" + text[-limit:]

    def set_progress(self, percent, status, detail=""):
        value = max(0, min(100, int(percent)))
        self.progress.setValue(value)
        self.percent_label.setText(f"{value}%")
        self.status_label.setText(str(status))
        self.detail_label.setText(self._short_detail(detail))
        self.detail_label.setToolTip(str(detail))
        QApplication.processEvents()

    def set_failed(self, message):
        self._can_close = True
        self.setWindowTitle("Update failed" if self.en else "更新失败")
        self.status_label.setText("Update failed" if self.en else "更新失败")
        self.status_label.setStyleSheet("color: #ff8f8f;")
        self.detail_label.setText(self._short_detail(message, 120))
        self.detail_label.setToolTip(str(message))
        self.percent_label.setText("")
        self.close_button.show()

    def finish(self):
        self._can_close = True
        self.accept()

    def _user_close(self):
        self._can_close = True
        self.reject()

    def closeEvent(self, event):
        if not self._can_close:
            event.ignore()
            return
        super().closeEvent(event)


class UpdateStageWorker(QThread):
    """Extract and validate the update payload off the UI thread."""

    progress = Signal(int, int, str)
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, zip_path, work_dir, info, target_dir, parent_pid, parent=None):
        super().__init__(parent)
        self.zip_path = Path(zip_path)
        self.work_dir = Path(work_dir)
        self.info = info
        self.target_dir = Path(target_dir)
        self.parent_pid = int(parent_pid)

    def run(self):
        import shutil
        import time
        last_emit = [0.0]

        def report(done, total, relative):
            now = time.monotonic()
            if done >= total or now - last_emit[0] >= 0.04:
                last_emit[0] = now
                self.progress.emit(done, total, relative)

        try:
            staged = updater.stage_update_package(
                self.zip_path, self.work_dir, self.info, progress=report)
            try:
                plan = updater.launch_update_helper(
                    staged, self.target_dir, self.parent_pid)
            except Exception:
                shutil.rmtree(staged.work_dir, ignore_errors=True)
                raise
            self.ready.emit(plan)
        except Exception as exc:
            self.failed.emit(str(exc))


class SettingsDialog(QDialog):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.draft = PreviewPreferences(host.prefs)
        en = host.language == "en"
        self._en = en
        self.setWindowTitle("Settings · LocalFrame" if en else "设置 · LocalFrame")
        self.resize(900, 720)
        self.setMinimumSize(780, 600)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(12)
        header = QHBoxLayout(); header.setContentsMargins(0, 0, 0, 0)
        title = QLabel("Settings" if en else "设置")
        title.setObjectName("title")
        header.addWidget(title); header.addStretch()
        layout.addLayout(header)

        body = QHBoxLayout(); body.setContentsMargins(0, 0, 0, 0); body.setSpacing(16)
        layout.addLayout(body, 1)
        self.category_panel = QFrame(); self.category_panel.setObjectName("settingsNav"); self.category_panel.setFixedWidth(156)
        self.category_layout = QVBoxLayout(self.category_panel); self.category_layout.setContentsMargins(8, 8, 8, 8); self.category_layout.setSpacing(6)
        body.addWidget(self.category_panel)
        self.stack = QStackedWidget(); self.stack.setObjectName("settingsStack")
        body.addWidget(self.stack, 1)
        self.page_widgets = []
        self.category_group = QButtonGroup(self); self.category_group.setExclusive(True)
        self.category_buttons = []

        # ---- Appearance page ----
        page = self._new_page(
            "外观" if not en else "Appearance",
            "主题、强调色与毛玻璃效果会立即预览。" if not en else "Theme, accent color and glass effects preview immediately.",
        )
        self.theme = QComboBox(); self.theme.addItems(["跟随系统", "浅色", "深色"] if host.language == "zh" else ["System", "Light", "Dark"])
        self.theme.setCurrentIndex({"auto": 0, "light": 1, "dark": 2}.get(host.prefs.value("theme", "auto"), 0))
        page.addWidget(self._row("主题" if not en else "Theme", "选择跟随系统、浅色或深色界面。" if not en else "Follow the system, or force light or dark mode.", self.theme, control_width=260))

        self.accent_base = str(host.prefs.value("accentBase", host.prefs.value("accent", "#586fe8")))
        h, s, l, _ = QColor(self.accent_base).getHslF()
        self._hue_base = round((h if h >= 0 else .6) * 360) % 360
        self._sat_base = int(host.prefs.value("accentSaturation", round(s * 100)))
        self._light_base = int(host.prefs.value("accentLightness", round(l * 100)))
        palette_box = QFrame(); palette_box.setObjectName("subpanel")
        palette_layout = QVBoxLayout(palette_box); palette_layout.setContentsMargins(12, 12, 12, 12); palette_layout.setSpacing(10)
        palette_grid = QGridLayout(); palette_grid.setSpacing(8); self.accent_swatches = []
        swatch_values = ["#586fe8", "#2878d0", "#1b9b91", "#39a66b", "#d59c24", "#e26b42", "#dc4d69", "#c14bb0", "#845ed2", "#586579", "#263b65", "#222936"]
        for index, value in enumerate(swatch_values):
            swatch = QPushButton(); swatch.setObjectName("accentSwatch"); swatch.setFixedSize(32, 30); swatch.setCheckable(True)
            swatch.setCursor(Qt.CursorShape.PointingHandCursor); swatch.setProperty("swatchColor", value)
            swatch.setStyleSheet(f"QPushButton#accentSwatch {{ background:{value}; border:2px solid transparent; border-radius:8px; padding:0; min-height:26px; }}")
            swatch.setAccessibleName(value); swatch.setToolTip(value.upper())
            swatch.clicked.connect(lambda checked=False, c=value: self.choose_accent_base(c))
            palette_grid.addWidget(swatch, index // 6, index % 6); self.accent_swatches.append(swatch)
        palette_layout.addLayout(palette_grid)
        self.spectrum = QWidget(); self.spectrum.setObjectName("hueSpectrum"); self.spectrum.setFixedHeight(24)
        self.spectrum.setToolTip("色相色谱 / Hue spectrum")
        self.spectrum.setStyleSheet("QWidget#hueSpectrum { border:1px solid rgba(120,135,160,100); border-radius:8px; background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #ff0000,stop:.167 #ffff00,stop:.333 #00ff00,stop:.5 #00ffff,stop:.667 #0000ff,stop:.833 #ff00ff,stop:1 #ff0000); }")
        self.spectrum.installEventFilter(self); palette_layout.addWidget(self.spectrum)
        sample_row = QHBoxLayout(); sample_row.setContentsMargins(0, 0, 0, 0); sample_row.setSpacing(10)
        sample_row.addWidget(QLabel("强调色" if not en else "Accent")); sample_row.addStretch()
        self.accent_hex = QLabel(); self.accent_hex.setObjectName("pill")
        self.accent_preview = GlowButton(); self.accent_preview.setMinimumWidth(74); self.accent_preview.setMaximumWidth(112)
        sample_row.addWidget(self.accent_hex); sample_row.addWidget(self.accent_preview); palette_layout.addLayout(sample_row)
        self.hue = QSlider(Qt.Orientation.Horizontal); self.hue.setRange(-180, 180); self.hue.setValue(int(host.prefs.value("accentHue", 0)))
        self.saturation = QSlider(Qt.Orientation.Horizontal); self.saturation.setRange(0, 100); self.saturation.setValue(int(host.prefs.value("accentSaturation", self._sat_base)))
        self.lightness = QSlider(Qt.Orientation.Horizontal); self.lightness.setRange(0, 100); self.lightness.setValue(int(host.prefs.value("accentLightness", self._light_base)))
        for key, label, control in (("lightness", "明度" if not en else "Lightness", self.lightness), ("hue", "色相" if not en else "Hue", self.hue), ("saturation", "鲜艳度" if not en else "Vividness", self.saturation)):
            value_label = QLabel(); value_label.setObjectName("muted"); value_label.setFixedWidth(48)
            palette_layout.addWidget(self._color_slider_row(label, control, value_label))
            setattr(self, key + "_value", value_label)
        page.addWidget(self._row("强调色" if not en else "Accent color", "从预设色板选择，或拖动滑块微调。" if not en else "Choose a preset swatch or fine-tune with the sliders.", palette_box, stacked=True))

        self.glass = QSlider(Qt.Orientation.Horizontal); self.glass.setRange(0, 100); self.glass.setValue(int(host.prefs.value("glass", 55)))
        glass_row, self.glass_value = self._slider_with_value(self.glass, "%")
        page.addWidget(self._row("毛玻璃强度" if not en else "Glass strength", "控制侧栏与面板的半透明质感。" if not en else "Controls the translucent glass effect on panels.", glass_row, control_width=280))
        page.addStretch(1)

        # ---- Browsing page ----
        page = self._new_page(
            "浏览与操作" if not en else "Browsing & controls",
            "调整动效、快捷键、胶片栏和启动行为。" if not en else "Tune motion, shortcuts, filmstrip and startup behavior.",
        )
        self.motion = QComboBox(); self.motion.addItems(["完整 · 错开淡入", "精简 · 即时状态", "关闭装饰动效"] if not en else ["Full · staggered fade", "Reduced · instant feedback", "Off"])
        self.motion.setCurrentIndex({"full": 0, "reduced": 1, "off": 2}.get(host.prefs.value("motion", "full"), 0))
        page.addWidget(self._row("动效" if not en else "Motion", "选择界面动画的丰富程度。" if not en else "Choose how much interface motion to use.", self.motion, control_width=260))
        self.guide_button = QPushButton("重新播放新手引导" if not en else "Replay quick tour")
        self.guide_button.setObjectName("quiet")
        self.guide_button.setToolTip("重新查看带半透明遮罩和动图讲解的新手引导" if not en else "Replay the spotlight tour with animated explanations")
        self.guide_button.clicked.connect(self._replay_guide)
        page.addWidget(self._row("新手引导" if not en else "Quick tour", "重新查看带遮罩和动图演示的新手教程。" if not en else "Replay the spotlight tour with animated explanations.", self.guide_button, control_width=260))
        self.shortcut = QComboBox(); self.shortcut.addItems(["LocalFrame 默认", "Ctrl+数字"] if not en else ["LocalFrame default", "Ctrl + number"])
        self.shortcut.setCurrentIndex(1 if host.prefs.value("shortcuts", "classic") == "lightroom" else 0)
        page.addWidget(self._row("快捷键预设" if not en else "Shortcut preset", "大图工作台中的数字键 1–5 在两种预设下都可直接评分。" if not en else "Number keys 1–5 rate directly in the workbench under either preset.", self.shortcut, control_width=260))
        self.thumb = QSlider(Qt.Orientation.Horizontal); self.thumb.setRange(72, 160); self.thumb.setSingleStep(8); self.thumb.setValue(int(host.prefs.value("thumbnail", 104)))
        thumb_row, self.thumb_value = self._slider_with_value(self.thumb, " px")
        page.addWidget(self._row("胶片缩略图" if not en else "Filmstrip thumbnails", "调整底部胶片栏缩略图的显示大小。" if not en else "Changes thumbnail size in the bottom filmstrip.", thumb_row, control_width=280))
        self.fit = QComboBox(); self.fit.addItems(["完整显示（适应）", "裁切铺满（填充）"] if not en else ["Fit entire photo", "Fill and crop"])
        self.fit.setCurrentIndex(1 if host.prefs.value("fitMode", "fit") == "fill" else 0)
        page.addWidget(self._row("默认预览" if not en else "Default preview", "大图默认完整显示，或裁切铺满预览区。" if not en else "Show the full photo by default, or fill and crop.", self.fit, control_width=260))
        self.auto = QCheckBox("启用" if not en else "Enabled")
        self.auto.setChecked(host.prefs.value("autoScan", True, type=bool))
        self.auto.setAccessibleName("启动时自动扫描上次素材目录" if not en else "Scan the last folder on startup")
        page.addWidget(self._row("启动行为" if not en else "Startup", "打开软件时自动扫描上次使用的素材目录。" if not en else "Scan the last used source folder when LocalFrame starts.", self.auto, control_width=260))
        page.addStretch(1)

        # ---- Face page ----
        page = self._new_page(
            "人物识别" if not en else "Face recognition",
            "以下参数只影响后续识别和重新扫描，不改动已锁定人物组。" if not en else "These settings affect future scans only and never change locked groups.",
        )
        self.face_precision = QSlider(Qt.Orientation.Horizontal); self.face_precision.setRange(0, 100)
        self.face_precision.setValue(int(host.prefs.value("facePrecision", 50)))
        self.face_precision.setToolTip("数值越高，自动归组越保守；只影响后续识别和重新扫描，不改动已锁定分组。")
        precision_row, self.face_precision_value = self._slider_with_value(self.face_precision, "%")
        page.addWidget(self._row("人脸识别精确度" if not en else "Face match precision", "数值越高，自动归组越保守；只影响后续识别和重新扫描。" if not en else "Higher values group faces more conservatively for future scans.", precision_row, control_width=280))
        self.clothing_strength = QSlider(Qt.Orientation.Horizontal); self.clothing_strength.setRange(0, 100)
        self.clothing_strength.setValue(int(host.prefs.value("clothingStrength", 50)))
        self.clothing_strength.setToolTip("辅助利用衣着颜色提高连续拍摄照片的归组概率；设为 0 可关闭衣物加分。")
        clothing_row, self.clothing_strength_value = self._slider_with_value(self.clothing_strength, "%")
        page.addWidget(self._row("衣物辅助识别强度" if not en else "Clothing assistance", "温和利用衣着颜色辅助归组，设为 0 可关闭。" if not en else "Gently use clothing color as grouping assistance; set 0 to disable.", clothing_row, control_width=280))
        page.addStretch(1)

        # ---- General & about page ----
        page = self._new_page(
            "通用与关于" if not en else "General & about",
            "界面语言、版本、许可证与反馈渠道。" if not en else "Language, version, licenses and feedback contact.",
        )
        self.language = QComboBox(); self.language.addItems(["简体中文", "English"]); self.language.setCurrentIndex(1 if host.language == "en" else 0)
        page.addWidget(self._row("界面语言" if not en else "Language", "切换软件界面语言。" if not en else "Switch the interface language.", self.language, control_width=260))

        feedback_control = QWidget(); feedback_layout = QHBoxLayout(feedback_control)
        feedback_layout.setContentsMargins(0, 0, 0, 0); feedback_layout.setSpacing(10)
        self.feedback_qq_label = QLabel("QQ：2056827535"); self.feedback_qq_label.setObjectName("pill")
        self.feedback_qq_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.copy_qq_button = QPushButton("复制 QQ" if not en else "Copy QQ"); self.copy_qq_button.setObjectName("quiet")
        self.copy_qq_button.clicked.connect(self._copy_feedback_qq)
        feedback_layout.addWidget(self.feedback_qq_label); feedback_layout.addStretch(); feedback_layout.addWidget(self.copy_qq_button)
        page.addWidget(self._row("反馈与联系" if not en else "Feedback & contact", "遇到问题或有建议，欢迎通过 QQ 联系作者。" if not en else "Found a bug or have a suggestion? Contact the author on QQ.", feedback_control, control_width=280))

        self.version_value = QLabel(f"v{APP_VERSION}"); self.version_value.setObjectName("pill")
        self.version_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        page.addWidget(self._row("当前版本" if not en else "Version", "LocalFrame 桌面选片工具。" if not en else "LocalFrame desktop photo culling tool.", self.version_value, control_width=260))
        self.author_value = QLabel(APP_AUTHOR); self.author_value.setObjectName("pill")
        self.author_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        page.addWidget(self._row("作品签名" if not en else "Signature", "软件作者签名。" if not en else "Author signature.", self.author_value, control_width=260))
        license_row = QWidget(); license_layout = QHBoxLayout(license_row); license_layout.setContentsMargins(0, 0, 0, 0); license_layout.setSpacing(10)
        self.license_value = QLabel(APP_LICENSE); self.license_value.setObjectName("pill")
        self.about_button = QPushButton("关于 / 许可证" if not en else "About / licenses"); self.about_button.setObjectName("quiet")
        self.about_button.clicked.connect(self._show_about)
        license_layout.addWidget(self.license_value); license_layout.addStretch(); license_layout.addWidget(self.about_button)
        page.addWidget(self._row("许可证" if not en else "License", "GPL-3.0；模型和第三方组件许可见“关于 / 许可证”。" if not en else "GPL-3.0; model and third-party notices are under About / licenses.", license_row, control_width=280))
        page.addStretch(1)

        for index, (zh, other) in enumerate((("外观", "Appearance"), ("浏览与操作", "Browsing"), ("人物识别", "Face"), ("通用与关于", "About"))):
            button = QPushButton(zh if not en else other); button.setObjectName("settingsCategory"); button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor); button.setMinimumHeight(38)
            self.category_group.addButton(button, index); self.category_layout.addWidget(button)
            self.category_buttons.append(button)
            button.clicked.connect(lambda checked=False, i=index: self.stack.setCurrentIndex(i))
        self.category_layout.addStretch(1)
        self.category_buttons[0].setChecked(True); self.stack.setCurrentIndex(0)

        self.note = QLabel("更改立即预览；点击“应用”保存。数据与设置保存在 LocalFrameData。" if not en else "Changes preview immediately; Apply saves them. Data and settings stay in LocalFrameData.")
        self.note.setObjectName("muted"); self.note.setWordWrap(True); layout.addWidget(self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel)
        self.apply_button = buttons.button(QDialogButtonBox.StandardButton.Apply); self.apply_button.setObjectName("primaryCompact")
        self.cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel); self.cancel_button.setObjectName("quiet")
        self.apply_button.clicked.connect(self._commit)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.update_accent_preview(initial=True)
        self.host.prefs = self.draft
        self._sliders = [self.glass, self.thumb, self.face_precision, self.clothing_strength, self.hue, self.saturation, self.lightness]
        for slider in self._sliders:
            slider.setTracking(True)
            slider.setCursor(Qt.CursorShape.PointingHandCursor)
            slider.setMinimumHeight(24)
        for widget in (self.theme, self.motion, self.shortcut, self.fit, self.language, self.auto):
            signal = widget.stateChanged if isinstance(widget, QCheckBox) else widget.currentIndexChanged
            signal.connect(self.apply_live)
        for slider in (self.glass, self.thumb, self.face_precision, self.clothing_strength):
            slider.valueChanged.connect(self._slider_changed)
            slider.sliderReleased.connect(self._flush_slider)
        for slider in (self.hue, self.saturation, self.lightness):
            slider.valueChanged.connect(self._color_slider_changed)
            slider.sliderReleased.connect(self._flush_slider)
        self._update_actions()
        self._refresh_swatch_borders(getattr(host, "_dark_theme", False))

    def _new_page(self, title, hint):
        scroll = QScrollArea(); scroll.setObjectName("settingsPage"); scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame); scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget(); content.setObjectName("settingsPageContent")
        layout = QVBoxLayout(content); layout.setContentsMargins(4, 2, 12, 8); layout.setSpacing(14)
        heading = QLabel(title); heading.setObjectName("settingsPageTitle"); layout.addWidget(heading)
        if hint:
            hint_label = QLabel(hint); hint_label.setObjectName("settingsPageHint"); hint_label.setWordWrap(True); layout.addWidget(hint_label)
        scroll.setWidget(content); self.stack.addWidget(scroll); self.page_widgets.append(scroll)
        return layout

    def _row(self, title, hint, control, control_width=260, stacked=False):
        frame = QFrame(); frame.setObjectName("settingsRow")
        if stacked:
            box = QVBoxLayout(frame); box.setContentsMargins(16, 14, 16, 14); box.setSpacing(12)
            text_box = QVBoxLayout(); text_box.setSpacing(4)
            title_label = QLabel(title); title_label.setObjectName("settingsRowTitle"); title_label.setWordWrap(True); text_box.addWidget(title_label)
            if hint:
                hint_label = QLabel(hint); hint_label.setObjectName("settingsRowHint"); hint_label.setWordWrap(True); text_box.addWidget(hint_label)
            box.addLayout(text_box); box.addWidget(control)
        else:
            box = QHBoxLayout(frame); box.setContentsMargins(16, 14, 16, 14); box.setSpacing(18)
            text_box = QVBoxLayout(); text_box.setSpacing(4)
            title_label = QLabel(title); title_label.setObjectName("settingsRowTitle"); title_label.setWordWrap(True); text_box.addWidget(title_label)
            if hint:
                hint_label = QLabel(hint); hint_label.setObjectName("settingsRowHint"); hint_label.setWordWrap(True); text_box.addWidget(hint_label)
            box.addLayout(text_box, 1)
            holder = QWidget(); holder.setFixedWidth(control_width)
            holder_layout = QHBoxLayout(holder); holder_layout.setContentsMargins(0, 0, 0, 0); holder_layout.setSpacing(0)
            holder_layout.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
            box.addWidget(holder, 0, Qt.AlignmentFlag.AlignVCenter)
        return frame

    def _show_about(self):
        AboutDialog(self.host).exec()

    def _replay_guide(self):
        self.accept()
        QTimer.singleShot(80, self.host.replay_onboarding)

    def _copy_feedback_qq(self):
        QApplication.clipboard().setText("2056827535")
        original = "复制 QQ" if self.host.language == "zh" else "Copy QQ"
        self.copy_qq_button.setText("已复制" if self.host.language == "zh" else "Copied")
        button = self.copy_qq_button
        def restore():
            try:
                button.setText(original)
            except RuntimeError:
                pass
        QTimer.singleShot(1400, restore)

    def _slider_dragging(self):
        return any(slider.isSliderDown() for slider in getattr(self, "_sliders", ()))

    def _slider_changed(self, *_):
        # While the mouse is down, skip rebuilding the whole app stylesheet so
        # the slider handle moves smoothly; values are applied on release.
        if self._slider_dragging():
            return
        self._flush_slider()

    def _color_slider_changed(self, *_):
        self.update_accent_preview(apply_global=False)
        if self._slider_dragging():
            return
        self._flush_slider()

    def _flush_slider(self, *_):
        self.apply_live()

    def _accent_color(self):
        return adjusted_accent_color(self.accent_base, self.hue.value(), self.saturation.value(), self.lightness.value()).name()

    def _collect_values(self):
        return {
            "theme": ["auto", "light", "dark"][self.theme.currentIndex()],
            "glass": self.glass.value(),
            "motion": ["full", "reduced", "off"][self.motion.currentIndex()],
            "shortcuts": ["classic", "lightroom"][self.shortcut.currentIndex()],
            "thumbnail": self.thumb.value(),
            "fitMode": ["fit", "fill"][self.fit.currentIndex()],
            "facePrecision": self.face_precision.value(),
            "clothingStrength": self.clothing_strength.value(),
            "language": ["zh", "en"][self.language.currentIndex()],
            "autoScan": self.auto.isChecked(),
            "accentBase": self.accent_base,
            "accentHue": self.hue.value(),
            "accentSaturation": self.saturation.value(),
            "accentLightness": self.lightness.value(),
            "accent": self._accent_color(),
        }

    def _commit(self):
        self.update_accent_preview(apply_global=False)
        self.draft.pending.update(self._collect_values())
        self.draft.commit()
        en = self.host.language == "en"
        if self.draft.saved.status() == QSettings.Status.NoError:
            self.note.setText("Applied. Your preferences are saved." if en else "已应用，设置已保存。")
        else:
            self.note.setText("Could not save preferences." if en else "设置未能保存。")

    def _update_actions(self):
        en = self.host.language == "en"
        self.apply_button.setText("Apply" if en else "应用")
        self.cancel_button.setText("Cancel" if en else "取消")
        self.note.setText("Changes preview immediately. Apply saves them." if en else "更改立即预览；点击“应用”保存。")

    def done(self, result):
        if self.host.prefs is self.draft:
            self.host.prefs = self.draft.saved
            self.draft.pending.clear()
            self.host.apply_preferences()
        super().done(result)

    def _color_slider_row(self, label, control, value_label):
        row = QWidget(); layout = QHBoxLayout(row); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(8)
        name = QLabel(label); name.setMinimumWidth(52); layout.addWidget(name); layout.addWidget(control, 1); layout.addWidget(value_label)
        return row

    def _slider_with_value(self, control, suffix=""):
        row = QWidget(); layout = QHBoxLayout(row); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(10)
        layout.addWidget(control, 1)
        value = QLabel(f"{control.value()}{suffix}"); value.setObjectName("muted"); value.setFixedWidth(48)
        value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(value)
        control.valueChanged.connect(lambda v: value.setText(f"{v}{suffix}"))
        return row, value

    def choose_accent_base(self, color):
        self.accent_base = color; h, s, l, _ = QColor(color).getHslF()
        self._hue_base = round((h if h >= 0 else .6) * 360) % 360; self._sat_base = round(s * 100); self._light_base = round(l * 100)
        for control, value in ((self.hue, 0), (self.saturation, self._sat_base), (self.lightness, self._light_base)):
            control.blockSignals(True); control.setValue(value); control.blockSignals(False)
        self.update_accent_preview()

    def eventFilter(self, obj, event):
        if obj is getattr(self, "spectrum", None) and event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove):
            if event.type() == QEvent.Type.MouseButtonPress or event.buttons() & Qt.MouseButton.LeftButton:
                x = max(0, min(obj.width() - 1, event.position().x()))
                hue = round(x / max(1, obj.width() - 1) * 360) % 360
                self.accent_base = QColor.fromHslF(hue / 360, self.saturation.value() / 100, self.lightness.value() / 100).name()
                self._hue_base = hue; self._sat_base = self.saturation.value(); self._light_base = self.lightness.value()
                self.hue.setValue(0); self.update_accent_preview(); return True
        return super().eventFilter(obj, event)

    def update_accent_preview(self, *_, initial=False, apply_global=True):
        color = self._accent_color()
        self.accent_preview.setText("示例" if self.host.language == "zh" else "Sample")
        self.accent_preview.setStyleSheet(f"QPushButton {{ background:{color}; color:{accent_foreground(color)}; border:1px solid {color}; }}")
        self.accent_hex.setText(color.upper())
        self.hue_value.setText(f"{self.hue.value():+d}°")
        self.saturation_value.setText(f"{self.saturation.value()}%")
        self.lightness_value.setText(f"{self.lightness.value()}%")
        for swatch in self.accent_swatches:
            swatch.setChecked(str(swatch.property("swatchColor")).lower() == self.accent_base.lower())
        if not initial:
            self.draft.pending.update(accentBase=self.accent_base, accentHue=self.hue.value(), accentSaturation=self.saturation.value(), accentLightness=self.lightness.value(), accent=color)
            if apply_global:
                self.host.apply_preferences()
                self._refresh_swatch_borders(self.host._dark_theme)
                self._update_actions()

    def _refresh_swatch_borders(self, dark):
        for swatch in self.accent_swatches:
            color = str(swatch.property("swatchColor"))
            border = ("#edf1f8" if dark else "#263445") if swatch.isChecked() else "transparent"
            swatch.setStyleSheet(f"QPushButton#accentSwatch {{ background:{color}; border:2px solid {border}; border-radius:8px; padding:0; min-height:26px; }}")

    def apply_live(self, *_):
        self.draft.pending.update(self._collect_values())
        self.host.apply_preferences()
        self._update_actions()


CATALOG_BATCH = 200


def catalog_index(root, cards):
    """Prepare immutable search fields and scope labels in the scan worker."""
    root = Path(os.path.abspath(root))
    folders = {root: normalized_path(root)}
    fields = []
    for card in cards:
        if card.directory not in folders:
            folders[card.directory] = normalized_path(card.directory)
        names = "".join(" " + f.path.name.casefold() for f in card.files)
        fields.append((card.label.casefold(), names, folders[card.directory]))
    directories = [root, *sorted(folders.keys() - {root}, key=folders.get)]
    # Count trailing path components so only repeated basenames need context.
    suffixes = Counter(parts[-n:] for path in directories
                       for parts in [tuple(p.casefold() for p in path.parts)]
                       for n in range(1, len(parts) + 1))
    scopes = []
    for path in directories:
        parts = tuple(p.casefold() for p in path.parts)
        length = next(n for n in range(1,len(parts)+1) if suffixes[parts[-n:]] == 1)
        label = path.name or path.anchor
        if length > 1: label += " · " + Path(*path.parts[-length:-1]).as_posix()
        scopes.append((label, folders[path]))
    return fields, scopes


def folder_image_counts(root, cards):
    """Total image files in each folder and all of its ancestor folders."""
    root_key = normalized_path(root)
    counts = {root_key: 0}
    root_norm = os.path.normcase(root_key)
    for card in cards:
        directory = normalized_path(card.directory)
        amount = len(card.files)
        if not amount:
            continue
        current = Path(directory)
        while True:
            key = normalized_path(current)
            counts[key] = counts.get(key, 0) + amount
            if os.path.normcase(key) == root_norm:
                break
            parent = current.parent
            if parent == current:
                break
            try:
                parent.relative_to(root_key)
            except ValueError:
                break
            current = parent
    return counts


def in_folder_scope(directory, scope):
    """Whether a normalized photo directory is the selected folder or below it."""
    if not scope:
        return True
    directory = str(directory)
    scope = str(scope)
    return directory == scope or directory.startswith(scope.rstrip("\\") + "\\")


class ScanWorker(QThread):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(int, str)
    def __init__(self, root):
        super().__init__(); self.root=root
        import threading
        self._cancel_event=threading.Event()
    def run(self):
        db = None
        try:
            result = scan_media(self.root, cancel=self._cancel_event, progress=self.progress.emit)
            if self._cancel_event.is_set(): return
            db = Catalog(self.root)
            result.warnings.extend(db.startup_warnings)
            states = {}
            for card in result.cards:
                if self._cancel_event.is_set(): return
                result.warnings.extend(db.reconcile(card))
                states[card.key] = read_card(db, card)
            index = catalog_index(self.root, result.cards)
            if self._cancel_event.is_set(): return
            self.done.emit((result, db, states, index))
            db = None  # ownership transferred to the queued GUI callback
        except Exception as e: self.failed.emit(str(e))
        finally:
            if db is not None: db.close()
    def requestInterruption(self):
        self._cancel_event.set()
        super().requestInterruption()

class CatalogCloseWorker(QThread):
    failed = Signal(str)

    def __init__(self, owner):
        super().__init__(); self.owner = owner

    def run(self):
        try:
            # Both Catalog and MarkSession expose an asynchronous durable close.
            # Waiting here is safe: this worker is never the GUI thread.
            if hasattr(self.owner, "close_async"):
                closing = self.owner.close_async()
            else:
                closing = self.owner.close()
            if closing is not None and hasattr(closing, "result"):
                closing.result()
        except Exception as exc: self.failed.emit(f"关闭目录数据库失败：{exc}")


class PreviewWorker(QThread):
    done = Signal(str, object, str)
    def __init__(self, path, size=(1800, 1400), fast=False):
        super().__init__(); self.path = str(path); self.size = size; self.fast = fast
    def run(self):
        from archive_core import decode_pixels
        from PySide6.QtGui import QImage
        try:
            image = decode_pixels(self.path, self.size, self.fast)
            pixels = image.tobytes()
            qimage = QImage(pixels, image.width, image.height, image.width * 4, QImage.Format.Format_RGBA8888).copy()
            self.done.emit(self.path, qimage, "")
        except Exception as exc: self.done.emit(self.path, None, str(exc))


def _star_path(cx, cy, outer, inner=None):
    inner = outer * 0.45 if inner is None else inner
    path = QPainterPath()
    for i in range(10):
        angle = -math.pi / 2 + i * math.pi / 5
        radius = outer if i % 2 == 0 else inner
        point = QPointF(cx + math.cos(angle) * radius, cy + math.sin(angle) * radius)
        if i == 0:
            path.moveTo(point)
        else:
            path.lineTo(point)
    path.closeSubpath()
    return path


class ThumbnailDelegate(FilmCaptionDelegate):
    def __init__(self, host):
        super().__init__(host.cards_view); self.host = host

    def _row_data(self, index):
        host = self.host
        row = index.row()
        if not (0 <= row < len(host.cards)):
            return row, None, None, MarkState()
        card = host.cards[row]
        entry = card.preview_file or next(iter(card.files), None)
        state = (host.catalog.get_state(card, entry.path) if getattr(host, 'catalog', None) and entry is not None
                 else (host.catalog.get_state(card) if getattr(host, 'catalog', None) else MarkState()))
        return row, card, entry, state

    def paint(self, painter, option, index):
        host = self.host
        if host.cards_view.iconSize().width() > 0 and 0 <= index.row() < len(host.cards):
            host.request_thumbnail(index.row())
        super().paint(painter, option, index)

    def _paint_placeholder(self, painter, rect, dark):
        color = QColor(255, 255, 255, 34) if dark else QColor('#b6c1d4')
        painter.save()
        painter.setPen(QPen(color, 1.6))
        glyph = QRectF(rect.center().x() - 15, rect.center().y() - 12, 30, 24)
        painter.drawRoundedRect(glyph, 4, 4)
        p = QPainterPath()
        p.moveTo(glyph.left() + 4, glyph.bottom() - 5)
        p.lineTo(glyph.left() + 11, glyph.top() + 8)
        p.lineTo(glyph.left() + 17, glyph.bottom() - 8)
        p.lineTo(glyph.left() + 22, glyph.top() + 11)
        p.lineTo(glyph.right() - 4, glyph.bottom() - 5)
        painter.drawPath(p)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(glyph.right() - 7, glyph.top() + 6), 1.8, 1.8)
        painter.restore()

    def _paint_photo(self, painter, rect, icon, radius, selected, dark):
        path = QPainterPath()
        path.addRoundedRect(QRectF(rect), radius, radius)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 18) if dark else QColor('#e9eef6'))
        painter.drawPath(path)
        if isinstance(icon, QIcon) and not icon.isNull():
            pixmap = icon.pixmap(QSize(420, 300), QIcon.Mode.Selected if selected else QIcon.Mode.Normal,
                                 QIcon.State.On if selected else QIcon.State.Off)
            if not pixmap.isNull():
                painter.setClipPath(path)
                scaled = pixmap.scaled(rect.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                       Qt.TransformationMode.SmoothTransformation)
                sx = max(0, (scaled.width() - rect.width()) // 2)
                sy = max(0, (scaled.height() - rect.height()) // 2)
                painter.drawPixmap(QRect(rect), scaled, QRect(sx, sy, rect.width(), rect.height()))
        else:
            self._paint_placeholder(painter, rect, dark)
        painter.restore()

    def _paint_flag_chip(self, painter, x, y, flag, en, anchor_right=False):
        if flag not in ('keep', 'reject'):
            return 0
        is_keep = flag == 'keep'
        fg = QColor('#7ff0b5') if is_keep else QColor('#ff9d9d')
        bg = QColor(20, 90, 55, 190) if is_keep else QColor(120, 30, 38, 190)
        label = ('Keep' if en else '保留') if is_keep else ('Reject' if en else '废弃')
        mark = '✓' if is_keep else '✕'
        text = f'{mark} {label}'
        font = QFont(painter.font()); font.setPointSizeF(max(8.0, font.pointSizeF() - 1.2)); font.setBold(True)
        painter.save(); painter.setFont(font)
        width = painter.fontMetrics().horizontalAdvance(text) + 16
        left = x - width if anchor_right else x
        rect = QRectF(left, y, width, 22)
        painter.setPen(QPen(QColor(fg.red(), fg.green(), fg.blue(), 120), 1))
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 11, 11)
        painter.setPen(fg)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()
        return width

    def paint_grid_card(self, painter, option, index):
        row, card, entry, state = self._row_data(index)
        host = self.host
        dark = bool(getattr(host, '_dark_theme', True))
        en = getattr(host, 'language', 'zh') == 'en'
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        accent = QColor(self.marker_color or option.palette.highlight().color())
        text_color = option.palette.color(QPalette.ColorRole.Text)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = option.rect.adjusted(5, 5, -5, -5)
        if selected:
            bg = QColor(accent); bg.setAlpha(46 if dark else 28)
            border = QColor(accent); border.setAlpha(190)
        elif hovered:
            bg = QColor(255, 255, 255, 30) if dark else QColor(255, 255, 255, 246)
            border = QColor(accent); border.setAlpha(115)
        else:
            bg = QColor(255, 255, 255, 15) if dark else QColor(255, 255, 255, 232)
            border = QColor(255, 255, 255, 26) if dark else QColor('#dce3ef')
        painter.setPen(QPen(border, 1)); painter.setBrush(bg)
        painter.drawRoundedRect(QRectF(rect), 16, 16)
        line_height = option.fontMetrics.lineSpacing()
        text_h = line_height * 2 + 4
        image_rect = QRect(rect.x() + 9, rect.y() + 9, rect.width() - 18, max(20, rect.height() - text_h - 18))
        self._paint_photo(painter, image_rect, index.data(Qt.ItemDataRole.DecorationRole), 11, selected, dark)

        rating = int(getattr(state, 'rating', 0) or 0)
        flag = str(getattr(state, 'flag', '') or '')
        file_count = len(getattr(card, 'files', ()) or ()) if card is not None else 1
        if rating > 0:
            chip = QRectF(image_rect.right() - 48, image_rect.top() + 7, 41, 23)
            painter.setPen(QPen(QColor(255, 255, 255, 52), 1)); painter.setBrush(QColor(12, 16, 26, 180))
            painter.drawRoundedRect(chip, 11.5, 11.5)
            painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor('#f4c453'))
            painter.drawPath(_star_path(chip.left() + 12, chip.center().y(), 5.8, 2.7))
            painter.setPen(QColor('#ffffff')); font = QFont(option.font); font.setPointSizeF(max(8.0, font.pointSizeF() - 1.2)); font.setBold(True)
            painter.setFont(font)
            painter.drawText(QRectF(chip.left() + 20, chip.top(), 18, chip.height()), Qt.AlignmentFlag.AlignCenter, str(rating))
        if flag:
            self._paint_flag_chip(painter, image_rect.left() + 7, image_rect.top() + 7, flag, en)
        if file_count > 1:
            count_text = f'{file_count} ' + ('files' if en else '张')
            font = QFont(option.font); font.setPointSizeF(max(8.0, font.pointSizeF() - 1.4))
            painter.setFont(font)
            cw = painter.fontMetrics().horizontalAdvance(count_text) + 14
            chip = QRectF(image_rect.right() - cw - 7, image_rect.bottom() - 29, cw, 22)
            painter.setPen(QPen(QColor(255, 255, 255, 52), 1)); painter.setBrush(QColor(12, 16, 26, 180))
            painter.drawRoundedRect(chip, 11, 11)
            painter.setPen(QColor('#f0f4ff')); painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, count_text)

        name = entry.path.name if entry is not None else str(getattr(card, 'label', '') or '')
        ext = entry.path.suffix.upper().lstrip('.') if entry is not None else ''
        extras = [x for x in (ext, format_bytes(entry.size) if entry is not None and getattr(entry, 'size', None) is not None else '') if x]
        second = '  ·  '.join(extras)
        text_rect = QRect(rect.x() + 11, image_rect.bottom() + 5, rect.width() - 22, line_height)
        painter.setFont(option.font); painter.setPen(text_color)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         painter.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, text_rect.width()))
        muted = QColor(text_color); muted.setAlpha(165)
        painter.setPen(muted)
        second_rect = QRect(text_rect.x(), text_rect.y() + line_height, text_rect.width(), line_height)
        painter.drawText(second_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         painter.fontMetrics().elidedText(second, Qt.TextElideMode.ElideMiddle, second_rect.width()))
        painter.restore()

class FacePreviewWorker(QThread):
    ready = Signal(object, str)

    def __init__(self, member):
        super().__init__(); self.member = member

    def run(self):
        from PIL import Image, ImageDraw
        from PySide6.QtGui import QImage
        from archive_core import decode_pixels
        try:
            orientation, raw_w, raw_h, w, h = read_image_orientation_size(self.member.path)
            image = decode_pixels(self.member.path, (1600, 1000))
            x, y, bw, bh = _orient_face_box(self.member.bbox, raw_w or w, raw_h or h, orientation)
            sx, sy = image.width/w, image.height/h
            ImageDraw.Draw(image).rectangle((x*sx, y*sy, (x+bw)*sx, (y+bh)*sy), outline="#58db88", width=3)
            pixels = image.tobytes()
            self.ready.emit(QImage(pixels,image.width,image.height,image.width*4,QImage.Format.Format_RGBA8888).copy(), "")
        except Exception as exc: self.ready.emit(None, str(exc))


class FaceThumbWorker(QThread):
    """Small square portrait around one face, decoded at reduced size off the UI thread."""
    ready = Signal(int, int, object)

    def __init__(self, serial, index, member, size):
        super().__init__()
        self.serial, self.index, self.member, self.size = serial, index, member, size

    def run(self):
        from PIL import Image
        from PySide6.QtGui import QImage
        from archive_core import decode_pixels
        image = None
        try:
            orientation, raw_w, raw_h, w, h = read_image_orientation_size(self.member.path)
            span = max(240, self.size * 3)
            picture = decode_pixels(self.member.path, (span, span), True)
            x, y, bw, bh = _orient_face_box(self.member.bbox, raw_w or w, raw_h or h, orientation)
            sx, sy = picture.width / w, picture.height / h
            cx, cy = (x + bw / 2) * sx, (y + bh * .52) * sy
            # 人物页缩略图只截取脸部区域，不带入肩部/衣服，避免同组里
            # 出现“衣服和脸混在一起”的视觉干扰。
            half = max(bw * sx, bh * sy) * .68
            if not half > 1: half = picture.width / 2
            cx = min(max(cx, half), max(half, picture.width - half))
            cy = min(max(cy, half), max(half, picture.height - half))
            box = (round(cx - half), round(cy - half), round(cx + half), round(cy + half))
            thumb = picture.crop(box).resize((self.size, self.size), Image.Resampling.LANCZOS)
            pixels = thumb.tobytes()
            image = QImage(pixels, self.size, self.size, self.size * 4, QImage.Format.Format_RGBA8888).copy()
        except Exception:
            image = None
        self.ready.emit(self.serial, self.index, image)


class FaceBoxOverlay(QWidget):
    """Clickable face rectangles drawn over the large preview."""

    facePicked = Signal(int)
    faceDrawn = Signal(float, float, float, float)
    doubleClickedBlank = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.faces = []
        self.source_size = None
        self.image_mapping = None
        self.selected_face_id = None
        self._drag_start = None
        self._drag_rect = None
        self.setCursor(Qt.CursorShape.CrossCursor)

    def sync_geometry(self, rect=None):
        parent = self.parentWidget()
        if parent is not None:
            if rect is None:
                rect = parent.contentsRect() if hasattr(parent, "contentsRect") else parent.rect()
            self.setGeometry(rect)
        self.raise_()

    def set_image_mapping(self, map_width, map_height, origin_x, origin_y):
        """Set the exact full-source-to-widget transform used by the painted pixmap."""
        if map_width > 1 and map_height > 1:
            self.image_mapping = tuple(float(v) for v in (map_width, map_height, origin_x, origin_y))
            self.update()

    def clear_faces(self):
        self.faces = []
        self.source_size = None
        self.image_mapping = None
        self.selected_face_id = None
        self._drag_start = None
        self._drag_rect = None
        self.hide()
        self.update()

    def set_faces(self, faces, width, height):
        self.source_size = (max(1, int(width)), max(1, int(height))) if width and height else None
        normalized = []
        if self.source_size:
            sw, sh = self.source_size
            for face in faces or []:
                x, y, w, h = face.get("bbox", (0, 0, 0, 0))
                item = dict(face)
                item["norm"] = (
                    max(0.0, min(1.0, x / sw)),
                    max(0.0, min(1.0, y / sh)),
                    max(0.0, min(1.0, w / sw)),
                    max(0.0, min(1.0, h / sh)),
                )
                normalized.append(item)
        self.faces = normalized
        self.sync_geometry()
        self.setVisible(self.source_size is not None)
        self.update()

    def _image_layout(self):
        if self.image_mapping is not None:
            map_w, map_h, origin_x, origin_y = self.image_mapping
            return origin_x, origin_y, map_w, map_h, 0.0, 0.0
        width, height = max(1, self.width()), max(1, self.height())
        stage_w = min(width, int(height * 1.5))
        stage_h = min(height, int(width / 1.5))
        stage_x = (width - stage_w) // 2
        stage_y = (height - stage_h) // 2
        if not self.source_size:
            return stage_x, stage_y, stage_w, stage_h, 0.0, 0.0
        src_w, src_h = self.source_size
        fill = str(self.property("fitMode") or "fit") == "fill"
        if fill:
            scale = max(stage_w / src_w, stage_h / src_h)
            draw_w, draw_h = src_w * scale, src_h * scale
            crop_x = max(0.0, (draw_w - stage_w) / 2)
            crop_y = max(0.0, (draw_h - stage_h) / 2)
            draw_x, draw_y = float(stage_x), float(stage_y)
        else:
            scale = min(stage_w / src_w, stage_h / src_h)
            draw_w, draw_h = src_w * scale, src_h * scale
            crop_x = crop_y = 0.0
            # show_pix() centers the scaled pixmap in the whole preview canvas,
            # not at the origin of the 3:2 sizing stage.
            draw_x = (width - draw_w) / 2.0
            draw_y = (height - draw_h) / 2.0
        return draw_x, draw_y, draw_w, draw_h, crop_x, crop_y

    def face_rect(self, norm):
        sx, sy, draw_w, draw_h, crop_x, crop_y = self._image_layout()
        nx, ny, nw, nh = norm
        return QRectF(
            sx + nx * draw_w - crop_x,
            sy + ny * draw_h - crop_y,
            max(2.0, nw * draw_w),
            max(2.0, nh * draw_h),
        )

    def _rects(self):
        return [(face, self.face_rect(face["norm"])) for face in self.faces if "norm" in face]

    def face_at(self, pos):
        point = QPointF(pos)
        for face, rect in reversed(self._rects()):
            hit = rect.adjusted(-8, -8, 8, 8)
            if hit.contains(point):
                return int(face["face_id"])
        return None

    def normalized_rect(self, start, end):
        sx, sy, draw_w, draw_h, crop_x, crop_y = self._image_layout()
        if draw_w <= 1 or draw_h <= 1:
            return None

        def to_norm(point):
            px, py = point
            nx = (px - sx + crop_x) / draw_w
            ny = (py - sy + crop_y) / draw_h
            return max(0.0, min(1.0, nx)), max(0.0, min(1.0, ny))

        x1, y1 = to_norm(start)
        x2, y2 = to_norm(end)
        rect = (min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))
        if rect[2] < 0.012 or rect[3] < 0.012:
            return None
        return rect

    def paintEvent(self, event):
        if not self.faces and self._drag_rect is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        accent = QColor("#6f8cff")
        for face, rect in self._rects():
            selected = int(face.get("face_id", -1)) == self.selected_face_id
            color = QColor("#7cf0a8") if selected else accent
            fill = QColor(color)
            fill.setAlpha(34 if selected else 20)
            painter.setBrush(fill)
            pen = QPen(color, 3.0 if selected else 1.8)
            painter.setPen(pen)
            radius = min(12.0, rect.width() * 0.12)
            painter.drawRoundedRect(rect, radius, radius)
            name = (face.get("name") or "").strip()
            if not name:
                name = "点击命名" if selected else "未命名"
            font = self.font()
            font.setPointSize(max(8, font.pointSize() - 1))
            painter.setFont(font)
            metrics = painter.fontMetrics()
            text_w = metrics.horizontalAdvance(name) + 14
            text_h = metrics.height() + 5
            label_y = rect.top() - text_h - 4
            if label_y < 2:
                label_y = rect.top() + 4
            label_rect = QRectF(rect.left(), label_y, min(text_w, max(72.0, rect.width())), text_h)
            painter.setPen(Qt.PenStyle.NoPen)
            badge = QColor(12, 15, 23, 218)
            painter.setBrush(badge)
            painter.drawRoundedRect(label_rect, 7, 7)
            painter.setPen(QColor("#eef3ff") if selected else QColor(214, 222, 240, 220))
            painter.drawText(label_rect.adjusted(7, 2, -7, -2), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)
        if self._drag_rect is not None:
            pen = QPen(QColor("#7cf0a8"), 2.2, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            fill = QColor("#7cf0a8")
            fill.setAlpha(28)
            painter.setBrush(fill)
            painter.drawRoundedRect(self._drag_rect, 10, 10)
        painter.end()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._drag_start is not None:
            sx, sy, draw_w, draw_h, crop_x, crop_y = self._image_layout()
            end_x = max(sx - crop_x, min(sx - crop_x + draw_w, pos.x()))
            end_y = max(sy - crop_y, min(sy - crop_y + draw_h, pos.y()))
            self._drag_rect = QRectF(self._drag_start, QPointF(end_x, end_y)).normalized()
            self.update()
            event.accept()
            return
        self.setCursor(
            Qt.CursorShape.PointingHandCursor if self.face_at(pos.toPoint()) is not None
            else Qt.CursorShape.CrossCursor
        )
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            face_id = self.face_at(event.position().toPoint())
            if face_id is not None:
                self.selected_face_id = face_id
                self.update()
                self.facePicked.emit(face_id)
                event.accept()
                return
            self.selected_face_id = None
            self._drag_start = QPointF(event.position())
            self._drag_rect = QRectF(self._drag_start, self._drag_start)
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_start is not None:
            start = (self._drag_start.x(), self._drag_start.y())
            end = (event.position().x(), event.position().y())
            norm = self.normalized_rect(start, end)
            self._drag_start = None
            self._drag_rect = None
            self.update()
            if norm is not None:
                self.faceDrawn.emit(*norm)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.face_at(event.position().toPoint()) is None:
            self.doubleClickedBlank.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class PersonNavPopup(QFrame):
    chosen = Signal(str)
    openAll = Signal()

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("filterPopover")
        self.setFixedSize(264, 392)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        title = QLabel("人物分组")
        title.setObjectName("section")
        layout.addWidget(title)
        self.search = QLineEdit()
        self.search.setPlaceholderText("筛选已命名人物…")
        self.search.textChanged.connect(self._apply_filter)
        layout.addWidget(self.search)
        self.list = AnimatedList(scroll_step=86)
        self.list.setObjectName("personMenuList")
        self.list.itemClicked.connect(self._choose_item)
        layout.addWidget(self.list, 1)
        self.empty = QLabel("还没有命名分组。\n在大图中点击人脸即可命名并自动归组。")
        self.empty.setObjectName("muted")
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty)
        self.all_button = QPushButton("查看全部人脸分组")
        self.all_button.setObjectName("primary")
        self.all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.all_button.clicked.connect(self._open_all)
        layout.addWidget(self.all_button)
        self._groups = []

    def set_groups(self, groups):
        self._groups = list(groups or [])
        self._apply_filter(self.search.text())

    def _apply_filter(self, text):
        keyword = (text or "").strip().casefold()
        self.list.clear()
        visible = 0
        for group_id, name, photo_count in self._groups:
            if keyword and keyword not in str(name).casefold():
                continue
            item = QListWidgetItem(f"{name}    {photo_count} 张")
            item.setData(Qt.ItemDataRole.UserRole, str(name))
            self.list.addItem(item)
            visible += 1
        self.list.setVisible(visible > 0)
        self.empty.setVisible(visible == 0)
        self.empty.setText("没有匹配的人物分组。" if keyword else "还没有命名分组。\n在大图中点击人脸即可命名并自动归组。")

    def _choose_item(self, item):
        name = item.data(Qt.ItemDataRole.UserRole)
        if name:
            self.chosen.emit(str(name))
        self.hide()

    def _open_all(self):
        self.hide()
        self.openAll.emit()

    def show_beside(self, anchor):
        self.adjustSize()
        point = anchor.mapToGlobal(QPoint(anchor.width() + 8, 0))
        screen = self.screen().availableGeometry() if self.screen() else None
        x, y = point.x(), point.y()
        if screen is not None:
            x = max(screen.left() + 8, min(x, screen.right() - self.width() - 8))
            y = max(screen.top() + 8, min(y, screen.bottom() - self.height() - 8))
        self.move(x, y)
        self.show()
        self.search.setFocus()
        self.search.selectAll()


class PredictiveNameCombo(QComboBox):
    """Editable group picker whose dropdown predicts matches from typed text."""

    def __init__(self, groups=None, parent=None):
        super().__init__(parent)
        self.setObjectName("predictiveNameCombo")
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.lineEdit().setPlaceholderText("输入姓名，或选择已有分组…")
        self._entries = []
        self._completer = QCompleter(self)
        self._completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self._completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._completer.setModelSorting(QCompleter.ModelSorting.UnsortedModel)
        self._prediction_model = QStandardItemModel(self)
        self._completer.setModel(self._prediction_model)
        popup = self._completer.popup()
        if popup is not None:
            popup.setObjectName("predictivePopup")
        self.setCompleter(self._completer)
        self._completer.activated.connect(self._choose_completion)
        self.lineEdit().installEventFilter(self)
        self.lineEdit().textEdited.connect(
            self._on_text_edited, Qt.ConnectionType.QueuedConnection
        )
        self.set_groups(groups or [])

    def eventFilter(self, obj, event):
        if obj is self.lineEdit() and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                if self.popup_visible():
                    self._move_prediction(1 if key == Qt.Key.Key_Down else -1)
                    return True
                if key == Qt.Key.Key_Down:
                    self.showPopup()
                    return True
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.popup_visible():
                selected = self._selected_prediction()
                if selected:
                    self._choose_completion(selected)
                    return True
                self.hide_predictions()
            elif key == Qt.Key.Key_Escape and self.popup_visible():
                self.hide_predictions()
                return True
        return super().eventFilter(obj, event)

    def set_groups(self, groups):
        entries = []
        seen = set()
        for entry in groups or []:
            if isinstance(entry, (tuple, list)):
                name = str(entry[0] if entry else "").strip()
                try:
                    count = int(entry[1]) if len(entry) > 1 and entry[1] is not None else 0
                except (TypeError, ValueError):
                    count = 0
            else:
                name, count = str(entry or "").strip(), 0
            if not name:
                continue
            key = normalize_person_name(name).casefold()
            if key in seen:
                continue
            seen.add(key)
            entries.append((name, count))
        self._entries = entries
        self.clear()
        self.addItems([name for name, _count in entries])
        self.setCurrentIndex(-1)
        self.setEditText("")
        self._refresh_predictions("", show=False)

    def prediction_matches(self, text):
        query = normalize_person_name(text).casefold()
        ranked = []
        for index, (name, _count) in enumerate(self._entries):
            key = normalize_person_name(name).casefold()
            if not query:
                rank = 0
            elif key == query:
                rank = 0
            elif key.startswith(query):
                rank = 1
            elif query in key:
                rank = 2
            else:
                continue
            ranked.append((rank, index, name))
        ranked.sort(key=lambda item: (item[0], item[1]))
        return [name for _rank, _index, name in ranked]

    def visible_predictions(self):
        model = self._completer.completionModel()
        result = []
        for row in range(model.rowCount()):
            value = model.index(row, 0).data()
            if value:
                result.append(str(value))
        return result

    def popup_visible(self):
        popup = self._completer.popup()
        return bool(popup is not None and popup.isVisible())

    def hide_predictions(self):
        popup = self._completer.popup()
        if popup is not None:
            popup.hide()

    def _selected_prediction(self):
        popup = self._completer.popup()
        if popup is None:
            return ""
        index = popup.currentIndex()
        if not index.isValid():
            return ""
        value = index.data()
        return str(value) if value else ""

    def _move_prediction(self, delta):
        model = self._completer.completionModel()
        count = model.rowCount()
        if count <= 0:
            return
        popup = self._completer.popup()
        current = popup.currentIndex()
        if current.isValid():
            row = current.row()
        else:
            row = 0 if delta > 0 else count - 1
        row = max(0, min(count - 1, row + delta if current.isValid() else row))
        popup.setCurrentIndex(model.index(row, 0))

    def _refresh_predictions(self, text, show=False, show_when_empty=False):
        matches = self.prediction_matches(text)
        self._prediction_model.clear()
        for name in matches:
            self._prediction_model.appendRow(QStandardItem(name))
        self._completer.setCompletionPrefix("")
        if show:
            if matches and (show_when_empty or normalize_person_name(text)):
                self._completer.complete()
            else:
                self.hide_predictions()
        return matches

    def _on_text_edited(self, text):
        self._refresh_predictions(text, show=True, show_when_empty=False)

    def _choose_completion(self, value):
        name = str(value or "").strip()
        if not name:
            return
        index = self.findText(name)
        if index >= 0:
            self.setCurrentIndex(index)
        else:
            self.setEditText(name)
        self.hide_predictions()
        self.lineEdit().setFocus()
        self.lineEdit().setCursorPosition(len(self.lineEdit().text()))

    def showPopup(self):
        self._refresh_predictions(self.currentText().strip(), show=True, show_when_empty=True)

    def hidePopup(self):
        self.hide_predictions()
        super().hidePopup()


class FaceNameDialog(QDialog):
    """Name a face with a predictive dropdown of existing groups in this root."""

    def __init__(self, parent=None, groups=None, current_name=""):
        super().__init__(parent)
        self.setWindowTitle("命名人物")
        self.setModal(True)
        self.setMinimumWidth(400)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(10)
        self.prompt = QLabel("输入姓名，或从下拉选择已有分组；留空并确定可删除该人脸框：")
        self.prompt.setWordWrap(True)
        layout.addWidget(self.prompt)
        self.combo = PredictiveNameCombo(groups, self)
        layout.addWidget(self.combo)
        self.hint = QLabel()
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        ok_button.setText("确定")
        ok_button.setObjectName("primary")
        cancel_button.setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.combo.lineEdit().textChanged.connect(self._update_hint)
        current_name = str(current_name or "").strip()
        if current_name:
            self.combo.setEditText(current_name)
            self.combo.lineEdit().selectAll()
        self._update_hint()

    @classmethod
    def get_name(cls, parent=None, groups=None, current_name=""):
        dialog = cls(parent, groups, current_name)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return dialog.name(), True
        return "", False

    def name(self):
        return self.combo.currentText().strip()

    def _update_hint(self, *_args):
        text = self.combo.currentText().strip()
        if not text:
            self.hint.setText("留空并确定将删除该人脸框（不改动原图和评分）。")
            return
        query = normalize_person_name(text).casefold()
        matches = self.combo.prediction_matches(text)
        exact = next(
            (
                name for name in matches
                if normalize_person_name(name).casefold() == query
            ),
            None,
        )
        if exact:
            self.hint.setText(f'将加入已有分组「{exact}」。')
        elif matches:
            self.hint.setText(
                f'匹配到 {len(matches)} 个已有分组，可从下拉选择；直接确定将新建「{text}」。'
            )
        else:
            self.hint.setText(f'没有匹配的已有分组，确定后将新建「{text}」。')

    def done(self, result):
        self.combo.hide_predictions()
        super().done(result)


def read_image_orientation_size(path):
    """Return EXIF orientation, stored pixel size, and oriented display size."""
    orientation, raw_w, raw_h = 1, 0, 0
    try:
        from PIL import Image
        with Image.open(path) as source:
            orientation = int(source.getexif().get(274, 1) or 1)
            raw_w, raw_h = source.size
    except Exception:
        return 1, 0, 0, 0, 0
    display_w, display_h = (raw_h, raw_w) if orientation in (5, 6, 7, 8) else (raw_w, raw_h)
    return orientation, raw_w, raw_h, display_w, display_h


def _orient_face_box(box, width, height, orientation):
    """Map raw detector coordinates through the EXIF transform used by decode_pixels."""
    return orient_face_box(box, width, height, orientation)


def _oriented_photo_boxes(library, key, source_path, fallback=None):
    """Read this photo's boxes and map them into EXIF-oriented display pixels."""
    fallback = fallback or {}
    orientation, raw_w, raw_h, width, height = read_image_orientation_size(source_path)
    if width <= 1 or height <= 1:
        orientation = int(fallback.get("orientation") or 1)
        width = int(fallback.get("width") or 0)
        height = int(fallback.get("height") or 0)
        raw_w = int(fallback.get("raw_width") or width)
        raw_h = int(fallback.get("raw_height") or height)
    boxes = library.photo_face_boxes(key)
    if orientation not in (0, 1) and raw_w > 0 and raw_h > 0:
        boxes = [
            dict(box, bbox=_orient_face_box(box["bbox"], raw_w, raw_h, orientation))
            for box in boxes
        ]
    return boxes, orientation or 1, raw_w or width, raw_h or height, width, height


class FaceLibraryWorker(QThread):
    done = Signal(str, object)
    failed = Signal(str, str)

    def __init__(self, root, action, payload=None, library_settings=None):
        super().__init__()
        self.root = Path(root)
        self.action = action
        self.payload = payload or {}
        self.library_settings = dict(library_settings or {})

    def run(self):
        try:
            import face_groups
            from face_groups import FaceLibrary, FaceEngine
            if self.action == "groups" and not FaceLibrary.database_exists(self.root):
                self.done.emit(self.action, {"groups": [], "names": {}})
                return
            with FaceLibrary(self.root, **self.library_settings) as library:
                if self.action == "groups":
                    self.done.emit(self.action, {
                        "groups": library.named_groups(),
                        "names": library.named_path_map(),
                    })
                    return
                if self.action == "detect":
                    requested_path = Path(self.payload["path"])
                    source_path = Path(self.payload.get("image_path") or face_groups.face_detection_source(requested_path))
                    key = FaceLibrary.relative_key(self.root, source_path)
                    boxes = library.photo_face_boxes(key)
                    if not boxes or library.photo_model(key) != face_groups.FACE_MODEL_ID:
                        detector, recognizer = face_model_paths()
                        engine = FaceEngine(detector, recognizer).load()
                        detections = engine.detect(source_path)
                        boxes = library.ensure_photo_faces(
                            key, source_path, detections,
                            model_id=engine.model_id, engine=engine,
                        )
                    orientation, raw_width, raw_height, width, height = read_image_orientation_size(source_path)
                    if raw_width and raw_height and orientation:
                        oriented_boxes = []
                        for face in boxes:
                            item = dict(face)
                            item["bbox"] = _orient_face_box(
                                face["bbox"], raw_width, raw_height, orientation
                            )
                            oriented_boxes.append(item)
                        boxes = oriented_boxes
                    self.done.emit(self.action, {
                        "path": str(requested_path),
                        "source_path": str(source_path),
                        "key": key,
                        "faces": boxes,
                        "width": width,
                        "height": height,
                        "raw_width": raw_width or width,
                        "raw_height": raw_height or height,
                        "orientation": orientation or 1,
                        "names": library.named_path_map(),
                    })
                    return
                if self.action == "manual":
                    source_path = str(self.payload["source_path"])
                    box = self.payload["box"]
                    feature, clothing, brightness = (), (), None
                    try:
                        detector, recognizer = face_model_paths()
                        engine = FaceEngine(detector, recognizer).load()
                        values = engine.embed_box(source_path, box)
                        feature, clothing = values[:2]
                        brightness = float(values[2]) if len(values) > 2 else None
                        model_id = getattr(engine, "model_id", None)
                        if not isinstance(model_id, str):
                            model_id = face_groups.FACE_MODEL_ID
                    except Exception:
                        # A hand-drawn box remains usable even if the model is
                        # temporarily unavailable; it just cannot match yet.
                        feature, clothing, brightness, model_id = (), (), None, None
                    face_id = library.add_manual_face(
                        str(self.payload["key"]),
                        source_path,
                        box,
                        feature=feature,
                        clothing=clothing,
                        model=model_id,
                        brightness=brightness,
                    )
                    label_result = None
                    manual_name = str(self.payload.get("name") or "").strip()
                    if manual_name:
                        label_result = library.label_face_and_match(face_id, manual_name)
                    raw_width = int(self.payload.get("raw_width") or 0)
                    raw_height = int(self.payload.get("raw_height") or 0)
                    orientation = int(self.payload.get("orientation") or 1)
                    boxes = library.photo_face_boxes(str(self.payload["key"]))
                    if orientation not in (0, 1) and raw_width > 0 and raw_height > 0:
                        boxes = [
                            dict(
                                box,
                                bbox=_orient_face_box(
                                    box["bbox"], raw_width, raw_height, orientation
                                ),
                            )
                            for box in boxes
                        ]
                    result = {
                        "path": str(self.payload.get("path") or self.payload["source_path"]),
                        "source_path": str(self.payload["source_path"]),
                        "key": str(self.payload["key"]),
                        "face_id": face_id,
                        "faces": boxes,
                        "width": int(self.payload.get("width") or 0),
                        "height": int(self.payload.get("height") or 0),
                        "raw_width": int(self.payload.get("raw_width") or 0),
                        "raw_height": int(self.payload.get("raw_height") or 0),
                        "orientation": int(self.payload.get("orientation") or 1),
                        "names": library.named_path_map(),
                    }
                    if label_result:
                        result.update(label_result)
                        result["groups"] = library.named_groups()
                    self.done.emit("manual", result)
                    return
                if self.action == "label":
                    result = library.label_face_and_match(
                        int(self.payload["face_id"]), str(self.payload.get("name", ""))
                    )
                    result["names"] = library.named_path_map()
                    result["groups"] = library.named_groups()
                    self.done.emit(self.action, result)
                    return
                if self.action == "delete":
                    face_id = int(self.payload["face_id"])
                    deleted = library.delete_face(face_id)
                    key = str(deleted["key"])
                    source_path = Path(self.payload.get("source_path") or (self.root / key))
                    boxes, orientation, raw_width, raw_height, width, height = _oriented_photo_boxes(
                        library, key, source_path, self.payload
                    )
                    self.done.emit("delete", {
                        "path": str(self.payload.get("path") or source_path),
                        "source_path": str(source_path),
                        "key": key,
                        "deleted_face_id": face_id,
                        "faces": boxes,
                        "width": width,
                        "height": height,
                        "raw_width": raw_width,
                        "raw_height": raw_height,
                        "orientation": orientation,
                        "names": library.named_path_map(),
                        "groups": library.named_groups(),
                    })
                    return
        except Exception as exc:
            self.failed.emit(self.action, str(exc))


def bundled_resource_path(*parts):
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return base.joinpath(*parts)


def face_model_paths():
    names = ("det_10g.onnx", "w600k_r50.onnx")
    custom = os.environ.get("LOCALFRAME_MODEL_DIR")
    if custom:
        external = Path(custom).expanduser()
        for folder in (external, external / "buffalo_l"):
            external_models = tuple(folder / name for name in names)
            if all(path.is_file() for path in external_models):
                return external_models
    return tuple(bundled_resource_path("models", name) for name in names)


def app_icon():
    for filename in ("localframe.ico", "localframe.png"):
        path = bundled_resource_path("assets", filename)
        if path.is_file():
            icon = QIcon(str(path))
            if not icon.isNull():
                return icon
    return QIcon()


class PeopleWorker(QThread):
    progress = Signal(int, int)

    def __init__(self, root, generation, action, args, selected):
        super().__init__()
        self.root, self.generation = root, generation
        self.action, self.args, self.selected = action, args, selected
        self.snapshot = None
        self.message = ""
        self.organize_report = None
        self.moved_face_ids = set()
        self.face_settings = {}

    def run(self):
        try:
            from face_groups import FaceEngine, FaceLibrary
            if self.action == "organize":
                plan, face_db_path, catalog_db_path = self.args[:3]
                backup_dir = self.args[3] if len(self.args) > 3 else None
                self.organize_report = apply_folder_plan(
                    plan,
                    face_db_path=face_db_path,
                    catalog_db_path=catalog_db_path,
                    backup_dir=backup_dir,
                    progress=lambda done, total: self.progress.emit(done, total),
                )
                moved = len(self.organize_report.get("moved_cards", []))
                failed = len(self.organize_report.get("failures", []))
                self.message = f"已移动 {moved} 组照片到人物文件夹。"
                if failed:
                    self.message += f" {failed} 组失败并已回滚，请查看报告。"
            with FaceLibrary(self.root, **self.face_settings) as lib:
                if self.action == "organize":
                    pass
                elif self.action in ("scan", "rescan"):
                    from archive_core import PREVIEW_EXTENSIONS
                    cards, = self.args
                    formats = PREVIEW_EXTENSIONS | {".jxl"}
                    paths = [f.path for c in cards for f in c.files if f.path.suffix.lower() in formats]
                    if self.isInterruptionRequested(): return
                    try:
                        engine = FaceEngine(*face_model_paths())
                        engine.load()
                        preserve_locked = self.action == "rescan"
                        if preserve_locked:
                            if self.isInterruptionRequested(): return
                            lib.reset()
                        from time import monotonic
                        last = 0.0
                        def progress(done, total):
                            nonlocal last
                            now = monotonic()
                            if done == total or now - last >= .1:
                                self.progress.emit(done,total); last = now
                        report = lib.scan(
                            paths, engine, cancel=self.isInterruptionRequested,
                            progress=progress, preserve_locked=preserve_locked,
                        )
                        prefix = "重新扫描完成" if self.action == "rescan" else "扫描完成"
                        if report.cancelled: self.message = "已取消扫描，已完成的结果已保留。"
                        else:
                            self.message = f"{prefix}：新处理 {report.scanned}，已索引 {report.skipped}，读取失败 {len(report.errors)}。"
                            if not self.isInterruptionRequested():
                                try:
                                    # 旧库里已有人脸补算衣服特征，再把同一人被拆出的碎片组合并。
                                    filled = lib.backfill_clothing(
                                        cancel=self.isInterruptionRequested, progress=progress,
                                        exclude_locked=preserve_locked,
                                    )
                                    merged = 0 if self.isInterruptionRequested() else lib.coalesce(
                                        preserve_locked=preserve_locked
                                    )
                                    if filled: self.message += f" 补充衣服特征 {filled} 张人脸。"
                                    if merged: self.message += f" 已合并同一人的重复分组 {merged} 组。"
                                except Exception as exc:
                                    self.message += f"（衣服辅助/自动合并未完成：{exc}）"
                    except Exception as exc:
                        self.message = f"离线人脸扫描不可用：{exc}"
                elif self.action == "rename":
                    lib.rename(*self.args)
                elif self.action == "lock":
                    lib.set_locked(*self.args)
                elif self.action == "lock_all":
                    locked = bool(self.args[0]) if self.args else True
                    count = lib.set_all_locked(locked)
                    self.message = (
                        f"已锁定全部 {count} 个人物组，重新扫描时会跳过组内照片。"
                        if locked else f"已解锁全部 {count} 个人物组。"
                    )
                elif self.action == "merge":
                    lib.merge(*self.args); self.selected = self.args[1]
                elif self.action == "move":
                    moved_ids, target_id, _source_id = self.args
                    moved_count = lib.move_faces(*self.args)
                    target_name = lib.db.execute(
                        "SELECT name FROM people WHERE id=?", (target_id,)
                    ).fetchone()[0]
                    self.moved_face_ids = set(moved_ids)
                    self.selected = target_id
                    self.message = f"已将 {moved_count} 张人脸移入「{target_name}」；原文件未移动。"
                elif self.action == "delete":
                    deleted_count = lib.delete_group(*self.args)
                    self.selected = None
                    self.message = f"已删除该人物分组及其 {deleted_count} 条人脸索引；原照片和评分未删除。"
                elif self.action == "delete_all":
                    removed = lib.delete_all_groups()
                    self.selected = None
                    kept = len(lib.groups())
                    self.message = (
                        f"已删除全部未锁定人物组：清除 {removed['groups']} 组及 {removed['faces']} 条人脸框"
                        f"{f'，已锁定的 {kept} 个组保持不变' if kept else ''}；"
                        "原照片和评分未删除。需要重新识别时请点“重新扫描”。"
                    )
                elif self.action == "split":
                    self.selected = lib.split(*self.args)
                if not self.isInterruptionRequested():
                    try:
                        lib.backfill_brightness(cancel=self.isInterruptionRequested)
                    except Exception:
                        pass
                groups = lib.groups()
                if not any(g.id == self.selected for g in groups):
                    self.selected = groups[0].id if groups else None
                members = lib.members(self.selected) if self.selected is not None else []
                self.snapshot = groups, self.selected, members, lib.group_covers()
        except Exception as exc:
            self.message = f"人物库不可用：{exc}"


def rounded_thumbnail(source, size, radius=14):
    """Square center-cropped thumbnail with rounded corners."""
    if isinstance(source, QPixmap):
        pixmap = source
    else:
        pixmap = QPixmap.fromImage(source) if source is not None else QPixmap()
    size = int(size)
    if pixmap.isNull() or size <= 0:
        return QPixmap()
    scaled = pixmap.scaled(
        size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    left = max(0, (scaled.width() - size) // 2)
    top = max(0, (scaled.height() - size) // 2)
    cropped = scaled.copy(left, top, size, size)
    output = QPixmap(size, size)
    output.fill(Qt.GlobalColor.transparent)
    painter = QPainter(output)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), float(radius), float(radius))
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    return output


class PersonGroupRow(QWidget):
    selected = Signal(int)
    lockToggled = Signal(int, bool)
    THUMB_SIZE = 72

    def __init__(self, group_id, text, locked, parent=None, *, display_name=None):
        super().__init__(parent)
        self.group_id = int(group_id)
        self.setObjectName("personGroupCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 6)
        layout.setSpacing(3)
        self.thumb = QLabel()
        self.thumb.setObjectName("groupCardThumb")
        self.thumb.setFixedSize(self.THUMB_SIZE, self.THUMB_SIZE)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setPixmap(self._placeholder_pixmap())
        layout.addWidget(self.thumb, 0, Qt.AlignmentFlag.AlignHCenter)
        self.label = ElidedLabel(str(display_name if display_name is not None else text))
        self.label.setObjectName("groupCardName")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setMinimumWidth(0)
        self.label.setFixedHeight(20)
        layout.addWidget(self.label)
        self.lock_button = QPushButton("已锁" if locked else "锁定")
        self.lock_button.setObjectName("quiet")
        self.lock_button.setCheckable(True)
        self.lock_button.setChecked(bool(locked))
        self.lock_button.setFixedHeight(28)
        self.lock_button.setFixedWidth(64)
        self.lock_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lock_button.setStyleSheet(
            "QPushButton#quiet {"
            "padding: 0px 4px;"
            "margin: 0px;"
            "min-height: 0px;"
            "max-height: 28px;"
            "height: 28px;"
            "font-size: 12px;"
            "}"
        )
        self.lock_button.setToolTip(
            "锁定后，该组照片不会在重新扫描时被自动识别或改写；再次点击解锁。"
            if locked else "锁定该组，重新扫描时跳过组内照片。"
        )
        self.lock_button.toggled.connect(self._emit_lock)
        layout.addWidget(self.lock_button, 0, Qt.AlignmentFlag.AlignHCenter)

    def _placeholder_pixmap(self):
        pixmap = QPixmap(self.THUMB_SIZE, self.THUMB_SIZE)
        pixmap.fill(QColor("#2b2e33"))
        return rounded_thumbnail(pixmap, self.THUMB_SIZE, 14)

    def set_thumbnail(self, source):
        pixmap = rounded_thumbnail(source, self.THUMB_SIZE, 14)
        if not pixmap.isNull():
            self.thumb.setPixmap(pixmap)

    def _emit_lock(self, checked):
        self.lock_button.setText("已锁" if checked else "锁定")
        self.lockToggled.emit(self.group_id, bool(checked))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self.group_id)
            event.accept()
            return
        super().mousePressEvent(event)


class PeopleView(GlassFrame):
    """The card catalog is never repurposed as a face-group model."""
    role = Qt.ItemDataRole.UserRole
    THUMB_SIZE = 112
    GROUP_COVER_SIZE = 72
    GROUP_CARD_HEIGHT = 144

    def __init__(self, host):
        super().__init__(); self.host = host; self.setObjectName("panel")
        self.root, self.cards, self.generation = None, (), 0
        self.worker = None; self.scan_pending = False
        self.fill_snapshot = None; self.fill_timer = QTimer(self, singleShot=True)
        self.group_records = []; self.pending_selected_face_ids = set()
        self.group_cards = {}; self.cover_images = {}; self.cover_signatures = {}
        self.cover_queue = []; self.cover_worker = None; self.cover_serial = 0
        self.fill_timer.timeout.connect(self._fill_step)
        box = QVBoxLayout(self); box.setContentsMargins(16,16,16,16); box.setSpacing(10)
        title_row = QHBoxLayout(); title_row.setContentsMargins(0, 0, 0, 0); title_row.setSpacing(8)
        self.title = QLabel("人物"); self.title.setObjectName("title"); title_row.addWidget(self.title)
        self.title_help_button = make_help_button(host, "people", self); title_row.addWidget(self.title_help_button)
        title_row.addStretch(); box.addLayout(title_row)
        hint = QLabel("按人脸查看照片；分组不会改动原片或手动人物标签。"); hint.setObjectName("muted"); box.addWidget(hint)
        actions = QHBoxLayout(); actions.setSpacing(8); box.addLayout(actions)
        self.toggle = QCheckBox("启用本地人物分组"); actions.addWidget(self.toggle)
        self.toggle.setChecked(host.prefs.value("facesEnabled", False, type=bool))
        self.toggle.toggled.connect(self.toggled); actions.addStretch()
        self.scan_button = QPushButton("扫描人物")
        self.scan_button.setToolTip("扫描当前根目录照片里的人脸；扫描中可点击取消。")
        self.scan_button.clicked.connect(self.scan_or_cancel)
        self.rescan_button = QPushButton("重新扫描")
        self.rescan_button.setToolTip("清空未锁定组上次扫描留下的人脸框、分组和跳过标记后重新识别；已锁定的人物组原样保留。不删除原照片、评分或边车文件。")
        self.rescan_button.clicked.connect(self.rescan_people)
        self.lock_all_button = QPushButton("一键锁定")
        self.lock_all_button.setToolTip("锁定全部人物组；锁定后重新扫描会保留锁定的组并跳过组内照片，再次点击可一键解锁。")
        self.lock_all_button.clicked.connect(self.set_all_groups_locked)
        self.delete_all_button = QPushButton("一键清除")
        self.delete_all_button.setToolTip("一键清除当前根目录下所有未锁定的人物组和人脸框索引；已锁定的组会保留，不删除原照片、评分或边车文件。")
        self.delete_all_button.clicked.connect(self.delete_all_groups)
        self.status = QLabel(); self.status.setWordWrap(True); self.status.setObjectName("muted"); box.addWidget(self.status)
        self.bar = QProgressBar(); box.addWidget(self.bar); self.bar.hide()

        columns = QSplitter(Qt.Orientation.Horizontal); columns.setChildrenCollapsible(False); columns.setHandleWidth(10)
        group_panel = QFrame(); group_panel.setObjectName("subpanel"); group_panel.setMinimumWidth(216); group_panel.setMaximumWidth(340)
        group_layout = QVBoxLayout(group_panel); group_layout.setContentsMargins(10,10,10,10); group_layout.setSpacing(10)
        group_head = QHBoxLayout(); group_head.setContentsMargins(2,0,2,0)
        group_title = QLabel("人物组"); group_title.setObjectName("section"); group_head.addWidget(group_title); group_head.addStretch()
        self.group_count = QLabel("0"); self.group_count.setObjectName("muted"); group_head.addWidget(self.group_count)
        group_layout.addLayout(group_head)
        group_tools = QGridLayout(); group_tools.setContentsMargins(0,0,0,0)
        group_tools.setHorizontalSpacing(4); group_tools.setVerticalSpacing(4)
        for index, button in enumerate((self.scan_button, self.rescan_button,
                                        self.lock_all_button, self.delete_all_button)):
            primary = button is self.scan_button
            selector = "primaryCompact" if primary else "quiet"
            button.setObjectName(selector)
            button.setFixedHeight(26)
            button.setMinimumWidth(56)
            button.setStyleSheet(
                f"QPushButton#{selector} {{padding: 0px 2px; margin: 0px; "
                "min-height: 24px; max-height: 24px; height: 24px; font-size: 12px;}"
            )
            group_tools.addWidget(button, index // 2, index % 2)
        group_tools.setColumnStretch(0, 1); group_tools.setColumnStretch(1, 1)
        group_layout.addLayout(group_tools)
        self.groups = AnimatedSlidingList(scroll_step=96)
        self.groups.setObjectName("groupList")
        self.groups.setViewMode(QListWidget.ViewMode.IconMode)
        self.groups.setFlow(QListWidget.Flow.LeftToRight)
        self.groups.setWrapping(True)
        self.groups.setMovement(QListWidget.Movement.Static)
        self.groups.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.groups.setUniformItemSizes(True)
        self.groups.setSpacing(0)
        self.groups.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.groups.setGridSize(QSize(108, self.GROUP_CARD_HEIGHT))
        self.groups.currentIndexChanged.connect(self.group_changed)
        group_layout.addWidget(self.groups, 1)
        columns.addWidget(group_panel)

        member_panel = QFrame(); member_panel.setObjectName("subpanel"); self.member_panel=member_panel
        member_layout = QVBoxLayout(member_panel); member_layout.setContentsMargins(10,10,10,10); member_layout.setSpacing(8)
        member_hint = QLabel("单击缩略图在当前页预览；双击直接进入对应大图。"); member_hint.setObjectName("muted")
        member_layout.addWidget(member_hint)
        self.members = QListWidget(); self.members.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection); member_layout.addWidget(self.members, 1)
        self.members.itemClicked.connect(self.preview_member)
        self.members.itemDoubleClicked.connect(self.open_member)
        self.members.setViewMode(QListWidget.ViewMode.IconMode)
        self.members.setFlow(QListWidget.Flow.LeftToRight)
        self.members.setMovement(QListWidget.Movement.Static)
        self.members.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.members.setWrapping(True); self.members.setWordWrap(True)
        self.members.setIconSize(QSize(self.THUMB_SIZE, self.THUMB_SIZE))
        self.members.setGridSize(QSize(self.THUMB_SIZE + 24, self.THUMB_SIZE + 46))
        self.members.setUniformItemSizes(True); self.members.setLayoutMode(QListWidget.LayoutMode.Batched)
        self.members.setBatchSize(CATALOG_BATCH)
        self.thumb_serial = 0; self.thumb_queue = []; self.thumb_worker = None; self.thumb_placeholder = None
        self.preview_overlay=QFrame(member_panel); self.preview_overlay.setObjectName('peoplePreviewOverlay')
        overlay_layout=QVBoxLayout(self.preview_overlay); overlay_layout.setContentsMargins(14,12,14,14); overlay_layout.setSpacing(8)
        overlay_head=QHBoxLayout(); overlay_head.setContentsMargins(0,0,0,0)
        self.preview_caption=QLabel('人物照片预览'); self.preview_caption.setObjectName('section'); overlay_head.addWidget(self.preview_caption); overlay_head.addStretch()
        self.preview_close=QPushButton('关闭预览'); self.preview_close.setObjectName('quiet'); self.preview_close.clicked.connect(self.preview_overlay.hide); overlay_head.addWidget(self.preview_close)
        overlay_layout.addLayout(overlay_head)
        self.photo = QLabel(); self.photo.setAlignment(Qt.AlignmentFlag.AlignCenter); self.photo.setMinimumHeight(260); overlay_layout.addWidget(self.photo,1)
        self.preview_jump=QPushButton('进入大图工作台'); self.preview_jump.setObjectName('primary'); self.preview_jump.clicked.connect(lambda:self.open_member()); overlay_layout.addWidget(self.preview_jump)
        self.preview_overlay.installEventFilter(self)
        self.photo.installEventFilter(self)
        self.preview_overlay.hide(); member_panel.installEventFilter(self)
        self.preview_worker = None; self.preview_target = None; self.preview_pixmap = None
        columns.addWidget(member_panel)
        columns.setStretchFactor(0, 0); columns.setStretchFactor(1, 1); columns.setSizes([250, 760])
        box.addWidget(columns, 1)

        row = QHBoxLayout(); row.setSpacing(8); box.addLayout(row)
        self.rename = QPushButton("命名…")
        self.rename.setObjectName("primary")
        self.move_selected = QPushButton("移动到…")
        self.split = QPushButton("拆出所选人脸…")
        self.delete_group = QPushButton("删除分组")
        self.organize_folders = QPushButton("按人物归档到文件夹…")
        self.organize_folders.setObjectName("primary")
        for button, callback in (
            (self.rename,self.rename_group),
            (self.move_selected,self.move_selected_to_named_group),
            (self.split,self.split_faces),
            (self.delete_group,self.delete_current_group),
            (self.organize_folders,self.organize_to_disk_folders),
        ):
            row.addWidget(button); button.clicked.connect(callback)
        row.addStretch(); self.members.itemSelectionChanged.connect(self.controls)
        self.set_source(None, ())

    def eventFilter(self, obj, event):
        if obj in (getattr(self, "preview_overlay", None), getattr(self, "photo", None)):
            if event.type() == QEvent.Type.MouseButtonDblClick:
                self.open_member()
                event.accept()
                return True
        if obj is getattr(self, "member_panel", None):
            if event.type() == event.Type.Resize:
                self.preview_overlay.setGeometry(self.member_panel.rect())
                self._scale_preview()
        return super().eventFilter(obj, event)

    def _scale_preview(self):
        if self.preview_pixmap is not None and not self.preview_pixmap.isNull():
            target = self.photo.contentsRect().size()
            if target.width() > 1 and target.height() > 1:
                self.photo.setPixmap(self.preview_pixmap.scaled(
                    target, Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation))

    def controls(self):
        idle = self.worker is None and self.fill_snapshot is None
        ready = bool(self.root and self.toggle.isChecked())
        has_group = ready and idle and self.groups.currentIndex() >= 0
        selected_members = self.members.selectedItems()
        named_targets = self.named_target_groups() if has_group and selected_members else []
        has_named_groups = any((g.name or "").strip() for g in self.group_records)
        self.rename.setEnabled(has_group)
        self.move_selected.setEnabled(bool(named_targets))
        self.split.setEnabled(has_group and bool(selected_members))
        self.delete_group.setEnabled(has_group)
        self.organize_folders.setEnabled(ready and idle and has_named_groups)
        self.organize_folders.setToolTip(
            "选择目标文件夹，把所有已命名分组的照片连同 RAW/JPG/XMP 移到其中的同名文件夹"
            if has_named_groups else "先给至少一个人物分组命名"
        )
        if not selected_members:
            move_hint = "先在右侧选择要移动的人脸"
        elif not named_targets:
            move_hint = "还没有其他已命名分组；请先命名目标分组"
        else:
            move_hint = "把选中的人脸移动到指定的已命名分组；不会移动磁盘原文件"
        self.move_selected.setToolTip(move_hint)
        self.split.setToolTip("把选中的人脸拆成一个新分组")
        self.delete_group.setToolTip("删除当前人物组和本机人脸索引；不会删除原照片或评分")
        self.groups.setEnabled(has_group); self.members.setEnabled(has_group)
        all_locked = bool(self.group_records) and all(getattr(g, "locked", False) for g in self.group_records)
        self.lock_all_button.setText("一键解锁" if all_locked else "一键锁定")
        self.lock_all_button.setEnabled(ready and idle and bool(self.group_records))
        scanning = self.worker is not None and self.worker.action in ("scan", "rescan")
        self.scan_button.setText("取消人物扫描" if scanning else "扫描人物")
        self.scan_button.setEnabled(ready and (idle or scanning)); self.bar.setVisible(scanning and ready)
        self.rescan_button.setText("取消重新扫描" if scanning else "重新扫描")
        self.rescan_button.setEnabled(ready and (idle or scanning))
        self.delete_all_button.setEnabled(ready and idle and bool(self.group_records))

    def set_source(self, root, cards):
        self.fill_timer.stop(); self.fill_snapshot = None
        self.generation += 1; self.root, self.cards = root, cards
        self.group_records = []; self.pending_selected_face_ids = set()
        self.preview_target = None; self.preview_pixmap = None; self.photo.clear(); self.preview_overlay.hide()
        self.reset_thumbs()
        self.reset_group_covers(clear_cache=True)
        self.groups.blockSignals(True); self.groups.clear(); self.groups.blockSignals(False); self.members.clear(); self.group_count.setText("0")
        if self.worker: self.worker.requestInterruption()
        self.scan_pending = bool(root and self.toggle.isChecked())
        self.status.setText("等待素材扫描完成。" if self.toggle.isChecked() else "未启用。启用后只在本机扫描；关闭不会删除已有分组。")
        self.pump()

    def toggled(self, enabled):
        self.host.prefs.setValue("facesEnabled", enabled); self.host.prefs.sync()
        self.set_source(self.root, self.cards)
        if not enabled: self.status.setText("已暂停。人物分组保留在素材目录内。")

    def pump(self):
        if self.scan_pending and self.worker is None and not getattr(self.host,"closing",False):
            self.scan_pending = False; self.start("scan", self.cards)
        self.controls()

    def scan_or_cancel(self):
        if self.worker:
            self.worker.requestInterruption(); self.status.setText("正在取消，已处理的照片将保留…")
        else: self.start("scan", self.cards)

    def start(self, action, *args):
        if self.worker or self.fill_snapshot is not None or not self.root or getattr(self.host,"closing",False): return
        if action not in ("reload", "organize") and not self.toggle.isChecked(): return
        w = PeopleWorker(self.root, self.generation, action, args, self.groups.currentData())
        w.face_settings = self.host.face_library_settings() if hasattr(self.host, "face_library_settings") else {}
        self.worker = w; self.host.workers.append(w)
        if action in ("scan", "rescan"):
            self.bar.setRange(0,0)
            self.status.setText("正在载入本地模型并扫描…" if action == "scan" else "正在清空未锁定组标记并重新识别（已锁定组保留）…")
        elif action == "delete_all":
            self.status.setText("正在清除未锁定人物组（已锁定组保留）…")
        elif action == "organize":
            self.bar.setRange(0,0); self.status.setText("正在移动照片并更新索引…")
        w.progress.connect(self.progress); w.finished.connect(self.finished); self.controls(); w.start()

    def progress(self, done, total):
        if self.worker and self.worker.generation == self.generation:
            self.bar.setRange(0,max(1,total)); self.bar.setValue(done)

    def finished(self):
        w = self.worker; self.worker = None
        if w.generation == self.generation and not getattr(self.host,"closing",False):
            if w.message: self.status.setText(w.message)
            if w.snapshot is not None:
                self.fill_snapshot = w.snapshot
                self.pending_selected_face_ids = set(getattr(w, "moved_face_ids", set()))
                self.reset_group_covers(clear_cache=False)
                self.groups.blockSignals(True); self.groups.clear(); self.members.clear()
                self.preview_target = None; self.preview_pixmap = None; self.photo.clear(); self.preview_overlay.hide(); self.reset_thumbs()
                self._sync_group_grid()
                self._fill_step()
            organize_report = getattr(w, "organize_report", None)
            if organize_report is not None:
                self.host.handle_people_folder_report(organize_report)
        self.host.release(w); self.pump()

    def _fill_step(self):
        if self.fill_snapshot is None or getattr(self.host, "closing", False): return
        groups, selected, members, covers = self.fill_snapshot
        self.group_records = groups
        first_moved_item = None
        start = self.groups.count()
        grid = self.groups.gridSize()
        card_size = QSize(max(86, grid.width()), self.GROUP_CARD_HEIGHT)
        for g in groups[start:start + CATALOG_BATCH]:
            name = g.name or "待命名"
            text = f"{name} · #{g.id} · {g.photo_count} 张照片 / {g.face_count} 张人脸"
            item = QListWidgetItem()
            item.setData(self.role, g.id)
            item.setToolTip(text)
            item.setSizeHint(card_size)
            row = PersonGroupRow(
                g.id, text, bool(getattr(g, "locked", False)), display_name=name
            )
            row.setToolTip(text)
            row.selected.connect(self.select_group)
            row.lockToggled.connect(self.set_group_locked)
            self.groups.addItem(item)
            self.groups.setItemWidget(item, row)
            self.group_cards[g.id] = row
            cover = covers.get(g.id) if isinstance(covers, dict) else None
            signature = (getattr(cover, "id", None), int(g.face_count), int(g.photo_count))
            if self.cover_signatures.get(g.id) != signature:
                self.cover_signatures[g.id] = signature
                self.cover_images.pop(g.id, None)
                if cover is not None:
                    self.cover_queue.append((g.id, cover))
            cached = self.cover_images.get(g.id)
            if cached is not None:
                row.set_thumbnail(cached)
            elif self.cover_queue:
                self._pump_covers()
        start = self.members.count()
        added = members[start:start + CATALOG_BATCH]
        for m in added:
            item = QListWidgetItem(f"{os.path.basename(m.path)}  ·  人脸 #{m.id}")
            item.setIcon(self.placeholder_icon())
            item.setData(self.role, m); self.members.addItem(item)
            if m.id in self.pending_selected_face_ids:
                item.setSelected(True)
                first_moved_item = first_moved_item or item
        if added:
            self.thumb_queue.extend(range(start, start + len(added))); self._pump_thumbs()
        if self.groups.count() < len(groups) or self.members.count() < len(members):
            self.fill_timer.start(0); return
        self.group_count.setText(str(len(groups)))
        self.groups.setCurrentIndex(self.groups.findData(selected) if selected is not None else -1)
        if first_moved_item is not None:
            self.members.scrollToItem(first_moved_item)
        self.pending_selected_face_ids.clear()
        QTimer.singleShot(0, self.groups.sync_pill)
        self.groups.blockSignals(False); self.fill_snapshot = None; self.controls()

    def placeholder_icon(self):
        if self.thumb_placeholder is None:
            pix = QPixmap(self.THUMB_SIZE, self.THUMB_SIZE); pix.fill(QColor("#2b2e33"))
            self.thumb_placeholder = QIcon(pix)
        return self.thumb_placeholder

    def reset_thumbs(self):
        self.thumb_serial += 1; self.thumb_queue.clear()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "groups"):
            self._sync_group_grid()

    def _sync_group_grid(self):
        """Fit two to four group cards per row as the group panel widens."""
        viewport = self.groups.viewport()
        width = max(1, viewport.width())
        gap = 4
        columns = max(2, min(4, width // 100))
        # QListView reserves ~8 px of style margin per icon cell; keep a little
        # slack so the requested column count always fits the viewport.
        card_w = max(80, (width - gap * (columns + 1)) // columns - 3)
        card_h = self.GROUP_CARD_HEIGHT
        self.groups.setGridSize(QSize(card_w, card_h))
        for index in range(self.groups.count()):
            item = self.groups.item(index)
            if item is not None:
                item.setSizeHint(QSize(card_w, card_h))
        QTimer.singleShot(0, self.groups.sync_pill)

    def reset_group_covers(self, *, clear_cache=False):
        self.cover_serial += 1
        self.cover_queue.clear()
        self.group_cards.clear()
        if clear_cache:
            self.cover_images.clear()
            self.cover_signatures.clear()

    def _pump_covers(self):
        if self.cover_worker is not None or getattr(self.host, "closing", False):
            return
        while self.cover_queue:
            group_id, member = self.cover_queue.pop(0)
            if member is None or not os.path.isfile(getattr(member, "path", "")):
                continue
            w = FaceThumbWorker(
                self.cover_serial, int(group_id), member, self.GROUP_COVER_SIZE
            )
            self.cover_worker = w; self.host.workers.append(w)
            w.ready.connect(self.cover_ready)
            w.finished.connect(self.cover_finished)
            w.start()
            return

    def cover_ready(self, serial, group_id, image):
        if serial != self.cover_serial or image is None:
            return
        self.cover_images[int(group_id)] = image
        row = self.group_cards.get(int(group_id))
        if row is not None:
            row.set_thumbnail(image)

    def cover_finished(self):
        w = self.cover_worker
        self.cover_worker = None
        if w is not None:
            self.host.release(w)
        self._pump_covers()

    def _pump_thumbs(self):
        if self.thumb_worker is not None or getattr(self.host, "closing", False): return
        while self.thumb_queue:
            index = self.thumb_queue.pop(0)
            item = self.members.item(index)
            member = item.data(self.role) if item is not None else None
            if member is None or not os.path.isfile(getattr(member, "path", "")): continue
            w = FaceThumbWorker(self.thumb_serial, index, member, self.THUMB_SIZE)
            self.thumb_worker = w; self.host.workers.append(w)
            w.ready.connect(self.thumb_ready); w.finished.connect(self.thumb_finished); w.start()
            return

    def thumb_ready(self, serial, index, image):
        if serial != self.thumb_serial or image is None: return
        item = self.members.item(index)
        if item is not None: item.setIcon(QIcon(QPixmap.fromImage(image)))

    def thumb_finished(self):
        w = self.thumb_worker; self.thumb_worker = None; self.host.release(w)
        self._pump_thumbs()

    def group_changed(self, index):
        if index >= 0: self.start("members")

    def select_group(self, group_id):
        index = self.groups.findData(group_id)
        if index >= 0:
            self.groups.setCurrentIndex(index)

    def set_group_locked(self, group_id, locked):
        index = self.groups.findData(group_id)
        if index >= 0 and index != self.groups.currentIndex():
            # Select the clicked row without starting a members reload that
            # would block the lock worker from starting in the same click.
            self.groups.blockSignals(True)
            self.groups.setCurrentIndex(index)
            self.groups.blockSignals(False)
        self.start("lock", int(group_id), bool(locked))
        self.status.setText("已锁定该人物组，重新扫描时会跳过组内照片。" if locked else "已解锁该人物组。")

    def set_all_groups_locked(self):
        if not self.group_records:
            return
        target = not all(getattr(g, "locked", False) for g in self.group_records)
        self.start("lock_all", target)
        self.status.setText("正在锁定全部人物组…" if target else "正在解锁全部人物组…")

    def rename_group(self):
        name, ok = QInputDialog.getText(self, "命名人物", "人物名称：")
        if ok and name.strip(): self.start("rename", self.groups.currentData(), name.strip())

    def named_target_groups(self):
        current_id = self.groups.currentData()
        return [
            (g.id, f"{g.name} · #{g.id}")
            for g in self.group_records
            if (g.name or "").strip() and g.id != current_id
        ]

    def move_selected_to_named_group(self):
        source_id = self.groups.currentData()
        ids = [item.data(self.role).id for item in self.members.selectedItems()]
        targets = self.named_target_groups()
        if not ids:
            self.status.setText("请先在右侧选择要移动的人脸。")
            return
        if not targets:
            self.status.setText("还没有其他已命名分组；请先用“命名…”命名目标分组。")
            return
        labels = [label for _id, label in targets]
        target_label, ok = QInputDialog.getItem(
            self,
            "移动到已命名分组",
            f"将选中的 {len(ids)} 张人脸移入：\n（只修改人物分组，不移动磁盘原文件）",
            labels,
            0,
            False,
        )
        if not ok:
            return
        target_id = {label: gid for gid, label in targets}.get(target_label)
        if target_id is None:
            return
        self.start("move", ids, target_id, source_id)

    def split_faces(self):
        ids = [item.data(self.role).id for item in self.members.selectedItems()]
        name, ok = QInputDialog.getText(self,"拆分人物组", f"移出 {len(ids)} 张人脸；新组名称（可留空）：")
        if ok and ids: self.start("split", self.groups.currentData(), ids, name.strip() or None)

    def delete_current_group(self):
        group_id = self.groups.currentData()
        if group_id is None:
            return
        record = next((g for g in self.group_records if g.id == group_id), None)
        display_name = (record.name.strip() if record and (record.name or "").strip() else "未命名分组")
        face_count = record.face_count if record is not None else self.members.count()
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("删除人物分组")
        dialog.setText(
            f"确定删除「{display_name}」吗？\n\n"
            f"将删除该组的 {face_count} 条本机人脸索引和分组记录。\n"
            "原照片、评分、旗标和边车文件都不会删除。\n"
            "如果需要保留这些人脸，可先选择右侧人脸并“移动到…”其他分组。"
        )
        cancel_button = dialog.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        delete_button = dialog.addButton("删除分组", QMessageBox.ButtonRole.DestructiveRole)
        dialog.setDefaultButton(cancel_button)
        dialog.exec()
        if dialog.clickedButton() is delete_button:
            self.start("delete", group_id)

    def rescan_people(self):
        if self.worker:
            self.worker.requestInterruption(); self.status.setText("正在取消，已处理的照片将保留…")
            return
        if not self.root:
            return
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("重新扫描人物")
        dialog.setText(
            "确定清空上次扫描结果并重新识别人脸吗？\n\n"
            "会清空未锁定组的人脸框、分组和跳过标记，再重新扫描未锁定照片。\n"
            "已锁定的人物组会原样保留：不重新识别、不改写、也不会被合并。\n"
            "原照片、评分、旗标、人物标签和边车文件都不会删除。\n"
            "如果只想保留现有分组并补扫新照片，请改用“扫描人物”。"
        )
        cancel_button = dialog.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        rescan_button = dialog.addButton("清空并重新扫描", QMessageBox.ButtonRole.DestructiveRole)
        dialog.setDefaultButton(cancel_button)
        dialog.exec()
        if dialog.clickedButton() is rescan_button:
            self.start("rescan", self.cards)

    def delete_all_groups(self):
        if not self.group_records or self.worker:
            return
        group_count = len(self.group_records)
        face_count = sum(int(getattr(g, "face_count", 0)) for g in self.group_records)
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("一键清除未锁定人物组")
        dialog.setText(
            f"确定清除全部未锁定的人物组吗？\n\n"
            "已锁定的人物组会原样保留，仅清除未锁定组的人脸框和分组记录。\n"
            "原照片、评分、旗标和边车文件都不会删除。\n"
            "之后可点“重新扫描”重新识别未锁定照片。"
        )
        cancel_button = dialog.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        delete_button = dialog.addButton("一键清除", QMessageBox.ButtonRole.DestructiveRole)
        dialog.setDefaultButton(cancel_button)
        dialog.exec()
        if dialog.clickedButton() is delete_button:
            self.start("delete_all")

    def organize_to_disk_folders(self):
        self.host.organize_people_folders()

    def preview_member(self, item):
        member = item.data(self.role) if item is not None else self.preview_target
        if member is None: return
        self.preview_target = member
        self.preview_caption.setText(os.path.basename(member.path))
        self.preview_overlay.setGeometry(self.member_panel.rect())
        self.preview_overlay.show(); self.preview_overlay.raise_()
        self.preview_pixmap = None
        self.photo.clear(); self.photo.setText("正在读取照片…")
        if self.preview_worker is None: self.launch_preview()
        QTimer.singleShot(0, self._scale_preview)

    def open_member(self, item=None):
        member = None
        if item is not None:
            member = item.data(self.role)
        elif self.preview_target is not None:
            member = self.preview_target
        if member is not None:
            self.host.reveal_media_path(member.path)

    def launch_preview(self):
        w = FacePreviewWorker(self.preview_target); self.preview_worker = w; self.host.workers.append(w)
        w.ready.connect(self.photo_ready); w.finished.connect(self.preview_finished); w.start()

    def photo_ready(self, image, error):
        if self.preview_target != self.preview_worker.member: return
        if error:
            self.preview_pixmap = None
            self.photo.setText(error)
        else:
            self.preview_pixmap = QPixmap.fromImage(image)
            self._scale_preview()

    def preview_finished(self):
        w = self.preview_worker; self.preview_worker = None; self.host.release(w)
        if self.preview_target and self.preview_target != w.member and not getattr(self.host,"closing",False):
            self.launch_preview()


class Fullscreen(QDialog):
    def __init__(self, host):
        super().__init__(host); self.host=host; self.setWindowTitle('全屏选片 · Esc退出'); self.setWindowState(self.windowState() | Qt.WindowState.WindowFullScreen)
        self.setStyleSheet("QDialog { background: #181818; } QLabel { color: #eeeeee; }")
        box=QVBoxLayout(self); self.info=QLabel(); self.info.setAlignment(Qt.AlignmentFlag.AlignCenter); box.addWidget(self.info)
        self.image=QLabel(''); self.image.setAlignment(Qt.AlignmentFlag.AlignCenter); self.image.setStyleSheet('background:#101010; border:0;'); box.addWidget(self.image,1); self.refresh()
    def refresh(self):
        card=self.host.current_card();
        if not card:
            self.info.setText(self.host.preview.text()); self.image.clear(); return
        entry=card.files[self.host.file_index]; self.info.setText(f'{card.label}  ·  {entry.path.name}  ·  {self.host.current_index+1}/{len(self.host.cards)}    ←/→ 卡片  Alt+←/→ 格式')
        self.host.load_preview(entry.path, self.image)
    def keyPressEvent(self,e):
        if e.key()==Qt.Key.Key_Escape: self.accept(); return
        if e.key() in (Qt.Key.Key_Left,Qt.Key.Key_Right):
            d=-1 if e.key()==Qt.Key.Key_Left else 1
            if e.modifiers() & Qt.KeyboardModifier.AltModifier:
                card=self.host.current_card(); self.host.file_index=(self.host.file_index+d)%max(1,len(card.files)) if card else 0
            else: self.host.select_card(self.host.current_index+d)
            self.refresh(); return
        if Qt.Key.Key_1 <= e.key() <= Qt.Key.Key_5: self.host.rating(e.key()-Qt.Key.Key_0); self.refresh(); return
        if e.key()==Qt.Key.Key_0: self.host.rating(0); self.refresh(); return
        if e.key()==Qt.Key.Key_X: self.host.cycle_flag(); self.refresh(); return
        super().keyPressEvent(e)

class GuideCloseButton(QPushButton):
    """Prominent red X painted directly, independent of system font glyphs."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(32, 32)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = QColor('#ffffff') if self.underMouse() else QColor('#dc2626')
        painter.setPen(QPen(color, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        c = QPointF(self.width() / 2.0, self.height() / 2.0)
        r = 5.2
        painter.drawLine(c + QPointF(-r, -r), c + QPointF(r, r))
        painter.drawLine(c + QPointF(r, -r), c + QPointF(-r, r))
        painter.end()


class GuideDots(QWidget):
    """Small progress indicator for the onboarding card."""

    def __init__(self, count=5, parent=None):
        super().__init__(parent)
        self.count = count
        self.current = 0
        self.setFixedSize(max(1, count) * 16, 16)

    def set_current(self, index):
        self.current = index
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        for i in range(self.count):
            if i == self.current:
                painter.setBrush(QColor('#4f63d9'))
                painter.drawRoundedRect(QRectF(i * 16, 5, 12, 6), 3, 3)
            else:
                painter.setBrush(QColor('#c7d0e2'))
                painter.drawEllipse(QPointF(i * 16 + 6, 8), 3, 3)
        painter.end()


class GuideIllustration(QWidget):
    """Animated mini illustration shown above each onboarding explanation."""

    def __init__(self, en=False, parent=None):
        super().__init__(parent)
        self.en = en
        self.step = 0
        self.phase = 0.0
        self.setMinimumHeight(116)
        self.setMaximumHeight(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_step(self, step):
        self.step = step
        self.phase = 0.0
        self.update()

    def set_phase(self, phase):
        self.phase = phase
        self.update()

    @staticmethod
    def _star(painter, cx, cy, outer, color, filled=True):
        path = _star_path(cx, cy, outer, outer * 0.46)
        if filled:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
        else:
            painter.setPen(QPen(color, 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

    @staticmethod
    def _face(painter, center, radius, color, ink):
        rect = QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2)
        path = QPainterPath()
        path.addEllipse(rect)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawPath(path)
        painter.setClipPath(path)
        painter.setBrush(ink)
        painter.drawEllipse(QPointF(center.x(), center.y() - radius * 0.14), radius * 0.34, radius * 0.36)
        shoulders = QPainterPath()
        shoulders.addRoundedRect(QRectF(center.x() - radius * 0.58, center.y() + radius * 0.26, radius * 1.16, radius * 0.9), radius * 0.4, radius * 0.4)
        painter.drawPath(shoulders)
        painter.restore()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        clip = QPainterPath()
        clip.addRoundedRect(rect, 14, 14)
        painter.setClipPath(clip)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        gradient.setColorAt(0.0, QColor('#f3f6ff'))
        gradient.setColorAt(1.0, QColor('#e7eeff'))
        painter.fillRect(rect, QBrush(gradient))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(88, 111, 232, 24))
        painter.drawEllipse(QPointF(rect.right() - 22, rect.top() + 6), 42, 42)
        painter.setBrush(QColor(244, 196, 83, 34))
        painter.drawEllipse(QPointF(rect.left() + 20, rect.bottom() - 4), 28, 28)
        draw = getattr(self, f'_draw_step_{self.step}', self._draw_step_0)
        draw(painter, rect, self.phase)
        painter.end()

    def _draw_step_0(self, painter, rect, phase):
        cx, top = rect.center().x(), rect.top()
        folder = QRectF(cx - 68, top + 17, 136, 82)
        painter.setPen(QPen(QColor('#c9d5ee'), 1.2))
        painter.setBrush(QColor('#ffffff'))
        painter.drawRoundedRect(folder, 12, 12)
        tab = QPainterPath()
        tab.addRoundedRect(QRectF(folder.left() + 12, folder.top() - 7, 42, 18), 7, 7)
        painter.setBrush(QColor('#ffffff')); painter.drawPath(tab)
        for i, offset in enumerate((10, 0)):
            card = QRectF(folder.left() + 14 + offset, folder.top() + 12 + offset * .6, 92, 56)
            painter.setPen(QPen(QColor('#d6e0f2'), 1)); painter.setBrush(QColor('#f9fbff'))
            painter.drawRoundedRect(card, 8, 8)
        card = QRectF(folder.left() + 10, folder.top() + 10, 96, 58)
        painter.setPen(QPen(QColor('#c3d0e9'), 1)); painter.setBrush(QColor('#ffffff'))
        painter.drawRoundedRect(card, 8, 8)
        landscape = QRectF(card.left() + 4, card.top() + 4, card.width() - 8, card.height() - 8)
        grad = QLinearGradient(landscape.topLeft(), landscape.bottomRight())
        grad.setColorAt(0, QColor('#7fa5ff')); grad.setColorAt(.55, QColor('#b9a9ff')); grad.setColorAt(1, QColor('#f6b9a1'))
        painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QBrush(grad))
        painter.drawRoundedRect(landscape, 5, 5)
        painter.setBrush(QColor('#ffe7a8')); painter.drawEllipse(QPointF(landscape.right() - 16, landscape.top() + 14), 6, 6)
        mountain = QPainterPath()
        mountain.moveTo(landscape.left() + 4, landscape.bottom() - 3)
        mountain.lineTo(landscape.left() + 26, landscape.top() + 24)
        mountain.lineTo(landscape.left() + 44, landscape.bottom() - 10)
        mountain.lineTo(landscape.left() + 58, landscape.top() + 30)
        mountain.lineTo(landscape.right() - 3, landscape.bottom() - 3)
        mountain.closeSubpath()
        painter.setBrush(QColor(30, 45, 90, 120)); painter.drawPath(mountain)
        sweep = (phase * 1.8) % 1.0
        sx = card.left() + 6 + sweep * (card.width() - 12)
        band = QRectF(max(card.left() + 4, sx - 22), card.top() + 4, min(22, sx - card.left() - 4), card.height() - 8)
        if band.width() > 0:
            painter.setBrush(QColor(255, 255, 255, 48)); painter.drawRect(band)
        painter.setPen(QPen(QColor('#4f63d9'), 2.2)); painter.drawLine(QPointF(sx, card.top() + 4), QPointF(sx, card.bottom() - 4))
        badge_c = QPointF(folder.right() - 8, folder.bottom() - 6)
        pop = 0.78 + 0.22 * math.sin(min(1.0, sweep * 2.4) * math.pi)
        painter.setPen(QPen(QColor('#ffffff'), 2.0)); painter.setBrush(QColor('#39a66b'))
        painter.drawEllipse(badge_c, 11 * pop, 11 * pop)
        check = QPainterPath()
        check.moveTo(badge_c.x() - 5, badge_c.y())
        check.lineTo(badge_c.x() - 1.5, badge_c.y() + 3.6)
        check.lineTo(badge_c.x() + 5, badge_c.y() - 3.6)
        painter.setPen(QPen(QColor('#ffffff'), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(check)

    def _draw_step_1(self, painter, rect, phase):
        cx, top = rect.center().x(), rect.top()
        bar = QRectF(cx - 132, top + 28, 264, 42)
        painter.setPen(QPen(QColor(255, 255, 255, 18), 1)); painter.setBrush(QColor('#1c2333'))
        painter.drawRoundedRect(bar, 21, 21)
        cycle = (phase * 2.0) % 1.0
        lit = min(5, int(cycle * 6) + 1)
        active = min(4, lit - 1)
        for i in range(5):
            sx = bar.left() + 28 + i * 28
            filled = i < lit
            color = QColor('#f4c453') if filled else QColor('#6d7892')
            if i == active and cycle < 0.9:
                pulse = 1.0 + 0.16 * math.sin(cycle * math.pi * 2)
                painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor(244, 196, 83, 45))
                painter.drawEllipse(QPointF(sx, bar.center().y()), 15 * pulse, 15 * pulse)
            self._star(painter, sx, bar.center().y(), 8.2, color, filled)
        painter.setPen(QPen(QColor('#6fe3a5'), 1.8)); painter.setBrush(QColor(111, 227, 165, 32))
        keep_c = QPointF(bar.right() - 66, bar.center().y())
        painter.drawEllipse(keep_c, 11, 11)
        painter.setPen(QPen(QColor('#6fe3a5'), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawLine(QPointF(keep_c.x() - 4.5, keep_c.y()), QPointF(keep_c.x() - 1.5, keep_c.y() + 3))
        painter.drawLine(QPointF(keep_c.x() - 1.5, keep_c.y() + 3), QPointF(keep_c.x() + 4.5, keep_c.y() - 3.5))
        painter.setPen(QPen(QColor('#ff8a8a'), 1.8)); painter.setBrush(QColor(255, 138, 138, 28))
        reject_c = QPointF(bar.right() - 32, bar.center().y())
        painter.drawEllipse(reject_c, 11, 11)
        painter.setPen(QPen(QColor('#ff8a8a'), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(reject_c.x() - 3.5, reject_c.y() - 3.5), QPointF(reject_c.x() + 3.5, reject_c.y() + 3.5))
        painter.drawLine(QPointF(reject_c.x() + 3.5, reject_c.y() - 3.5), QPointF(reject_c.x() - 3.5, reject_c.y() + 3.5))
        for i, width in enumerate((122, 86, 54)):
            painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor(90, 108, 160, 42))
            painter.drawRoundedRect(QRectF(cx - 20 - width / 2, top + 82 + i * 8, width, 4), 2, 2)

    def _draw_step_2(self, painter, rect, phase):
        cx, top = rect.center().x(), rect.top()
        panel = QRectF(cx - 122, top + 13, 138, 90)
        painter.setPen(QPen(QColor('#cfd9ee'), 1.2)); painter.setBrush(QColor('#ffffff'))
        painter.drawRoundedRect(panel, 12, 12)
        painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor('#eef2fa'))
        painter.drawRoundedRect(QRectF(panel.left() + 10, panel.top() + 10, panel.width() - 20, 13), 6, 6)
        for i in range(5):
            sx = panel.left() + 19 + i * 19
            hovered = i == 2
            self._star(painter, sx, panel.top() + 38, 6.2, QColor('#f4c453') if hovered else QColor('#aeb9cf'), hovered)
        for i in range(2):
            pill = QRectF(panel.left() + 10, panel.top() + 53 + i * 18, panel.width() - 20, 13)
            painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor('#eef2fa') if i == 0 else QColor('#e8edff'))
            painter.drawRoundedRect(pill, 6, 6)
            painter.setBrush(QColor('#b3c0d8') if i == 0 else QColor('#7c8ff0'))
            painter.drawRoundedRect(QRectF(pill.left() + 6, pill.center().y() - 2, pill.width() * .42, 4), 2, 2)
        slide = max(0.0, min(1.0, (phase * 2.0) % 1.0 * 3.0))
        fly = QRectF(cx + 30 + 14 * (1 - slide), top + 20, 96, 76)
        painter.setPen(QPen(QColor(79, 99, 217, 115), 1.2)); painter.setBrush(QColor('#ffffff'))
        painter.drawRoundedRect(fly, 11, 11)
        rows = (('≥ 3 ★', False), ('Keep' if self.en else '只看保留', False), ('Reject' if self.en else '排除废弃', True))
        for i, (label, hot) in enumerate(rows):
            row = QRectF(fly.left() + 8, fly.top() + 8 + i * 20, fly.width() - 16, 16)
            if hot:
                painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor(79, 99, 217, 28))
                painter.drawRoundedRect(row, 6, 6)
            painter.setPen(QColor('#27324c') if not hot else QColor('#3f52c3'))
            font = QFont('Microsoft YaHei UI'); font.setPointSizeF(7.8); font.setBold(hot)
            painter.setFont(font)
            painter.drawText(row, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, '  ' + label)
        if slide > 0.15:
            hover_pt = QPointF(panel.left() + 19 + 2 * 19, panel.top() + 38)
            painter.setPen(QPen(QColor(79, 99, 217, 140), 1.4, Qt.PenStyle.DashLine))
            painter.drawLine(hover_pt + QPointF(8, 0), QPointF(fly.left(), fly.top() + 16))

    def _draw_step_3(self, painter, rect, phase):
        cx, top = rect.center().x(), rect.top()
        frame = QRectF(cx - 142, top + 16, 284, 86)
        painter.setPen(QPen(QColor('#cfd9ee'), 1.2)); painter.setBrush(QColor('#ffffff'))
        painter.drawRoundedRect(frame, 12, 12)
        image = QRectF(frame.left() + 8, frame.top() + 8, frame.width() - 16, frame.height() - 34)
        grad = QLinearGradient(image.topLeft(), image.bottomRight())
        grad.setColorAt(0, QColor('#7fa5ff')); grad.setColorAt(.55, QColor('#b9a9ff')); grad.setColorAt(1, QColor('#f6b9a1'))
        painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QBrush(grad))
        painter.drawRoundedRect(image, 7, 7)
        # Mini format toolbar at the bottom-right.
        bar = QRectF(frame.left() + 8, frame.bottom() - 24, frame.width() - 16, 18)
        painter.setBrush(QColor(16, 21, 34, 194)); painter.drawRoundedRect(bar, 9, 9)
        labels = ('RAW', 'JPG', 'PSD')
        select = int((phase * 2.0) % 1.0 * 3)
        active_label = labels[select]
        pulse = 0.5 + 0.5 * math.sin(phase * math.pi * 6)
        font = QFont('Consolas'); font.setPointSizeF(7.4); font.setBold(True); painter.setFont(font)
        chip_x = bar.right() - 8
        active_chip = None
        for label in ('PSD', 'JPG', 'RAW'):
            width = 38.0
            chip_x -= width
            chip = QRectF(chip_x, bar.top() + 2, width, bar.height() - 4)
            active = label == active_label
            if active:
                painter.setPen(QPen(QColor('#b9c7ff'), 1.0))
                painter.setBrush(QColor(79, 99, 217, 215 + int(30 * pulse)))
                painter.drawRoundedRect(chip, 6, 6)
                painter.setPen(QColor('#ffffff'))
                active_chip = QRectF(chip)
            else:
                painter.setPen(QPen(QColor(255, 255, 255, 60), 1.0)); painter.setBrush(QColor(255, 255, 255, 24))
                painter.drawRoundedRect(chip, 6, 6)
                painter.setPen(QColor(226, 232, 246, 220))
            painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, label)
            chip_x -= 5
        if active_chip is not None:
            ripple = active_chip.adjusted(-2 - 2 * pulse, -2 - 2 * pulse, 2 + 2 * pulse, 2 + 2 * pulse)
            ring = QColor('#9fb1ff'); ring.setAlpha(int(110 * (1.0 - pulse)))
            painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(ring, 1.4))
            painter.drawRoundedRect(ripple, 8, 8)
            painter.setPen(QPen(QColor('#ffffff'), 1.2)); painter.setBrush(QColor('#ffffff'))
            painter.drawEllipse(QPointF(active_chip.center().x(), active_chip.center().y() + 13), 2.6 + pulse * 1.2, 2.6 + pulse * 1.2)
        # Double-click opens the original in the system app.
        ext = QRectF(image.right() - 36, image.top() + 6, 30, 19)
        painter.setPen(QPen(QColor(255, 255, 255, 130), 1.0)); painter.setBrush(QColor(12, 16, 26, 176))
        painter.drawRoundedRect(ext, 6, 6)
        painter.setPen(QColor('#ffffff'))
        font = QFont('Consolas'); font.setPointSizeF(7.4); font.setBold(True); painter.setFont(font)
        painter.drawText(ext, Qt.AlignmentFlag.AlignCenter, '2x')

    def _draw_step_4(self, painter, rect, phase):
        cx, top = rect.center().x(), rect.top()
        win = QRectF(cx - 142, top + 14, 284, 84)
        painter.setPen(QPen(QColor('#cfd9ee'), 1.2)); painter.setBrush(QColor('#ffffff'))
        painter.drawRoundedRect(win, 12, 12)
        photo = QRectF(win.left() + 8, win.top() + 8, win.width() - 16, win.height() - 16)
        grad = QLinearGradient(photo.topLeft(), photo.bottomRight())
        grad.setColorAt(0, QColor('#e3ebff')); grad.setColorAt(1, QColor('#c9d6f7'))
        painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QBrush(grad)); painter.drawRoundedRect(photo, 8, 8)
        # Top-right Face button pulses on.
        btn = QRectF(photo.right() - 68, photo.top() + 7, 60, 21)
        pulse = 0.5 + 0.5 * math.sin(phase * math.pi * 2)
        painter.setPen(QPen(QColor('#c3d0ff'), 1.3)); painter.setBrush(QColor(79, 99, 217, 180 + int(65 * pulse)))
        painter.drawRoundedRect(btn, 10, 10)
        painter.setPen(QColor('#ffffff'))
        font = QFont('Microsoft YaHei UI'); font.setPointSizeF(8.0); font.setBold(True); painter.setFont(font)
        painter.drawText(btn, Qt.AlignmentFlag.AlignCenter, 'Face' if self.en else '人脸')
        if pulse > 0.55:
            soft = QColor(79, 99, 217); soft.setAlpha(int(70 * (1.0 - pulse) * 2))
            painter.setPen(QPen(soft, 1.0)); painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(btn.adjusted(-3, -3, 3, 3), 12, 12)
        # Face and animated detection box.
        face_c = QPointF(photo.left() + 76, photo.center().y())
        self._face(painter, face_c, 18, QColor('#dfe7ff'), QColor('#5266c7'))
        sweep = (phase * 1.7) % 1.0
        appear = min(1.0, sweep * 3.2)
        box = QRectF(face_c.x() - 27 + 6 * (1 - appear), face_c.y() - 25 + 6 * (1 - appear),
                     54 - 12 * (1 - appear), 50 - 12 * (1 - appear))
        accent = QColor('#3f9b6d'); accent.setAlpha(int(70 + 150 * appear))
        fill = QColor('#7cf0a8'); fill.setAlpha(int(14 + 28 * appear))
        painter.setPen(QPen(accent, 2.0)); painter.setBrush(fill)
        painter.drawRoundedRect(box, 8, 8)
        if sweep > 0.42:
            label = QRectF(box.left() - 3, box.top() - 16, 58, 14)
            painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor(12, 15, 23, 214))
            painter.drawRoundedRect(label, 6, 6)
            painter.setPen(QColor('#eef3ff'))
            font = QFont('Microsoft YaHei UI'); font.setPointSizeF(7.4); font.setBold(True); painter.setFont(font)
            painter.drawText(label, Qt.AlignmentFlag.AlignCenter, 'Name' if self.en else '已命名')
        # Scanning line glides across the photo.
        sx = photo.left() + 10 + sweep * (photo.width() - 20)
        line = QColor(79, 99, 217); line.setAlpha(int(145 * (1.0 - abs(sweep - 0.5) * 1.4)))
        painter.setPen(QPen(line, 1.4))
        painter.drawLine(QPointF(sx, photo.top() + 3), QPointF(sx, photo.bottom() - 3))

    def _draw_step_5(self, painter, rect, phase):
        cx, top = rect.center().x(), rect.top()
        win = QRectF(cx - 142, top + 14, 284, 84)
        painter.setPen(QPen(QColor('#cfd9ee'), 1.2)); painter.setBrush(QColor('#ffffff'))
        painter.drawRoundedRect(win, 12, 12)
        photo = QRectF(win.left() + 8, win.top() + 8, win.width() - 16, win.height() - 16)
        grad = QLinearGradient(photo.topLeft(), photo.bottomRight())
        grad.setColorAt(0, QColor('#dbe5ff')); grad.setColorAt(1, QColor('#c4b8f2'))
        painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QBrush(grad)); painter.drawRoundedRect(photo, 8, 8)
        face_c = QPointF(photo.left() + 168, photo.center().y() + 2)
        self._face(painter, face_c, 18, QColor('#f2e6ff'), QColor('#6d4c9a'))
        cycle = (phase * 1.35) % 1.0
        progress = 0.24 + 0.76 * min(1.0, cycle / 0.62)
        start = QPointF(face_c.x() - 46, face_c.y() - 29)
        finish = QPointF(face_c.x() + 46, face_c.y() + 29)
        end = QPointF(start.x() + (finish.x() - start.x()) * progress,
                      start.y() + (finish.y() - start.y()) * progress)
        box = QRectF(start, end).normalized()
        painter.setPen(QPen(QColor('#2f9565'), 2.0, Qt.PenStyle.DashLine))
        fill = QColor('#7cf0a8'); fill.setAlpha(40)
        painter.setBrush(fill); painter.drawRoundedRect(box, 8, 8)
        # Crosshair cursor tracks the drag corner.
        if progress < 1.0:
            cursor = end
            painter.setPen(QPen(QColor('#ffffff'), 1.2))
            painter.drawLine(QPointF(cursor.x() - 5, cursor.y()), QPointF(cursor.x() + 5, cursor.y()))
            painter.drawLine(QPointF(cursor.x(), cursor.y() - 5), QPointF(cursor.x(), cursor.y() + 5))
            painter.setPen(QPen(QColor('#2f9565'), 1.1)); painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(cursor, 4.0, 4.0)
        if cycle > 0.58:
            fade = min(1.0, (cycle - 0.58) / 0.12)
            label = QRectF(box.left() - 4, box.top() - 17, 62, 15)
            bg = QColor(12, 15, 23, int(210 * fade)); painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(bg); painter.drawRoundedRect(label, 6, 6)
            ink = QColor('#eef3ff'); ink.setAlpha(int(255 * fade)); painter.setPen(ink)
            font = QFont('Microsoft YaHei UI'); font.setPointSizeF(7.6); font.setBold(True); painter.setFont(font)
            painter.drawText(label, Qt.AlignmentFlag.AlignCenter, 'Name' if self.en else '小明')

    def _draw_step_6(self, painter, rect, phase):
        cx, top = rect.center().x(), rect.top()
        group = QRectF(cx + 6, top + 17, 132, 84)
        pulse = 0.5 + 0.5 * math.sin(phase * math.pi * 2)
        painter.setPen(QPen(QColor(79, 99, 217, 95 + int(60 * pulse)), 1.4))
        painter.setBrush(QColor('#ffffff'))
        painter.drawRoundedRect(group, 14, 14)
        colors = (('#c7d6ff', '#5266c7'), ('#ffd8c7', '#c56d47'), ('#cdeedd', '#308a62'), ('#e8d7ff', '#7651b5'))
        targets = [QPointF(group.left() + 34 + i * 32, group.top() + 31) for i in range(3)]
        for i in range(3):
            wx = math.sin(phase * math.pi * 2 + i * 1.7) * 2.5
            wy = math.cos(phase * math.pi * 2 + i * 1.3) * 3.0
            center = QPointF(cx - 122 + i * 38, top + 58 + wy)
            # animated connecting strand
            painter.setPen(QPen(QColor(79, 99, 217, 100), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            path = QPainterPath()
            path.moveTo(center.x() + 17, center.y())
            path.cubicTo(center.x() + 55, center.y() - 18, group.left() - 36, group.top() + 30, group.left() + 2, group.top() + 32)
            painter.setBrush(Qt.BrushStyle.NoBrush); painter.drawPath(path)
            travel = (phase + i * .18) % 1.0
            pt = path.pointAtPercent(travel)
            painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor('#4f63d9'))
            painter.drawEllipse(pt, 2.6, 2.6)
            self._face(painter, center + QPointF(wx, 0), 17, QColor(colors[i][0]), QColor(colors[i][1]))
        for i, center in enumerate(targets):
            self._face(painter, center, 12.5, QColor(colors[i][0]), QColor(colors[i][1]))
        painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor('#eef2ff'))
        label = QRectF(group.left() + 20, group.bottom() - 25, group.width() - 40, 16)
        painter.drawRoundedRect(label, 8, 8)
        painter.setPen(QColor('#3f52c3'))
        font = QFont('Microsoft YaHei UI'); font.setPointSizeF(7.6); font.setBold(True); painter.setFont(font)
        painter.drawText(label, Qt.AlignmentFlag.AlignCenter, ('Person A' if self.en else '人物分组') + ' · 3')

    def _draw_step_7(self, painter, rect, phase):
        cx, top = rect.center().x(), rect.top()
        win = QRectF(cx - 144, top + 19, 122, 78)
        painter.setPen(QPen(QColor('#cfd9ee'), 1.2)); painter.setBrush(QColor('#ffffff'))
        painter.drawRoundedRect(win, 11, 11)
        painter.setPen(Qt.PenStyle.NoPen)
        for i, color in enumerate(('#ff8a8a', '#f4c453', '#6fe3a5')):
            painter.setBrush(QColor(color)); painter.drawEllipse(QPointF(win.left() + 13 + i * 9, win.top() + 10), 2.6, 2.6)
        thumb = QRectF(win.left() + 10, win.top() + 19, win.width() - 20, win.height() - 29)
        grad = QLinearGradient(thumb.topLeft(), thumb.bottomRight())
        grad.setColorAt(0, QColor('#7fa5ff')); grad.setColorAt(1, QColor('#c3b3ff'))
        painter.setBrush(QBrush(grad)); painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(thumb, 7, 7)
        painter.setBrush(QColor(255, 255, 255, 60)); painter.drawEllipse(QPointF(thumb.center().x(), thumb.center().y() + 6), 20, 12)
        # rotating gear on the window corner
        gear_c = QPointF(win.right() - 4, win.top() + 4)
        angle = phase * math.pi * 2
        painter.save(); painter.translate(gear_c); painter.rotate(math.degrees(angle))
        painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor('#4f63d9'))
        for i in range(8):
            painter.save(); painter.rotate(i * 45); painter.drawRoundedRect(QRectF(-2, -15, 4, 8), 1.5, 1.5); painter.restore()
        painter.drawEllipse(QPointF(0, 0), 10, 10)
        painter.setBrush(QColor('#ffffff')); painter.drawEllipse(QPointF(0, 0), 4.2, 4.2)
        painter.restore()
        # update package
        pkg = QRectF(cx + 58, top + 14, 72, 86)
        painter.setPen(QPen(QColor(79, 99, 217, 120), 1.3)); painter.setBrush(QColor('#ffffff'))
        painter.drawRoundedRect(pkg, 12, 12)
        painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor('#eef2ff'))
        painter.drawRoundedRect(QRectF(pkg.left() + 12, pkg.top() + 26, pkg.width() - 24, 36), 7, 7)
        painter.setPen(QColor('#4f63d9'))
        font = QFont('Consolas'); font.setPointSizeF(10); font.setBold(True); painter.setFont(font)
        painter.drawText(QRectF(pkg.left() + 12, pkg.top() + 26, pkg.width() - 24, 36), Qt.AlignmentFlag.AlignCenter, 'ZIP')
        drop = (phase * 1.8) % 1.0
        ay = pkg.top() + 6 + drop * 13
        painter.setPen(QPen(QColor('#4f63d9'), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(pkg.center().x(), ay), QPointF(pkg.center().x(), ay + 11))
        arrow = QPainterPath(); arrow.moveTo(pkg.center().x() - 4.5, ay + 7); arrow.lineTo(pkg.center().x(), ay + 12); arrow.lineTo(pkg.center().x() + 4.5, ay + 7)
        painter.setBrush(Qt.BrushStyle.NoBrush); painter.drawPath(arrow)
        # progress bar
        track = QRectF(cx - 66, top + 101, 132, 6)
        painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor('#dbe4f5')); painter.drawRoundedRect(track, 3, 3)
        progress = min(1.0, (phase * 1.6) % 1.0 + 0.15)
        painter.setBrush(QColor('#4f63d9')); painter.drawRoundedRect(QRectF(track.left(), track.top(), max(6, track.width() * progress), track.height()), 3, 3)


class OnboardingOverlay(QWidget):
    """First-run tour: dimmed backdrop, spotlight cut-out, animated card."""

    STEPS = (
        ("选择素材，开始扫描", "从左侧选择本地素材目录并重新扫描。LocalFrame 只读取本地图片，不移动、不修改原文件；RAW 与 JPG / PSD 会自动使用同名预览。"),
        ("给照片打星和旗标", "在大图底部打星或标记保留 / 废弃：数字键 1–5 直接评分，按 0 清除，按 X 切换旗标；标注只写入本地索引。"),
        ("用筛选快速收窄范围", "点击漏斗按钮按文件名、≥N 星和「选择 / 排除」旗标组合筛选。鼠标停在星级上会展开右侧菜单，可反复切换包含或排除。"),
        ("右下角的格式按钮", "同一组照片有多个格式时，右下角会排列 RAW / JPG / PSD 等格式按钮：单击切换当前预览，双击用系统关联程序打开该格式的原文件。"),
        ("右上角的人脸按钮", "开启大图右上角的「人脸」按钮后，会检测当前照片的人脸并画出人脸框；点击人脸框即可命名并归入人物分组。批量扫描人物请使用左侧「人物」页面。"),
        ("在大图上框选人脸", "开启「人脸」后，也可以直接在照片上按住鼠标拖拽框住面部，松开即可保存并命名；RAW / JPG 等同源格式会共享人脸框。点击已有人脸框可修改名称，留空则删除该人脸框。"),
        ("人物分组与归档", "点击「人物」扫描并自动归组；可以锁定分组、手动框选命名，或把同一人物的照片归档到磁盘文件夹。"),
        ("设置与更新都在这里", "在「设置」里调整主题、动效和识别参数，也可以重新播放这份引导。拖入新版便携包即可更新，LocalFrameData 中的素材与标注会保留。"),
    )
    STEPS_EN = (
        ("Pick a folder and scan", "Choose a local folder on the left and scan. LocalFrame only reads your files and never moves or edits originals; RAW and JPG / PSD share previews."),
        ("Rate and flag photos", "Use the bottom bar to rate photos or mark Keep / Reject. Number keys 1–5 rate directly, 0 clears, X cycles flags; marks stay in the local index."),
        ("Narrow results with filters", "Use the funnel button to filter by filename, N+ stars, and include / exclude flags. Hover a star to open the fly-out and toggle include or exclude."),
        ("Format buttons at bottom right", "When a photo group has several formats, RAW / JPG / PSD buttons appear at the bottom right: click to switch previews, double-click to open that original in your system app."),
        ("Face button at top right", "Turn on Face at the top right of the large preview to detect faces in the current photo and draw boxes. Click a box to name it and add it to a people group. Use People for batch scanning."),
        ("Draw a face box on the photo", "With Face enabled, drag on the large photo to draw a box around a face, then release to save and name it. Matching RAW / JPG files share the same box. Click a box to rename it, or leave the name blank to delete it."),
        ("People groups and archiving", "Open People to scan and group faces automatically. Lock groups, draw and name faces manually, or archive one person's photos into a folder."),
        ("Settings and updates", "Change theme, motion and recognition settings in Settings, or replay this tour here. Drop a newer portable package to update while keeping LocalFrameData."),
    )

    def __init__(self, host):
        super().__init__(host.central)
        self.host = host
        self.en = getattr(host, 'language', 'zh') == 'en'
        self.steps = self.STEPS_EN if self.en else self.STEPS
        self.step_index = 0
        self.target_rect = QRect()
        self.phase = 0.0
        self._finished = False
        self.setObjectName('onboardingOverlay')
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setStyleSheet("""
            QFrame#guideCard { background: #ffffff; border: 1px solid #e2e7f1; border-radius: 20px; }
            QLabel#guideBadge { color: #5b6475; font-size: 12px; font-weight: 600; letter-spacing: 1px; background: transparent; }
            QLabel#guideTitle { color: #111827; font-size: 20px; font-weight: 800; background: transparent; }
            QLabel#guideBody { color: #1f2937; font-size: 13px; font-weight: 500; background: transparent; }
            QPushButton#guideClose { color: #dc2626; background: #fff5f5; border: 2px solid #ef4444; border-radius: 16px; font-size: 18px; font-weight: 800; min-width: 32px; max-width: 32px; min-height: 32px; max-height: 32px; padding: 0; }
            QPushButton#guideClose:hover { color: #ffffff; background: #ef4444; border-color: #dc2626; }
            QPushButton#guideSkip { color: #374151; background: transparent; border: 0; padding: 8px 10px; min-height: 20px; font-size: 13px; font-weight: 600; }
            QPushButton#guideSkip:hover { color: #111827; background: #f3f4f6; border-radius: 8px; }
            QPushButton#guideNext { color: #ffffff; background: #4f63d9; border: 1px solid #4f63d9; border-radius: 10px; padding: 8px 18px; min-height: 20px; font-size: 13px; font-weight: 700; }
            QPushButton#guideNext:hover { background: #3f52c4; border-color: #3f52c4; }
        """)
        self.card = QFrame(self)
        self.card.setObjectName('guideCard')
        self.card.setFixedWidth(420)
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(38)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(8, 12, 24, 110))
        self.card.setGraphicsEffect(shadow)
        outer = QVBoxLayout(self.card)
        outer.setContentsMargins(20, 14, 20, 18)
        outer.setSpacing(9)
        head = QHBoxLayout(); head.setContentsMargins(0, 0, 0, 0); head.setSpacing(8)
        self.badge_label = QLabel()
        self.badge_label.setObjectName('guideBadge')
        head.addWidget(self.badge_label); head.addStretch()
        self.close_button = GuideCloseButton()
        self.close_button.setObjectName('guideClose')
        self.close_button.setToolTip('关闭引导' if not self.en else 'Close tour')
        self.close_button.setAccessibleName('关闭新手引导' if not self.en else 'Close tour')
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(lambda: self.finish(True))
        head.addWidget(self.close_button)
        outer.addLayout(head)
        self.illustration = GuideIllustration(self.en)
        outer.addWidget(self.illustration)
        self.title_label = QLabel(); self.title_label.setObjectName('guideTitle'); self.title_label.setWordWrap(True)
        outer.addWidget(self.title_label)
        self.body_label = QLabel(); self.body_label.setObjectName('guideBody'); self.body_label.setWordWrap(True)
        self.body_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        outer.addWidget(self.body_label)
        footer = QHBoxLayout(); footer.setContentsMargins(0, 2, 0, 0); footer.setSpacing(10)
        self.dots = GuideDots(len(self.steps))
        footer.addWidget(self.dots)
        footer.addStretch()
        self.skip_button = QPushButton('跳过引导' if not self.en else 'Skip tour')
        self.skip_button.setObjectName('guideSkip'); self.skip_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.skip_button.clicked.connect(lambda: self.finish(True))
        footer.addWidget(self.skip_button)
        self.next_button = QPushButton('下一步' if not self.en else 'Next')
        self.next_button.setObjectName('guideNext'); self.next_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_button.clicked.connect(self.next_step)
        footer.addWidget(self.next_button)
        outer.addLayout(footer)
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)
        self.host.central.installEventFilter(self)
        self.set_step(0)
        if host.prefs.value('motion', 'full') != 'off':
            self._timer.start()

    def eventFilter(self, watched, event):
        if watched is getattr(self.host, 'central', None) and event.type() == QEvent.Type.Resize:
            self.setGeometry(self.host.central.rect())
            self._relayout()
        return False

    def _tick(self):
        if self._finished:
            return
        self.phase = (self.phase + 0.010) % 1.0
        self.illustration.set_phase(self.phase)
        self.update()

    def set_step(self, index):
        index = max(0, min(len(self.steps) - 1, int(index)))
        self.step_index = index
        title, body = self.steps[index]
        self.badge_label.setText(('Quick tour' if self.en else '新手引导') + f' · {index + 1} / {len(self.steps)}')
        self.title_label.setText(title)
        self.body_label.setText(body)
        self.body_label.setMinimumHeight(max(54, self.body_label.sizeHint().height()))
        self.dots.set_current(index)
        self.illustration.set_step(index)
        self.next_button.setText(('Get started' if self.en else '开始使用') if index == len(self.steps) - 1 else ('Next' if self.en else '下一步'))
        self.phase = 0.0
        self._relayout()
        self.update()

    def next_step(self):
        if self.step_index >= len(self.steps) - 1:
            self.finish(False)
        else:
            self.set_step(self.step_index + 1)

    def _relayout(self):
        if not hasattr(self.host, 'central'):
            return
        self.setGeometry(self.host.central.rect())
        self.target_rect = self.host._onboarding_target_rect(self.step_index)
        self.card.setFixedWidth(min(420, max(320, self.width() - 40)))
        self.card.layout().activate()
        hint = self.card.sizeHint()
        card_h = max(250, hint.height())
        self.card.setFixedHeight(card_h)
        cw, ch = self.card.width(), self.card.height()
        W, H = max(1, self.width()), max(1, self.height())
        margin, gap = 22, 18
        t = self.target_rect
        def clamp_x(x): return max(margin, min(W - cw - margin, int(x)))
        def clamp_y(y): return max(margin, min(H - ch - margin, int(y)))
        def overlaps(x, y):
            r = QRect(x, y, cw, ch)
            return bool(t.isValid() and not t.isEmpty() and r.intersects(t.adjusted(-6, -6, 6, 6)))
        candidates = []
        if t.isValid() and not t.isEmpty():
            candidates.append((clamp_x(t.center().x() - cw // 2), int(t.bottom() + gap)))
            candidates.append((clamp_x(t.center().x() - cw // 2), int(t.top() - gap - ch)))
            candidates.append((int(t.right() + gap), clamp_y(t.center().y() - ch // 2)))
            candidates.append((int(t.left() - gap - cw), clamp_y(t.center().y() - ch // 2)))
        candidates.append((clamp_x(W - cw - margin), clamp_y(H - ch - margin)))
        pos = None
        for x, y in candidates:
            if x < margin or y < margin or x + cw > W - margin + 1 or y + ch > H - margin + 1:
                continue
            if not overlaps(x, y):
                pos = (x, y); break
        if pos is None:
            pos = (clamp_x(W - cw - margin), clamp_y(H - ch - margin))
        self.card.move(*pos)
        self.card.raise_()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        full = QPainterPath()
        full.setFillRule(Qt.FillRule.OddEvenFill)
        full.addRect(QRectF(self.rect()))
        t = self.target_rect
        if t.isValid() and not t.isEmpty():
            full.addRoundedRect(QRectF(t), 16, 16)
        painter.fillPath(full, QColor(8, 12, 22, 172))
        if t.isValid() and not t.isEmpty():
            pulse = 0.5 + 0.5 * math.sin(self.phase * math.pi * 2)
            ring = QRectF(t).adjusted(0.5, 0.5, -0.5, -0.5)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(126, 149, 255, int(70 + 70 * pulse)), 7))
            painter.drawRoundedRect(ring.adjusted(-2, -2, 2, 2), 18, 18)
            painter.setPen(QPen(QColor(190, 204, 255, 235), 2.2))
            painter.drawRoundedRect(ring, 16, 16)
            # small corner ticks for a crisp spotlight frame
            painter.setPen(QPen(QColor('#ffffff'), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            ln = 12
            for corner, dx, dy in ((ring.topLeft(), 1, 1), (ring.topRight(), -1, 1), (ring.bottomLeft(), 1, -1), (ring.bottomRight(), -1, -1)):
                painter.drawLine(corner + QPointF(dx * 4, dy * 8), corner + QPointF(dx * 4, dy * (4 + ln)))
                painter.drawLine(corner + QPointF(dx * 8, dy * 4), corner + QPointF(dx * (4 + ln), dy * 4))
        painter.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if not self.card.geometry().contains(event.position().toPoint()):
                self.next_step()
                event.accept()
                return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.finish(True); event.accept(); return
        if event.key() in (Qt.Key.Key_Right, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.next_step(); event.accept(); return
        if event.key() == Qt.Key.Key_Left and self.step_index > 0:
            self.set_step(self.step_index - 1); event.accept(); return
        super().keyPressEvent(event)

    def finish(self, skipped=True):
        if self._finished:
            return
        self._finished = True
        self._timer.stop()
        try:
            self.host.central.removeEventFilter(self)
        except Exception:
            pass
        try:
            self.host.prefs.setValue('onboardingSeen', True)
            self.host.prefs.sync()
        except Exception:
            pass
        if getattr(self.host, '_onboarding_overlay', None) is self:
            self.host._onboarding_overlay = None
        self.hide()
        self.deleteLater()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__(); self.setWindowTitle(f'LocalFrame · 本地选片 · {APP_AUTHOR}'); self.resize(1400,900); self.setMinimumSize(1000,650)
        self.root=None; self.catalog=None; self.cards=[]; self.current_index=-1; self.file_index=0; self.cache={}; self.workers=[]; self.scan_generation=0; self.preview_generation=0
        self.prefs=QSettings(str(settings_path()), QSettings.Format.IniFormat)
        self._migrate_preferences()
        self.population = None; self.filter_cursor = None; self.visible_rows = []
        self.face_names_by_path = {}; self.face_group_records = []
        self.active_person_filter = None
        self.filter_rating = 0
        self.filter_rating_mode = ''
        self.filter_option_modes = {'keep': None, 'reject': None, 'unmarked': None}
        self.filter_star_threshold = 0
        self.filter_spec = ('', (0, '', ()), '')
        self.face_generation = 0; self.current_face_request = None; self.current_face_path = None; self.pending_face_name = None
        self.current_face_meta = None
        self.restore_selection = (None, None)
        self.list_timer = QTimer(self, singleShot=True)
        self.list_timer.timeout.connect(self._list_step)
        self.search_timer = QTimer(self, singleShot=True, interval=120)
        self.search_timer.timeout.connect(self.filter)
        self.language=self.prefs.value('language','zh')
        self._status_bar = TimedStatusBar()
        self.setStatusBar(self._status_bar)
        self._ui(); self.setWindowIcon(app_icon())
        self.setAcceptDrops(True)
        if hasattr(self, "central"): self.central.setAcceptDrops(True)
        app = QApplication.instance()
        if app is not None: app.installEventFilter(self)
        self._updating = False
        self._update_progress = None
        self._update_worker = None
        self.statusBar().hide()
        self.toast = ToastStack(self.central, getattr(self, "film_area", None))
        self._onboarding_overlay = None
        self._status_bar.messageRequested.connect(self._show_status_toast)
        self._shortcuts(); self.apply_preferences(); self.showMaximized()
        QTimer.singleShot(0, self._restore_film_height)
        QTimer.singleShot(80, self.animate_entrance)
        QTimer.singleShot(120,self._fit_sidebar_controls)
        self.statusBar().showMessage('选择本地素材目录；应用不联网，不修改图片原件。')
        self._restore_source_root()
        if not os.environ.get('LOCALFRAME_UI_TEST') and self.root and self.prefs.value('autoScan',True,type=bool): self.scan()
        elif not self.root and not os.environ.get('LOCALFRAME_SMOKE_TEST'):
            self.statusBar().showMessage('上次素材目录不可用；请在左侧重新选择。')
        if self._onboarding_auto_allowed() and not self.prefs.value('onboardingSeen', False, type=bool):
            QTimer.singleShot(900, self._maybe_show_startup_onboarding)
    def _ui(self):
        central=AmbientRoot(); self.central=central; base=QVBoxLayout(central); base.setContentsMargins(20,20,20,20); base.setSpacing(UI_TOKENS['space_3'])
        split=QSplitter(Qt.Orientation.Horizontal); self.main_splitter=split; split.setObjectName('mainSplitter'); split.setHandleWidth(10); split.setChildrenCollapsible(False)
        base.addWidget(split,1)
        sidebar=GlassFrame(); self.sidebar=sidebar; sidebar.setObjectName('sidebar'); outer_side=QVBoxLayout(sidebar); outer_side.setContentsMargins(UI_TOKENS['sidebar_pad'],UI_TOKENS['sidebar_pad'],UI_TOKENS['sidebar_pad'],UI_TOKENS['sidebar_pad']); outer_side.setSpacing(UI_TOKENS['space_2']); side=outer_side; sidebar.setMinimumWidth(232); sidebar.setMaximumWidth(460); sidebar.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Expanding)
        brand=QHBoxLayout(); brand.setSpacing(8); brand.setContentsMargins(0,0,0,4)
        self.brand_logo=QLabel(); self.brand_logo.setObjectName('brandLogo'); self.brand_logo.setFixedSize(32,32); self.brand_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        _brand_icon=app_icon()
        if not _brand_icon.isNull(): self.brand_logo.setPixmap(_brand_icon.pixmap(28,28))
        brand.addWidget(self.brand_logo,0,Qt.AlignmentFlag.AlignTop)
        brand_text=QVBoxLayout(); brand_text.setSpacing(1)
        title=QLabel('LocalFrame'); title.setObjectName('title'); title.setAccessibleName('LocalFrame 本地选片'); brand_text.addWidget(title); self.subtitle=QLabel('本地选片 · 源文件保持原位'); self.subtitle.setObjectName('muted'); brand_text.addWidget(self.subtitle); self.signature=QLabel(f'by {APP_AUTHOR}'); self.signature.setObjectName('muted'); self.signature.setAccessibleName('作者签名'); brand_text.addWidget(self.signature); brand.addLayout(brand_text,1); side.addLayout(brand)
        self.path_label=ElidedLabel('尚未选择素材目录'); self.path_label.setObjectName('muted'); self.path_label.setToolTip('当前扫描的本地素材根目录'); side.addWidget(self.path_label)
        self.choose_button=GlowButton('选择文件夹…'); self.choose_button.setObjectName('quiet'); self.choose_button.clicked.connect(self.choose_root); side.addWidget(self.choose_button)
        self.scan_button=GlowButton('重新扫描'); self.scan_button.setObjectName('primary'); self.scan_button.clicked.connect(self.scan); side.addWidget(self.scan_button)
        self.progress=QProgressBar(); self.progress.setRange(0,0); self.progress.hide(); side.addWidget(self.progress)
        side_scroll=QScrollArea(); self.side_scroll=side_scroll; side_scroll.setWidgetResizable(True); side_scroll.setFrameShape(QFrame.Shape.NoFrame); side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff); side.addWidget(side_scroll,1)
        sidebar_content=QWidget(); self.sidebar_content=sidebar_content; side_content=QVBoxLayout(sidebar_content); side_content.setContentsMargins(0,0,2,0); side_content.setSpacing(6); side_scroll.setWidget(sidebar_content); side=side_content
        self.navtitle=QLabel('浏览与标注'); self.navtitle.setObjectName('section'); side.addWidget(self.navtitle)
        self.nav_buttons=[]; self.nav_group=QButtonGroup(self); self.nav_group.setExclusive(True)
        nav_items=[('layout','图库',0),('grid','卡片网格',1),('people','人物',2)]
        for _icon_name,label,index in nav_items:
            button=QPushButton(label); button.setObjectName('navButton'); button.setCheckable(True); button.setCursor(Qt.CursorShape.PointingHandCursor)
            if index == 0:
                button.setToolTip('图库；仅有人物筛选时再次点击可取消人物筛选')
                button.clicked.connect(self.library_nav_clicked)
            elif index == 2:
                button.setToolTip('展开人物分组；底部可进入完整人物管理页')
                button.clicked.connect(self.show_person_nav)
            else:
                button.clicked.connect(lambda _=False,i=index:self.mode.setCurrentIndex(i))
            self.nav_group.addButton(button,index); self.nav_buttons.append(button); side.addWidget(button)
        self.people_nav_button = self.nav_buttons[2]
        self.person_popup = PersonNavPopup(self)
        self.person_popup.chosen.connect(self.filter_by_person_name)
        self.person_popup.openAll.connect(self.open_people_workspace)
        self.nav_indicator = SlidingNavIndicator(sidebar_content)
        self.nav_indicator.attach(self.nav_buttons)
        self.mode=QComboBox(); self.mode.addItems(['大图工作台','卡片网格','人物']); self.mode.currentIndexChanged.connect(self.set_mode); self.mode.setToolTip('切换素材浏览布局'); self.mode.setParent(sidebar); self.mode.hide()
        self.card_controls = QWidget(); side.addWidget(self.card_controls)
        card_layout = QVBoxLayout(self.card_controls); card_layout.setContentsMargins(0,10,0,0); card_layout.setSpacing(6)
        self.folder_title=QLabel('文件夹范围'); self.folder_title.setObjectName('section'); folder_head=QHBoxLayout(); folder_head.setContentsMargins(0,0,0,0); folder_head.setSpacing(6); folder_head.addWidget(self.folder_title); self.folder_help_button=make_help_button(self,'navigation',self.card_controls); folder_head.addWidget(self.folder_help_button); folder_head.addStretch(); card_layout.addLayout(folder_head)
        self.folder_scope = FolderTreeSelector(settings=self.prefs); self.folder_scope.setObjectName('scopeTree'); self.folder_scope.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff); self.folder_scope.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded); self.folder_scope.addItem("全部文件夹", ""); self.folder_scope.currentIndexChanged.connect(self._scope_changed); self.folder_scope.statusMessage.connect(lambda text:self.statusBar().showMessage(text,5000)); self.folder_scope.scanRequested.connect(self._activate_retained_root); self.folder_scope.setToolTip('按文件夹层级筛选；右键可新建文件夹、固定、复制路径或移除记录。'); card_layout.addWidget(self.folder_scope)
        self.search=QLineEdit(); self.search.setPlaceholderText('筛选文件名、扩展名、人物…'); self.search.textChanged.connect(self._search_changed)
        thumb_row=QFrame(); thumb_row.setObjectName('textSettingRow'); thumb_layout=QHBoxLayout(thumb_row); thumb_layout.setContentsMargins(10,4,10,4); thumb_layout.setSpacing(8)
        thumb_label=QLabel('缩略图尺寸'); thumb_label.setObjectName('textSettingLabel'); thumb_layout.addWidget(thumb_label); thumb_layout.addStretch()
        self.thumbsize=QComboBox(); self.thumbsize.addItems(['72 px','104 px','128 px','160 px']); self.thumbsize.setCurrentIndex({72:0,104:1,128:2,160:3}.get(int(self.prefs.value('thumbnail',104)),1)); self.thumbsize.currentIndexChanged.connect(lambda i:self.set_thumbnail_size((72,104,128,160)[i]) if i>=0 else None); self.thumbsize.setToolTip('调整胶片缩略图尺寸'); thumb_layout.addWidget(self.thumbsize); card_layout.addWidget(thumb_row)
        list_head=QHBoxLayout(); list_head.setContentsMargins(0,UI_TOKENS['space_3'],0,0); self.list_title=QLabel('素材卡片'); self.list_title.setObjectName('section'); list_head.addWidget(self.list_title); list_head.addStretch(); self.count_chip=QLabel('0 组'); self.count_chip.setObjectName('muted'); self._count_font=self.count_chip.font(); self._count_font.setFamily('Consolas'); self.count_chip.setFont(self._count_font); list_head.addWidget(self.count_chip); card_layout.addLayout(list_head)
        self.cards_view=QListWidget(); self.cards_view.setObjectName('filmView'); self.cards_view.currentRowChanged.connect(self._on_card); self.cards_view.setToolTip('方向键切换卡片；单击选中，双击不进入预览。'); self.cards_view.setItemDelegate(FilmCaptionDelegate(self.cards_view)); self.cards_view.setViewMode(QListWidget.ViewMode.IconMode); self.cards_view.setFlow(QListWidget.Flow.LeftToRight); self.cards_view.setWrapping(False); self.cards_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff); self.cards_view.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.cards_view.setUniformItemSizes(True)
        self.cards_view.setLayoutMode(QListWidget.LayoutMode.Batched)
        self.cards_view.setBatchSize(CATALOG_BATCH)
        self.group=QCheckBox('整组打标'); self.group.setChecked(True); self.group.setToolTip('关闭后只修改当前格式文件'); card_layout.addWidget(self.group)
        card_layout.addSpacing(UI_TOKENS['space_3'])
        self.person_title=QLabel('人物匹配'); self.person_title.setObjectName('section'); person_head=QHBoxLayout(); person_head.setContentsMargins(0,0,0,0); person_head.setSpacing(6); person_head.addWidget(self.person_title); self.person_help_button=make_help_button(self,'people',self.card_controls); person_head.addWidget(self.person_help_button); person_head.addStretch(); card_layout.addLayout(person_head)
        self.person=QLineEdit(); self.person.setPlaceholderText('输入姓名，匹配当前照片人脸'); self.person.returnPressed.connect(self.save_person); card_layout.addWidget(self.person)
        self.save_person_button=GlowButton('匹配人脸'); self.save_person_button.setObjectName('primary'); self.save_person_button.clicked.connect(self.save_person); card_layout.addWidget(self.save_person_button)
        self.batch_person_button=GlowButton('旧版目录标签批量…'); self.batch_person_button.setObjectName('quiet'); self.batch_person_button.clicked.connect(self.batch_person); self.batch_person_button.hide(); card_layout.addWidget(self.batch_person_button)
        card_layout.addStretch(1)
        self._fit_scope_height()
        self.settings_button=QPushButton('设置'); self.settings_button.setObjectName('navButton'); self.settings_button.setCursor(Qt.CursorShape.PointingHandCursor); self.settings_button.clicked.connect(self.open_settings); outer_side.addWidget(self.settings_button)
        split.addWidget(sidebar)
        workspace=QWidget(); work=QVBoxLayout(workspace); work.setContentsMargins(0,0,0,0); work.setSpacing(UI_TOKENS['space_2'])
        preview_panel=GlassFrame(); self.preview_panel=preview_panel; preview_panel.setObjectName('panel'); preview_grid=QGridLayout(preview_panel); preview_grid.setContentsMargins(0,0,0,0); preview_grid.setSpacing(0)
        self.preview=QLabel('选择卡片显示预览'); self.preview.setObjectName('preview'); self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter); self.preview.setMinimumHeight(230); self.preview.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Ignored); self.preview.installEventFilter(self); preview_grid.addWidget(self.preview,0,0)
        self.face_overlay=FaceBoxOverlay(self.preview)
        self.face_overlay.facePicked.connect(self.name_face)
        self.face_overlay.faceDrawn.connect(self.draw_manual_face)
        self.face_overlay.hide()
        preview_top=QFrame(); preview_top.setObjectName('previewTopBar'); preview_head=QHBoxLayout(preview_top); preview_head.setContentsMargins(16,14,16,0)
        self.workbench_help_button=make_help_button(self,'workbench',preview_top); preview_head.addWidget(self.workbench_help_button); preview_head.addStretch()
        self.face_button=GlowButton('人脸'); self.face_button.setObjectName('quiet'); self.face_button.setCheckable(True); self.face_button.setChecked(bool(self.prefs.value('facesEnabled',False,type=bool))); self.face_button.setToolTip('检测并框出当前大图中的人脸；点击人脸框可命名归组。批量扫描请使用左侧“人物”页面。'); self.face_button.toggled.connect(self.toggle_current_faces); preview_head.addWidget(self.face_button)
        self.fit_button=GlowButton('适应'); self.fit_button.setCheckable(True); self.fit_button.setToolTip('适应：完整显示照片；填充：裁切铺满'); self.fit_button.clicked.connect(self.toggle_fit); preview_head.addWidget(self.fit_button)
        full=GlowButton('全屏预览  F'); full.setObjectName('quiet'); full.clicked.connect(self.fullscreen); preview_head.addWidget(full); preview_grid.addWidget(preview_top,0,0,alignment=Qt.AlignmentFlag.AlignTop)
        preview_overlay=QFrame(); preview_overlay.setObjectName('previewOverlay'); self.media_overlay=preview_overlay; strip=QHBoxLayout(preview_overlay); strip.setContentsMargins(18,22,18,14); strip.setSpacing(10)
        self.rating_buttons=[]; self.rating_group=QButtonGroup(self); self.rating_group.setExclusive(False)
        for n in range(1,6):
            b=GlowButton(); b.setObjectName('star'); b.setCheckable(True); b.setFocusPolicy(Qt.FocusPolicy.StrongFocus); b.setToolTip(f'{n}星' if self.language=='zh' else f'{n} star'); self.rating_group.addButton(b,n); self.rating_buttons.append(b); b.clicked.connect(lambda checked=False,v=n:self.rating(v)); strip.addWidget(b)
        self.keep_button=GlowButton(); self.keep_button.setObjectName('keepFlag'); self.keep_button.setCheckable(True); self.keep_button.setToolTip('保留；再点一次取消'); self.keep_button.clicked.connect(lambda:self.set_flag('keep')); strip.addWidget(self.keep_button)
        self.reject_button=GlowButton(); self.reject_button.setObjectName('rejectFlag'); self.reject_button.setCheckable(True); self.reject_button.setToolTip('废弃；再点一次取消'); self.reject_button.clicked.connect(lambda:self.set_flag('reject')); strip.addWidget(self.reject_button)
        self.filter_button=QPushButton(); self.filter_button.setObjectName('overlayIconButton'); self.filter_button.setToolTip('筛选文件名、星级、旗标'); self.filter_button.setCursor(Qt.CursorShape.PointingHandCursor); self.filter_button.clicked.connect(self._toggle_filter_popover); strip.addWidget(self.filter_button,0)
        separator=QFrame(); separator.setObjectName('vsep'); separator.setFixedWidth(1); strip.addWidget(separator)
        self.heading=ElidedLabel('选择一组素材'); self.heading.setObjectName('overlayFileName'); self.heading.setMinimumWidth(120); strip.addWidget(self.heading,1)
        self.format_label=QLabel('文件类型'); self.format_label.setObjectName('muted'); self.format_label.hide(); strip.addWidget(self.format_label)
        self.files=FormatButtons(); self.files.currentIndexChanged.connect(self._on_file); self.files.fileActivated.connect(self.open_format_file_external); self.files.setToolTip('单击切换格式；双击用系统关联程序打开当前文件'); strip.addWidget(self.files,0)
        self.filter_popover=QFrame(self, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint); self.filter_popover.setObjectName('filterPopover'); self.filter_popover.setFixedWidth(FILTER_PANEL_WIDTH); self.filter_popover.hide(); self.filter_popover.installEventFilter(self)
        filter_root=QHBoxLayout(self.filter_popover); filter_root.setContentsMargins(12,12,12,12); filter_root.setSpacing(FILTER_FLYOUT_GAP)
        filter_panel=QVBoxLayout(); filter_panel.setContentsMargins(0,0,0,0); filter_panel.setSpacing(8); filter_root.addLayout(filter_panel,0)
        filter_head=QHBoxLayout(); filter_head.setContentsMargins(0,0,0,0); filter_head.setSpacing(6)
        filter_title=QLabel('筛选素材'); filter_title.setObjectName('section'); filter_head.addWidget(filter_title)
        self.filter_help_button=make_help_button(self,'filter',self.filter_popover); filter_head.addWidget(self.filter_help_button); filter_head.addStretch()
        filter_panel.addLayout(filter_head)
        filter_panel.addWidget(self.search)

        rating_head=QHBoxLayout(); rating_head.setContentsMargins(0,2,0,0); rating_head.setSpacing(6)
        self.filter_rating_title=QLabel('星级（≥ N 星）'); self.filter_rating_title.setObjectName('section'); rating_head.addWidget(self.filter_rating_title)
        rating_head.addStretch()
        self.filter_rating_summary=QLabel('全部'); self.filter_rating_summary.setObjectName('muted'); rating_head.addWidget(self.filter_rating_summary)
        filter_panel.addLayout(rating_head)
        rating_row=QHBoxLayout(); rating_row.setContentsMargins(0,0,0,0); rating_row.setSpacing(4)
        self.filter_rating_buttons=[]
        for n in range(1,6):
            star=QPushButton('☆'); star.setObjectName('filterStar'); star.setCursor(Qt.CursorShape.PointingHandCursor); star.setFixedSize(30,30); star.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            star.setToolTip(f'悬停并选择 ≥ {n} 星筛选'); star.installEventFilter(self)
            star.clicked.connect(lambda _=False, value=n: self._show_filter_star_menu(value))
            self.filter_rating_buttons.append(star); rating_row.addWidget(star)
        rating_row.addStretch(); filter_panel.addLayout(rating_row)

        self.filter_options_title=QLabel('标记筛选'); self.filter_options_title.setObjectName('section'); filter_panel.addWidget(self.filter_options_title)
        self.filter_option_labels={}; self.filter_option_buttons={}
        for key, label in (('keep','保留'),('reject','废弃'),('unmarked','未标记')):
            option_row=QHBoxLayout(); option_row.setContentsMargins(0,0,0,0); option_row.setSpacing(6)
            option_label=QLabel(label); option_label.setMinimumWidth(48); self.filter_option_labels[key]=option_label; option_row.addWidget(option_label)
            for mode, text in (('include','选择'),('exclude','排除')):
                button=QPushButton(text); button.setObjectName('filterOptionButton'); button.setProperty('mode',mode); button.setCheckable(True); button.setCursor(Qt.CursorShape.PointingHandCursor); button.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
                button.clicked.connect(lambda _=False, k=key, m=mode: self._option_filter_clicked(k,m))
                self.filter_option_buttons[(key,mode)]=button; option_row.addWidget(button,1)
            filter_panel.addLayout(option_row)
        self.filter_reset_button=QPushButton('重置筛选'); self.filter_reset_button.setObjectName('filterResetButton'); self.filter_reset_button.setCursor(Qt.CursorShape.PointingHandCursor); self.filter_reset_button.clicked.connect(self.reset_filters)
        filter_panel.addWidget(self.filter_reset_button)

        self.filter_divider=QFrame(); self.filter_divider.setObjectName('filterDivider'); self.filter_divider.setFixedWidth(1); self.filter_divider.hide(); filter_root.addWidget(self.filter_divider,0)
        self.filter_star_flyout=QFrame(); self.filter_star_flyout.setObjectName('filterStarFlyout'); self.filter_star_flyout.setFixedWidth(FILTER_FLYOUT_WIDTH); self.filter_star_flyout.hide(); filter_root.addWidget(self.filter_star_flyout,0)
        flyout_layout=QVBoxLayout(self.filter_star_flyout); flyout_layout.setContentsMargins(0,0,0,0); flyout_layout.setSpacing(8)
        self.filter_flyout_title=QLabel('星级筛选'); self.filter_flyout_title.setObjectName('section'); flyout_layout.addWidget(self.filter_flyout_title)
        self.filter_star_include_button=QPushButton('选择：≥ 1 星'); self.filter_star_include_button.setObjectName('filterFlyoutAction'); self.filter_star_include_button.setProperty('action','include'); self.filter_star_include_button.setCheckable(True); self.filter_star_include_button.setCursor(Qt.CursorShape.PointingHandCursor); self.filter_star_include_button.clicked.connect(lambda: self._apply_filter_star_menu('include')); flyout_layout.addWidget(self.filter_star_include_button)
        self.filter_star_exclude_button=QPushButton('排除：≥ 1 星'); self.filter_star_exclude_button.setObjectName('filterFlyoutAction'); self.filter_star_exclude_button.setProperty('action','exclude'); self.filter_star_exclude_button.setCheckable(True); self.filter_star_exclude_button.setCursor(Qt.CursorShape.PointingHandCursor); self.filter_star_exclude_button.clicked.connect(lambda: self._apply_filter_star_menu('exclude')); flyout_layout.addWidget(self.filter_star_exclude_button)
        self.filter_flyout_hint=QLabel(); self.filter_flyout_hint.setObjectName('filterFlyoutHint'); self.filter_flyout_hint.setWordWrap(True); flyout_layout.addWidget(self.filter_flyout_hint)
        self.filter_star_clear_button=QPushButton('清除星级筛选'); self.filter_star_clear_button.setObjectName('filterResetButton'); self.filter_star_clear_button.setCursor(Qt.CursorShape.PointingHandCursor); self.filter_star_clear_button.clicked.connect(self._clear_filter_star_menu); flyout_layout.addWidget(self.filter_star_clear_button); flyout_layout.addStretch(1)
        self.filter_star_hide_timer=QTimer(self, singleShot=True, interval=160); self.filter_star_hide_timer.timeout.connect(self._collapse_filter_star_menu_if_outside)
        self._retranslate_filter_ui()
        preview_grid.addWidget(preview_overlay,0,0,alignment=Qt.AlignmentFlag.AlignBottom); work.addWidget(preview_panel,1)
        self.film_area=QWidget(); self.film_area_layout=QVBoxLayout(self.film_area); self.film_area_layout.setContentsMargins(0,0,0,0); self.film_area_layout.setSpacing(UI_TOKENS['space_1'])
        film_head=QHBoxLayout(); self.film_title=QLabel('胶片带'); self.film_title.setObjectName('section'); film_head.addWidget(self.film_title); film_head.addStretch(); self.film_toggle=GlowButton('收起'); self.film_toggle.setObjectName('quiet'); self.film_toggle.setCheckable(True); self.film_toggle.clicked.connect(self.toggle_filmstrip); film_head.addWidget(self.film_toggle); self.film_area_layout.addLayout(film_head); self.film_head_layout=film_head
        self.filmstrip_frame=GlassFrame(); self.filmstrip_frame.setObjectName('panel'); film_layout=QHBoxLayout(self.filmstrip_frame); film_layout.setContentsMargins(12,8,12,8); film_layout.setSpacing(8)
        self.film_left=QPushButton('‹'); self.film_left.setObjectName('filmArrow'); self.film_left.setAccessibleName('上一组胶片'); self.film_left.setCursor(Qt.CursorShape.PointingHandCursor); self.film_left.clicked.connect(lambda:self.scroll_film(-1)); film_layout.addWidget(self.film_left,0,Qt.AlignmentFlag.AlignVCenter)
        film_layout.addWidget(self.cards_view,1)
        self.film_right=QPushButton('›'); self.film_right.setObjectName('filmArrow'); self.film_right.setAccessibleName('下一组胶片'); self.film_right.setCursor(Qt.CursorShape.PointingHandCursor); self.film_right.clicked.connect(lambda:self.scroll_film(1)); film_layout.addWidget(self.film_right,0,Qt.AlignmentFlag.AlignVCenter)
        self.film_layout=film_layout; self.film_area_layout.addWidget(self.filmstrip_frame,1)
        self.film_splitter=QSplitter(Qt.Orientation.Vertical); self.film_splitter.setChildrenCollapsible(False); self.film_splitter.setHandleWidth(8); self.film_splitter.addWidget(preview_panel); self.film_splitter.addWidget(self.film_area); self.film_splitter.setStretchFactor(0,4); self.film_splitter.setStretchFactor(1,0); self.film_splitter.splitterMoved.connect(self._remember_film_height); self.film_splitter.setSizes([650,220]); work.addWidget(self.film_splitter,1); self.work_layout=work
        self.workspace_stack = QStackedWidget(); self.workspace_stack.addWidget(workspace)
        self.people = PeopleView(self); self.workspace_stack.addWidget(self.people)
        self.people.toggle.toggled.connect(self.face_button.setChecked)
        split.addWidget(self.workspace_stack); split.setSizes([self._preferred_sidebar_width(),1120]); split.setStretchFactor(0,0); split.setStretchFactor(1,1); split.setCollapsible(0,False); split.setCollapsible(1,False); split.splitterMoved.connect(self._remember_sidebar_width); self.setCentralWidget(central); self._set_view_mode(0)
        QTimer.singleShot(0, self._restore_sidebar_width)
        for section_label in self.findChildren(QLabel):
            if section_label.objectName() == 'section':
                section_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.rescan_action=QAction('重新扫描',self); self.rescan_action.setShortcut('Ctrl+R'); self.rescan_action.setShortcutContext(Qt.ShortcutContext.WindowShortcut); self.rescan_action.triggered.connect(self.scan); self.addAction(self.rescan_action)
        self.settings_action=QAction('设置',self)

    def open_settings(self):
        self.settings_dialog=SettingsDialog(self)
        try: self.settings_dialog.exec()
        finally:
            if self.prefs is self.settings_dialog.draft: self.prefs=self.settings_dialog.draft.saved

    def _migrate_preferences(self):
        if os.environ.get("LOCALFRAME_UI_TEST"): return
        try:
            legacy=QSettings("LocalFrame", "LocalFrame")
            legacy.sync()
            if legacy.status() != QSettings.Status.NoError: return
            existing=set(self.prefs.allKeys())
            for key in legacy.allKeys():
                if key not in existing: self.prefs.setValue(key, legacy.value(key))
            if self.prefs.status() == QSettings.Status.NoError: self.prefs.sync()
        except (OSError, RuntimeError):
            pass

    def _restore_source_root(self):
        if os.environ.get("LOCALFRAME_UI_TEST"):
            self.root=None
            return
        try:
            from archive_core import is_network_path
            saved=self.prefs.value("lastRoot", "")
            legacy=Path(os.environ.get("LOCALAPPDATA",Path.home()))/"LocalFrame"/"settings.txt"
            legacy_value=legacy.read_text(encoding="utf8").strip() if legacy.is_file() else ""
            if not saved: saved=legacy_value
            p=Path(saved).expanduser() if saved else None
            self.root=p.resolve() if p and p.is_dir() and not is_network_path(p) else None
        except OSError: self.root=None
        if self.root and legacy_value and Path(legacy_value).expanduser().resolve()==self.root:
            if self.prefs.value("lastRoot", "") or self._save_source_root(self.root):
                remove_legacy_root_file(legacy,self.root)

    def _save_source_root(self, path):
        self.prefs.setValue("lastRoot", str(path))
        self.prefs.sync()
        return self.prefs.status() == QSettings.Status.NoError

    def _fit_sidebar_controls(self):
        narrow=self.sidebar.width()<330
        self.subtitle.setWordWrap(narrow); self.choose_button.setMinimumWidth(0); self.scan_button.setMinimumWidth(0); self.settings_button.setMinimumWidth(0)
        self._sync_nav_indicator()

    def _preferred_sidebar_width(self):
        try:
            width = int(self.prefs.value('sidebarWidth', 280))
        except (TypeError, ValueError):
            width = 280
        return max(self.sidebar.minimumWidth(), min(self.sidebar.maximumWidth(), width))

    def _restore_sidebar_width(self):
        if not hasattr(self, 'main_splitter'):
            return
        total = max(1, self.main_splitter.width())
        width = min(self._preferred_sidebar_width(), max(232, total - 420))
        self.main_splitter.setSizes([width, max(1, total - self.main_splitter.handleWidth() - width)])
        self._sync_nav_indicator()

    def _remember_sidebar_width(self, _position, index):
        if index != 0 or not hasattr(self, 'sidebar'):
            return
        width = self.sidebar.width()
        if self.sidebar.minimumWidth() <= width <= self.sidebar.maximumWidth():
            self.prefs.setValue('sidebarWidth', width)

    def _sync_nav_indicator(self):
        if hasattr(self, 'nav_indicator'):
            self.nav_indicator.sync_to_checked(animate=False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self._sync_nav_indicator)
        if hasattr(self, "toast"):
            QTimer.singleShot(0, lambda: self.toast.relayout(animate=False))

    def _show_status_toast(self, text, timeout=0):
        if timeout and timeout > 0:
            duration = max(1800, min(int(timeout), 6000))
        else:
            duration = 2800
        self.toast.show_message(text, duration)

    def show_toast(self, text, duration=3200):
        self.toast.show_message(text, duration)

    def set_thumbnail_size(self,value):
        self.prefs.setValue('thumbnail',int(value)); self.prefs.sync()
        if self.mode.currentIndex()==0: size_filmstrip(self.cards_view,self.filmstrip_frame,int(value)); self.cards_view.viewport().update()

    def _sidebar_row(self, name, control):
        row=QFrame(); row.setObjectName('sidebarRow'); row.setMinimumHeight(UI_TOKENS['size_control'])
        layout=QHBoxLayout(row); layout.setContentsMargins(10,3,10,3); layout.setSpacing(10)
        icon=LineLabel(name, UI_TOKENS['size_icon'])
        layout.addWidget(icon,0,Qt.AlignmentFlag.AlignVCenter); layout.addWidget(control,1,Qt.AlignmentFlag.AlignVCenter)
        return row

    def _sidebar_section(self, title, gap=True):
        label=QLabel(title); label.setObjectName('section')
        return label

    def face_library_settings(self):
        """Map user-facing sliders to FaceLibrary's internal cosine settings."""
        precision = max(0, min(100, int(self.prefs.value("facePrecision", 50)))) / 100.0
        clothing = max(0, min(100, int(self.prefs.value("clothingStrength", 50)))) / 100.0
        shift = (precision - 0.5) * 0.18
        return {
            "named_threshold": min(0.85, max(0.25, 0.52 + shift)),
            "unknown_threshold": min(0.92, max(0.32, 0.56 + shift)),
            "merge_threshold": min(0.85, max(0.28, 0.55 + shift)),
            "clothing_bonus": 0.20 * clothing,
            "clothing_match": 0.95 - 0.20 * clothing,
        }

    def apply_preferences(self):
        self.language=self.prefs.value('language','zh')
        theme=self.prefs.value('theme','auto')
        if theme=='auto':
            scheme=QApplication.styleHints().colorScheme()
            dark=scheme==Qt.ColorScheme.Dark
        else: dark=theme=='dark'
        accent=self.prefs.value('accent','#586fe8'); glass=int(self.prefs.value('glass',55))
        app=QApplication.instance(); app.setStyleSheet(build_style(dark,accent,glass))
        caption=window_color(dark)
        self.setStyleSheet(f"QMainWindow {{ background: {caption}; }} QMenuBar {{ background: transparent; }}")
        self._apply_native_titlebar_color(dark)
        self._dark_theme=dark; self._accent=accent
        set_motion_enabled(self.prefs.value('motion','full') == 'full')
        for nav_list in (getattr(self, 'folder_scope', None), getattr(getattr(self, 'people', None), 'groups', None)):
            if nav_list is not None and hasattr(nav_list, 'set_accent'):
                nav_list.set_accent(QColor(accent))
        if hasattr(self, 'nav_indicator'):
            self.nav_indicator.set_accent(QColor(accent))
        if hasattr(self, "central"):
            self.central.set_theme(dark, accent)
        if hasattr(self, "toast"):
            self.toast.configure_theme(accent, dark)
        self.setWindowTitle(('LocalFrame · Photo culling' if self.language=='en' else 'LocalFrame · 本地选片'))
        self.cards_view.itemDelegate().marker_color = QColor(accent)
        self.settings_button.ensurePolished()
        # Preview action icons sit on the dark bottom scrim in both themes,
        # so they always use light ink rather than the current theme text.
        ink = QColor('#f5f7ff')
        star = line_icon('star', ink, QColor('#f4c453'))
        for button in self.rating_buttons:
            button.setIcon(star)
        self.keep_button.setIcon(line_icon('keep', ink, QColor('#6fe3a5')))
        self.reject_button.setIcon(line_icon('reject', ink, QColor('#ff8a8a')))
        if hasattr(self, 'filter_button'):
            self.filter_button.setIcon(line_icon('filter', ink))
            self.filter_button.setIconSize(QSize(16, 16))
            self._update_filter_button()
        if hasattr(self,'thumbsize'):
            self.thumbsize.blockSignals(True); self.thumbsize.setCurrentIndex({72:0,104:1,128:2,160:3}.get(int(self.prefs.value('thumbnail',104)),1)); self.thumbsize.blockSignals(False)
        dialog=getattr(self,"settings_dialog",None)
        if dialog is not None and dialog.isVisible(): dialog._refresh_swatch_borders(dark)
        if hasattr(self,'fit_button'):
            self.fit_button.setChecked(self.prefs.value('fitMode','fit')=='fill')
            self.fit_button.setText(('Fill' if self.fit_button.isChecked() else 'Fit') if self.language=='en' else ('填充' if self.fit_button.isChecked() else '适应'))
        if hasattr(self,'cards_view') and self.mode.currentIndex()==0:
            thumb=int(self.prefs.value('thumbnail',104))
            size_filmstrip(self.cards_view,self.filmstrip_frame,thumb)
            self.cards_view.viewport().update()
        self.path_label.setText(str(self.root) if self.root else ('No source folder selected' if self.language=='en' else '尚未选择素材目录'))
        self._update_preview_background()
        self._apply_panel_shadows()
        self._update_texts()
        self._shortcuts()
        current=self.current_card()
        if current and current.files and str(current.files[self.file_index].path) in self.cache:
            self.show_pix(self.preview,self.cache[str(current.files[self.file_index].path)])

    def _update_preview_background(self):
        if hasattr(self,'preview'):
            color=window_color(getattr(self,'_dark_theme',False))
            self.preview.setStyleSheet(f"QLabel#preview {{ background: {color}; border-radius: {UI_TOKENS['radius_large']}px; }}")

    def _apply_native_titlebar_color(self,dark):
        if sys.platform!='win32': return
        try:
            import ctypes
            from ctypes import wintypes
            hwnd=int(self.winId()); user32=ctypes.windll.user32; dwm=ctypes.windll.dwmapi
            dark_value=wintypes.DWORD(1 if dark else 0)
            for attribute in (20,19):
                if dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd),attribute,ctypes.byref(dark_value),ctypes.sizeof(dark_value))==0: break
            rgb=QColor(window_color(dark)); caption_color=wintypes.DWORD(rgb.red() | (rgb.green()<<8) | (rgb.blue()<<16))
            dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd),35,ctypes.byref(caption_color),ctypes.sizeof(caption_color))
            text=QColor('#eeeeee' if dark else '#1f2637'); caption_text=wintypes.DWORD(text.red() | (text.green()<<8) | (text.blue()<<16))
            dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd),36,ctypes.byref(caption_text),ctypes.sizeof(caption_text))
        except Exception:
            pass

    def _apply_panel_shadows(self):
        return

    def _update_texts(self):
        if not hasattr(self,'settings_button'):return
        en=self.language=='en'; self.settings_button.setText('Settings' if en else '设置')
        self.choose_button.setText('Choose folder…' if en else '选择文件夹…'); self.scan_button.setText('Rescan' if en else '重新扫描')
        self.rescan_action.setText('Rescan' if en else '重新扫描'); self.settings_action.setText('Settings' if en else '设置')
        self.thumbsize.setToolTip('Filmstrip thumbnail size' if en else '调整胶片缩略图尺寸')
        self.subtitle.setText('Local photo culling · source files stay untouched' if en else '本地选片 · 源文件保持原位')
        self.navtitle.setText('Browse & rate' if en else '浏览与标注'); self.list_title.setText('Photo groups' if en else '素材卡片'); self.person_title.setText('Face match' if en else '人物匹配'); self.folder_title.setText('Folders' if en else '文件夹范围')
        self.choose_button.setText('Choose folder…' if en else '选择文件夹…'); self.scan_button.setText('Rescan' if en else '重新扫描'); self.settings_button.setText('Settings' if en else '设置')
        self.path_label.setText(str(self.root) if self.root else ('No source folder selected' if en else '尚未选择素材目录'))
        self.search.setPlaceholderText('Filter name, extension, person…' if en else '筛选文件名、扩展名、人物…')
        if self.folder_scope.item(0) is not None: self.folder_scope.addItem("All folders" if en else "全部文件夹", "")
        self.folder_scope.setAccessibleName("Folder scope" if en else "文件夹范围")
        self._retranslate_filter_ui()
        self.film_toggle.setText(('Show filmstrip' if en else '展开胶片带') if self.filmstrip_frame.isHidden() else ('Hide filmstrip' if en else '收起'))
        self.film_title.setText('Filmstrip' if en else '胶片带')
        old_mode=self.mode.currentIndex(); self.mode.blockSignals(True); self.mode.clear(); self.mode.addItems(['Large preview','Grid','People'] if en else ['大图工作台','卡片网格','人物']); self.mode.setCurrentIndex(max(0, min(2, old_mode))); self.mode.blockSignals(False)
        nav_names = ['Library','Grid','People'] if en else ['图库','卡片网格','人物']
        for i, button in enumerate(getattr(self, 'nav_buttons', [])):
            if i < len(nav_names): button.setText(nav_names[i])
        self.fit_button.setText(('Fill' if self.fit_button.isChecked() else 'Fit') if en else ('填充' if self.fit_button.isChecked() else '适应'))
        if not self.current_card():self.heading.setText('Choose a group' if en else '选择一组素材')
        self.group.setText('Apply marks to whole group' if en else '整组打标')
        self.person.setPlaceholderText('Type a name to match faces in this photo' if en else '输入姓名，匹配当前照片人脸')
        self.save_person_button.setText('Match face' if en else '匹配人脸')
        for n, button in enumerate(self.rating_buttons, 1):
            label = (f'{n} star' if n == 1 else f'{n} stars') if en else f'{n} 星'
            button.setToolTip(label)
            button.setAccessibleName(label)
        self.keep_button.setAccessibleName('Keep' if en else '保留')
        self.reject_button.setAccessibleName('Reject' if en else '废弃')
        for control, english, chinese in ((self.mode, 'View mode', '浏览布局'), (self.search, 'Search photos', '搜索素材'),
                                         (self.thumbsize, 'Thumbnail size', '缩略图大小')):
            control.setAccessibleName(english if en else chinese)
        self.navtitle.setText('Browse' if en else '浏览与标注')
        self.keep_button.setToolTip('Keep; click again to clear' if en else '保留；再点一次取消')
        self.format_label.setText('File type' if en else '文件类型')
        self.reject_button.setToolTip('Reject; click again to clear' if en else '废弃；再点一次取消')
        help_tip = 'Open tutorial' if en else '查看使用教程'
        for attr in ('folder_help_button', 'person_help_button', 'workbench_help_button', 'filter_help_button'):
            button = getattr(self, attr, None)
            if button is not None:
                button.setToolTip(help_tip)
                button.setAccessibleName(help_tip)
        people = getattr(self, 'people', None)
        button = getattr(people, 'title_help_button', None) if people is not None else None
        if button is not None:
            button.setToolTip(help_tip)
            button.setAccessibleName(help_tip)

    def toggle_fit(self, *_):
        self.prefs.setValue('fitMode','fill' if self.fit_button.isChecked() else 'fit')
        self.fit_button.setText('填充' if self.fit_button.isChecked() and self.language=='zh' else 'Fill' if self.fit_button.isChecked() else 'Fit' if self.language=='en' else '适应')
        self.load_preview()

    def _remember_film_height(self, *_):
        if not self.film_toggle.isChecked() and self.mode.currentIndex() == 0:
            self.prefs.setValue("filmstripHeight", self.film_splitter.sizes()[1])
        if hasattr(self, "toast"):
            QTimer.singleShot(0, lambda: self.toast.relayout(animate=True))

    def _restore_film_height(self):
        if self.mode.currentIndex() != 0: return
        collapsed = self.film_toggle.isChecked()
        height = self.film_area.minimumSizeHint().height() if collapsed else self.prefs.value("filmstripHeight", 220, type=int)
        available = self.film_splitter.height() - self.film_splitter.handleWidth()
        self.film_splitter.setSizes([max(1, available - height), height])

    def scroll_film(self, direction):
        bar = self.cards_view.horizontalScrollBar()
        step = max(160, int(bar.pageStep() * 0.82))
        bar.setValue(bar.value() + direction * step)

    def toggle_filmstrip(self,checked):
        self.filmstrip_frame.setVisible(not checked)
        self.film_splitter.handle(1).setEnabled(not checked)
        self._restore_film_height()
        if hasattr(self, "toast"):
            QTimer.singleShot(0, lambda: self.toast.relayout(animate=True))
        self.film_toggle.setText(('Show filmstrip' if self.language=='en' else '展开胶片带') if checked else ('Hide filmstrip' if self.language=='en' else '收起'))

    def animate_entrance(self):
        if self.prefs.value("motion", "full") != "full" or self.preview_panel.isHidden():
            return
        panel = self.preview_panel
        effect = QGraphicsOpacityEffect(panel)
        panel.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", effect)
        animation.setDuration(160)
        animation.setStartValue(0.8)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.finished.connect(lambda: panel.setGraphicsEffect(None))
        animation.start()

    def _onboarding_auto_allowed(self):
        if os.environ.get('LOCALFRAME_UI_TEST') or os.environ.get('LOCALFRAME_SMOKE_TEST'):
            return False
        if os.environ.get('QT_QPA_PLATFORM', '').lower() == 'offscreen':
            return False
        app = QApplication.instance()
        if app is not None and 'UITest' in (app.applicationName() or ''):
            return False
        return True

    def _maybe_show_startup_onboarding(self):
        if getattr(self, 'closing', False) or getattr(self, '_onboarding_overlay', None) is not None:
            return
        if not self.prefs.value('onboardingSeen', False, type=bool):
            self.show_onboarding()

    def _onboarding_target_rect(self, step):
        central = getattr(self, 'central', None)
        if central is None:
            return QRect()
        def union_rect(widgets, pad=8):
            rects = []
            for widget in widgets:
                if widget is None or not widget.isVisible() or widget.width() <= 0 or widget.height() <= 0:
                    continue
                try:
                    point = widget.mapTo(central, QPoint(0, 0))
                except Exception:
                    continue
                rects.append(QRect(point, widget.size()))
            if not rects:
                return QRect()
            result = QRect(rects[0])
            for item in rects[1:]:
                result = result.united(item)
            return result.adjusted(-pad, -pad, pad, pad).intersected(central.rect())
        if step == 0:
            return union_rect([getattr(self, 'choose_button', None), getattr(self, 'scan_button', None)], 10)
        if step == 1:
            widgets = list(getattr(self, 'rating_buttons', ())) + [getattr(self, 'keep_button', None), getattr(self, 'reject_button', None)]
            return union_rect(widgets, 10)
        if step == 2:
            return union_rect([getattr(self, 'filter_button', None)], 10)
        if step == 3:
            return union_rect([getattr(self, 'files', None)], 10)
        if step == 4:
            return union_rect([getattr(self, 'face_button', None)], 10)
        if step == 5:
            preview = getattr(self, 'preview', None)
            if preview is not None and preview.isVisible() and preview.width() > 0 and preview.height() > 0:
                try:
                    point = preview.mapTo(central, QPoint(0, 0))
                except Exception:
                    point = QPoint()
                full = QRect(point, preview.size())
                width = max(180, int(full.width() * 0.36))
                height = max(130, int(full.height() * 0.42))
                rect = QRect(full.center().x() - width // 2, full.center().y() - height // 2, width, height)
                return rect.intersected(central.rect()).adjusted(-10, -10, 10, 10).intersected(central.rect())
            return union_rect([getattr(self, 'face_button', None)], 10)
        if step == 6:
            return union_rect([getattr(self, 'people_nav_button', None)], 8)
        return union_rect([getattr(self, 'settings_button', None)], 8)

    def show_onboarding(self, force=False):
        if getattr(self, 'closing', False):
            return None
        existing = getattr(self, '_onboarding_overlay', None)
        if existing is not None:
            existing.raise_(); existing.setFocus(); return existing
        if not force and self.prefs.value('onboardingSeen', False, type=bool):
            return None
        if hasattr(self, 'mode') and self.mode.currentIndex() != 0:
            self.mode.setCurrentIndex(0)
            QApplication.processEvents()
        overlay = OnboardingOverlay(self)
        self._onboarding_overlay = overlay
        overlay.setGeometry(self.central.rect())
        overlay.raise_()
        overlay.show()
        overlay.setFocus(Qt.FocusReason.OtherFocusReason)
        return overlay

    def replay_onboarding(self):
        seen = self.prefs.value('onboardingSeen', False, type=bool)
        self.prefs.setValue('onboardingSeen', False)
        overlay = self.show_onboarding(force=True)
        if overlay is None and seen:
            self.prefs.setValue('onboardingSeen', True)
        self.prefs.sync()
        return overlay

    def _set_view_mode(self,index):
        target_index = int(index == 2)
        previous_index = getattr(self, "_view_index", None)
        self._view_index = target_index
        self.workspace_stack.setCurrentIndex(target_index)
        for nav_index, button in enumerate(getattr(self, "nav_buttons", [])):
            button.setChecked(nav_index == index)
        if previous_index is not None and previous_index != target_index:
            fade_in(self.workspace_stack.currentWidget())
        if index == 2: return
        if index==0:
            self.film_splitter.show(); self.preview_panel.show(); self.film_area.show(); self.filmstrip_frame.setVisible(not self.film_toggle.isChecked()); self.film_title.show(); self.film_toggle.show()
            self.film_layout.insertWidget(1, self.cards_view)
            self.cards_view.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.cards_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.cards_view.setViewMode(QListWidget.ViewMode.IconMode); self.cards_view.setFlow(QListWidget.Flow.LeftToRight); self.cards_view.setWrapping(False)
            size_filmstrip(self.cards_view,self.filmstrip_frame,int(self.prefs.value('thumbnail',104)))
            self._restore_film_height()
        else:
            self.preview_panel.hide(); self.film_area.hide(); self.filmstrip_frame.hide(); self.film_title.hide(); self.film_toggle.hide(); self.film_splitter.hide()
            self.work_layout.addWidget(self.cards_view,1)
            self.cards_view.setUniformItemSizes(True)
            self.cards_view.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
            self.cards_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.cards_view.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            self.cards_view.setViewMode(QListWidget.ViewMode.IconMode); self.cards_view.setFlow(QListWidget.Flow.LeftToRight); self.cards_view.setWrapping(True); self.cards_view.setGridSize(QSize(224,190)); self.cards_view.setIconSize(QSize(196,126)); self.cards_view.setSpacing(8)
            self.cards_view.doItemsLayout()
            self.cards_view.viewport().update()

    def set_mode(self,index):
        self._set_view_mode(index)
        self.rebuild_cards()

    def set_flag(self,value):
        if self.search_timer.isActive(): self.filter()
        c=self.current_card()
        if not c or not self.catalog or not self._may_mark():return
        current=self.catalog.get_state(c,c.files[self.file_index].path).flag
        value='' if current==value else value
        try:
            warnings=self.catalog.apply_to_card(c,'flag',value) if self.group.isChecked() else self.catalog.set_field(c,'flag',value,c.files[self.file_index].path)
            self.updated(warnings,{'':'Flag cleared','keep':'Marked keep','reject':'Marked reject'}[value] if self.language=='en' else {'':'旗标已取消','keep':'已标保留','reject':'已标废弃'}[value])
        except Exception as e:self.failed(str(e))

    def _format_label(self,entry):
        return f'{entry.path.suffix.upper().lstrip(".")}  ·  {format_bytes(entry.size)}  ·  {format_timestamp(entry.timestamp)}'

    def _shortcuts(self):
        for shortcut in getattr(self,'_shortcut_objects',[]):
            shortcut.setEnabled(False); shortcut.deleteLater()
        self._shortcut_objects=[]
        keys=self.prefs.value('shortcuts','classic') if hasattr(self,'prefs') else 'classic'
        star_prefix='Ctrl+' if keys=='lightroom' else ''
        for key,fn in [('Alt+Left',lambda:self.cycle_file(-1)),('Alt+Right',lambda:self.cycle_file(1)),('Left',lambda:self.select_card(self.current_index-1)),('Right',lambda:self.select_card(self.current_index+1)),(star_prefix+'1',lambda:self.rating(1)),(star_prefix+'2',lambda:self.rating(2)),(star_prefix+'3',lambda:self.rating(3)),(star_prefix+'4',lambda:self.rating(4)),(star_prefix+'5',lambda:self.rating(5)),(star_prefix+'0',lambda:self.rating(0)),('X',self.cycle_flag),('F',self.fullscreen)]:
            s=QShortcut(QKeySequence(key),self); self._shortcut_objects.append(s); s.setContext(Qt.ShortcutContext.WindowShortcut); s.activated.connect(lambda f=fn:self.run_shortcut(f))
    def run_shortcut(self,fn):
        from PySide6.QtWidgets import QLineEdit, QComboBox
        focus=QApplication.focusWidget()
        if self.mode.currentIndex() == 2: return
        if isinstance(focus,(QLineEdit,QComboBox)): return
        fn()
    def keyPressEvent(self,event):
        # Plain number keys always rate in the large workbench, including the
        # lightroom shortcut preset and the numeric keypad.
        mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if (getattr(self, '_view_index', 0) == 0 and self.mode.currentIndex() == 0
                and mods == Qt.KeyboardModifier.NoModifier):
            focus = QApplication.focusWidget()
            if not isinstance(focus, (QLineEdit, QComboBox)):
                key = event.key()
                if Qt.Key.Key_1 <= key <= Qt.Key.Key_5:
                    self.rating(key - Qt.Key.Key_0)
                    event.accept()
                    return
                if key == Qt.Key.Key_0:
                    self.rating(0)
                    event.accept()
                    return
        super().keyPressEvent(event)
    def cycle_file(self,delta):
        c=self.current_card()
        if not c or not c.files:return
        self.files.setCurrentIndex((self.file_index+delta)%len(c.files))
    def choose_root(self):
        p=QFileDialog.getExistingDirectory(self,'Choose local photo folder' if self.language=='en' else '选择本地素材根目录',str(self.root or Path.home()))
        if not p:return None
        candidate=Path(p)
        from archive_core import is_network_path
        if is_network_path(candidate): QMessageBox.warning(self,'Local folders only' if self.language=='en' else '仅支持本地目录','Choose a local drive folder.' if self.language=='en' else '请选择本机固定磁盘目录。'); return None
        # A queued completion for the previous root must not replace the new source.
        previous_scan = getattr(self, "scan_worker", None)
        self.restart_scan = previous_scan is not None
        if self.restart_scan:
            self.scan_generation += 1; previous_scan.requestInterruption()
        candidate=candidate.resolve()
        return self._activate_root_candidate(candidate)

    def _activate_retained_root(self, path: str):
        candidate = Path(path)
        if not candidate.is_dir():
            QMessageBox.information(self, "文件夹不可用", "该文件夹已不存在或无法访问；可右键从列表删除记录。")
            return
        self.folder_scope.restore_root_record(normalized_path(candidate))
        previous_scan = getattr(self, "scan_worker", None)
        self.restart_scan = bool(previous_scan and previous_scan.isRunning())
        if self.restart_scan:
            self.scan_generation += 1
            previous_scan.requestInterruption()
        self._activate_root_candidate(candidate.resolve())

    def _activate_root_candidate(self, candidate: Path):
        if not self._save_source_root(candidate):
            QMessageBox.warning(self, "配置未保存", "无法把素材目录写入 LocalFrame 配置。请确认 D 盘和用户配置目录有可用空间、写入权限后重试。")
            return None
        self.root=candidate
        self.people.set_source(None, ())
        self.face_names_by_path = {}; self.face_group_records = []; self.active_person_filter = None; self.current_face_request = None
        if hasattr(self, "face_overlay"): self.face_overlay.clear_faces()
        legacy=Path(os.environ.get("LOCALAPPDATA",Path.home()))/"LocalFrame"/"settings.txt"
        remove_legacy_root_file(legacy, self.root)
        self.scan(); return self.root
    def scan(self):
        if not self.root: self.choose_root(); return
        if getattr(self,"restart_scan",False): return
        if getattr(self, 'scan_worker', None) and self.scan_worker.isRunning():
            self.cancel_scan()
            return
        if self.catalog and self.catalog.pending:
            if not getattr(self, "scan_waiting", False):
                self.scan_waiting = True
                self.catalog.idle.connect(self._scan_after_writes, Qt.ConnectionType.SingleShotConnection)
                self.statusBar().showMessage("正在保存标记，随后重新扫描…")
            return
        self.scan_generation+=1; generation=self.scan_generation; self.scan_cancel_pending=False; self.scan_button.setText('取消扫描'); self.scan_button.setToolTip('取消后台扫描。'); self.scan_button.clicked.disconnect(); self.scan_button.clicked.connect(self.cancel_scan); self.scan_button.setEnabled(True); self.progress.show(); worker=ScanWorker(self.root); self.workers.append(worker); worker.progress.connect(lambda n,p:self.statusBar().showMessage(f'扫描 {n} 个文件 · {p}')); worker.done.connect(lambda result,g=generation:self.scanned(result,g)); worker.failed.connect(self.failed); worker.finished.connect(lambda:self.release(worker)); self.scan_worker=worker; worker.start()
    def _scan_after_writes(self):
        self.scan_waiting = False
        if not getattr(self, "closing", False): self.scan()

    def _may_mark(self):
        if self.population is not None or self.filter_cursor is not None or getattr(self, "scan_worker", None) or getattr(self, "scan_waiting", False):
            self.show_details()
            self.statusBar().showMessage("扫描完成后可继续标记", 3000)
            return False
        return True

    def cancel_scan(self):
        worker=getattr(self,'scan_worker',None)
        if worker and worker.isRunning():
            if not getattr(self,'scan_cancel_pending',False):
                self.scan_cancel_pending=True; self.scan_generation+=1; worker.requestInterruption(); self.statusBar().showMessage('已请求取消扫描…')
                self.scan_button.setText('取消中…'); self.scan_button.setEnabled(False); self.scan_button.setToolTip('正在取消后台扫描；完成后可再次扫描。')
    def scanned(self,payload,generation=None):
        result, db, states, index = payload
        if getattr(self, "closing", False) or generation != self.scan_generation:
            self.retire_catalog(db); return
        previous = self.current_card()
        previous_file = previous.files[self.file_index].path if previous else None
        self.scan_cancel_pending=False
        self.progress.hide(); self.scan_button.setText('重新扫描'); self.scan_button.setToolTip('重新读取目录。'); self.scan_button.clicked.disconnect(); self.scan_button.clicked.connect(self.scan); self.cards=result.cards
        self.scan_button.setEnabled(True)
        if self.catalog: self.retire_catalog(self.catalog)
        self.catalog = MarkSession(db, states)
        self.refresh_captions = False
        self.catalog.directory_refreshed.connect(self._directory_saved)
        self.catalog.refreshed.connect(lambda card: self.updated([], "", (self.cards.index(card),)))
        self.catalog.notice.connect(lambda text: self.statusBar().showMessage(text, 15000))
        self.list_timer.stop(); self.search_timer.stop()
        if previous and self.restore_selection[0] is None: self.restore_selection = (previous.key, previous_file)
        self.search_fields, scopes = index
        self.population = scopes; self.filter_cursor = None
        self.current_index = -1; self.file_index = 0
        self.path_label.setText(str(self.root)); self.cards_view.clear()
        self.cards_view.setEnabled(False); self.cards_view.setUpdatesEnabled(False)
        self.folder_scope.setEnabled(False); self.folder_scope.blockSignals(True)
        self.folder_scope.set_root(str(self.root))
        self.folder_scope.clear()
        counts = folder_image_counts(self.root, self.cards)
        self.folder_scope.set_counts(counts)
        self.folder_scope.addItem(
            "All folders" if self.language == "en" else "全部文件夹", "",
            count=counts.get(normalized_path(self.root), len(self.cards)),
        )
        self._fit_scope_height()
        self.scope_key = "folderScope/" + quote(normalized_path(self.root), safe="")
        self.people.set_source(self.root, self.cards)
        self.refresh_person_groups()
        self.rebuild_cards()
        self._list_step()
        self.statusBar().showMessage((f'Scan complete: {len(self.cards)} groups, {result.files_seen} files; photos were not moved.' if self.language=='en' else f'扫描完成：{len(self.cards)}组，{result.files_seen}个文件；图片没有移动。'),6000)
        if result.warnings: QMessageBox.information(self,'扫描提醒','\n'.join(result.warnings[:8]))
    def failed(self,msg):
        self.progress.hide(); self.scan_button.setText('重新扫描'); self.scan_button.setEnabled(True); self.scan_button.setToolTip('重新读取目录。'); self.scan_button.clicked.disconnect(); self.scan_button.clicked.connect(self.scan); QMessageBox.critical(self,'操作失败',msg)
    def retire_catalog(self, owner):
        w = CatalogCloseWorker(owner); self.workers.append(w)
        w.failed.connect(self.statusBar().showMessage); w.finished.connect(lambda: self.release(w)); w.start()

    def release(self,w):
        if w in self.workers:self.workers.remove(w)
        if w is getattr(self,'scan_worker',None) and not w.isRunning():
            self.scan_worker = None
            self.scan_cancel_pending = False
            self.scan_button.setEnabled(True)
            if not getattr(self,'closing',False):
                self.scan_button.setText('重新扫描'); self.scan_button.setToolTip('重新读取目录。'); self.scan_button.clicked.disconnect(); self.scan_button.clicked.connect(self.scan)
                if self.progress.isVisible(): self.progress.hide()
                if getattr(self,"restart_scan",False):
                    self.restart_scan = False; self.scan()
        w.deleteLater()
    def caption(self,c):
        entry = c.preview_file or next(iter(c.files), None)
        name = entry.path.name if entry else c.label
        s=self.catalog.get_state(c) if self.catalog else MarkState(); flag={'':'·','keep':'◆','reject':'×'}[s.flag]; ext=' / '.join(x.path.suffix.upper().lstrip('.') for x in c.files); stars=f'{s.rating}/5'; return f'{flag}  {stars}  {name}\n{ext}'
    def _list_step(self):
        if getattr(self, "closing", False): return
        if self.population is not None:
            start = self.cards_view.count()
            batch = self.cards[start:start + CATALOG_BATCH]
            self.cards_view.addItems([self.caption(card) for card in batch])
            for i, card in enumerate(batch, start):
                if card.key == self.restore_selection[0]: self.current_index = i
            start_scope = self.folder_scope.count() - 1
            for label, key in self.population[start_scope:start_scope + CATALOG_BATCH]:
                self._add_scope_item(label, key)
            self._fit_scope_height()
            if self.cards_view.count() < len(self.cards) or self.folder_scope.count()-1 < len(self.population):
                self.list_timer.start(0); return
            self.population = None
            self.folder_scope.population_complete()
            saved = self.prefs.value(self.scope_key, "")
            index = self.folder_scope.findData(saved) if saved else 0
            restored = False
            if saved:
                if index >= 0:
                    self.folder_scope.setCurrentIndex(index); restored = True
                elif self.folder_scope.select_path(saved):
                    restored = True
            if not restored:
                self.folder_scope.setCurrentIndex(0)
            self.folder_scope.blockSignals(False)
            QTimer.singleShot(0, self.folder_scope.sync_pill)
            if saved and not restored:
                self.prefs.setValue(self.scope_key, ""); self.prefs.sync()
            self.folder_scope.setEnabled(True)
            self.filter(); return
        if self.filter_cursor is None: return
        start = self.filter_cursor; end = min(start + CATALOG_BATCH, len(self.cards))
        if self.refresh_captions:
            for i in range(start, end):
                self.cards_view.item(i).setText(self.caption(self.cards[i]))
        self._filter_rows(range(start, end), rebuilding=True)
        if end < len(self.cards):
            self.filter_cursor = end; self.list_timer.start(0); return
        self.filter_cursor = None
        self.refresh_captions = False
        self.cards_view.setEnabled(True); self.cards_view.setUpdatesEnabled(True)
        self._ensure_visible_selection()
        key, path = self.restore_selection; self.restore_selection = (None, None)
        card = self.current_card()
        if card and key == card.key:
            file_index = next((i for i, f in enumerate(card.files) if f.path == path), 0)
            if self.files.count() != len(card.files):
                self.show_card()
            self.file_index = file_index
            self.files.blockSignals(True)
            self.files.setCurrentIndex(file_index)
            self.files.blockSignals(False)
            self.show_details()
            self.load_preview()

    def _scope_changed(self):
        self.prefs.setValue(self.scope_key, self.folder_scope.currentData()); self.prefs.sync()
        self.filter()

    def _add_scope_item(self, label, key):
        # The list shows only the final path segment; the full disambiguated
        # label and absolute path remain available in the tooltip and UserRole.
        display = label
        if key:
            try:
                display = Path(str(key).replace('/', os.sep)).name or label
            except (ValueError, OSError):
                display = label
        self.folder_scope.addItem(display, key)
        item = self.folder_scope.item(self.folder_scope.count() - 1)
        if item is not None:
            tip = str(key) if not label or label == display else f"{label}\n{key}"
            item.setToolTip(tip)

    def _fit_scope_height(self):
        if not hasattr(self, 'folder_scope'):
            return
        # Keep five folder rows visible regardless of expansion depth.  The
        # tree scrolls internally, so expanding a branch never shifts the
        # search, rating or person controls below it.
        row_height = max(34, self.folder_scope.fontMetrics().height() + 16)
        self.folder_scope.setFixedHeight(int(row_height * 5 + 4))

    def _place_filter_popover(self):
        if not hasattr(self, 'filter_popover') or not hasattr(self, 'filter_button'):
            return
        top_left = self.filter_button.mapToGlobal(QPoint(0, 0))
        width = self.filter_popover.width()
        x = top_left.x() + self.filter_button.width() - FILTER_PANEL_WIDTH
        y = top_left.y() - self.filter_popover.height() - 10
        screen = self.screen().availableGeometry() if self.screen() else None
        if screen is not None:
            x = max(screen.left() + 8, min(x, screen.right() - width - 8))
            y = max(screen.top() + 8, min(y, screen.bottom() - self.filter_popover.height() - 8))
        self.filter_popover.move(x, y)

    def _toggle_filter_popover(self):
        if self.filter_popover.isVisible():
            self.filter_popover.hide()
            self._hide_filter_star_menu(adjust=False)
            return
        self._hide_filter_star_menu(adjust=False)
        self.filter_popover.setFixedWidth(FILTER_PANEL_WIDTH)
        self.filter_popover.adjustSize()
        self._place_filter_popover()
        self.filter_popover.show()
        self.search.setFocus()
        self.search.selectAll()

    def _retranslate_filter_ui(self):
        if not hasattr(self, 'filter_rating_title'):
            return
        en = getattr(self, 'language', 'zh') == 'en'
        self.filter_rating_title.setText('Stars (≥ N)' if en else '星级（≥ N 星）')
        self.filter_options_title.setText('Marks' if en else '标记筛选')
        option_names = {'keep': 'Keep', 'reject': 'Reject', 'unmarked': 'Unmarked'} if en else {'keep': '保留', 'reject': '废弃', 'unmarked': '未标记'}
        mode_names = {'include': 'Include', 'exclude': 'Exclude'} if en else {'include': '选择', 'exclude': '排除'}
        for key, label in option_names.items():
            self.filter_option_labels[key].setText(label)
            for mode, text in mode_names.items():
                button = self.filter_option_buttons[(key, mode)]
                button.setText(text)
                button.setAccessibleName(f'{label} · {text}')
        self.filter_reset_button.setText('Reset filters' if en else '重置筛选')
        self.filter_flyout_title.setText('Rating filter' if en else '星级筛选')
        self.filter_star_clear_button.setText('Clear rating filter' if en else '清除星级筛选')
        for n, button in enumerate(self.filter_rating_buttons, 1):
            tip = (f'Hover and filter ≥ {n} stars' if en else f'悬停并选择 ≥ {n} 星筛选')
            button.setToolTip(tip)
            button.setAccessibleName(f'Filter ≥ {n} stars' if en else f'筛选 ≥ {n} 星')
        self.search.setAccessibleName('Search photos' if en else '搜索素材')
        self._sync_filter_controls()

    def _sync_filter_controls(self):
        if not hasattr(self, 'filter_rating_summary'):
            return
        en = getattr(self, 'language', 'zh') == 'en'
        rating = int(self.filter_rating or 0)
        mode = self.filter_rating_mode
        if not rating:
            summary = 'All' if en else '全部'
        elif en:
            summary = f"{'Include' if mode == 'include' else 'Exclude'}: ≥ {rating} stars"
        else:
            summary = f"{'选择' if mode == 'include' else '排除'}：≥ {rating} 星"
        self.filter_rating_summary.setText(summary)
        for n, button in enumerate(self.filter_rating_buttons, 1):
            lit = bool(rating and n <= rating)
            button.setText('★' if lit else '☆')
            state = 'false'
            if lit:
                state = 'exclude' if mode == 'exclude' else 'true'
            if button.property('active') != state:
                button.setProperty('active', state)
                button.style().unpolish(button)
                button.style().polish(button)
        for (key, option_mode), button in self.filter_option_buttons.items():
            button.setChecked(self.filter_option_modes.get(key) == option_mode)
        self.filter_reset_button.setEnabled(bool(self._has_mark_filter() or self.search.text().strip()))
        if hasattr(self, 'filter_star_flyout'):
            threshold = int(self.filter_star_threshold or 0)
            if threshold:
                if en:
                    include_text = f'Include: ≥ {threshold} stars'
                    exclude_text = f'Exclude: ≥ {threshold} stars'
                    hint = f'Include: show only ≥ {threshold} stars\nExclude: hide ≥ {threshold} stars (unrated and lower stay)'
                else:
                    include_text = f'选择：≥ {threshold} 星'
                    exclude_text = f'排除：≥ {threshold} 星'
                    hint = f'选择：只显示 ≥ {threshold} 星\n排除：隐藏 ≥ {threshold} 星（未评星和更低星级保留）'
                self.filter_star_include_button.setText(include_text)
                self.filter_star_exclude_button.setText(exclude_text)
                self.filter_star_include_button.setAccessibleName(include_text)
                self.filter_star_exclude_button.setAccessibleName(exclude_text)
                self.filter_flyout_hint.setText(hint)
                self.filter_star_include_button.setChecked(bool(rating == threshold and mode == 'include'))
                self.filter_star_exclude_button.setChecked(bool(rating == threshold and mode == 'exclude'))
                self.filter_star_clear_button.setEnabled(bool(rating))

    def _show_filter_star_menu(self, threshold):
        if not hasattr(self, 'filter_star_flyout'):
            return
        value = max(1, min(5, int(threshold)))
        self.filter_star_hide_timer.stop()
        self.filter_star_threshold = value
        self._sync_filter_controls()
        if not self.filter_star_flyout.isVisible():
            self.filter_divider.show()
            self.filter_star_flyout.show()
            self.filter_popover.setFixedWidth(FILTER_PANEL_WIDTH + FILTER_FLYOUT_GAP * 2 + 1 + FILTER_FLYOUT_WIDTH)
        self.filter_popover.adjustSize()
        if self.filter_popover.isVisible():
            self._place_filter_popover()

    def _hide_filter_star_menu(self, adjust=True):
        if not hasattr(self, 'filter_star_flyout'):
            return
        timer = getattr(self, 'filter_star_hide_timer', None)
        if timer is not None:
            timer.stop()
        self.filter_star_flyout.hide()
        self.filter_divider.hide()
        self.filter_star_threshold = 0
        if hasattr(self, 'filter_popover'):
            self.filter_popover.setFixedWidth(FILTER_PANEL_WIDTH)
            if adjust and self.filter_popover.isVisible():
                self.filter_popover.adjustSize()
                self._place_filter_popover()

    def _collapse_filter_star_menu_if_outside(self):
        if not hasattr(self, 'filter_star_flyout') or not self.filter_star_flyout.isVisible():
            return
        if not self.filter_popover.isVisible():
            self._hide_filter_star_menu(adjust=False)
            return
        pos = QCursor.pos()
        over_star = any(button.rect().contains(button.mapFromGlobal(pos)) for button in self.filter_rating_buttons)
        over_flyout = self.filter_star_flyout.isVisible() and self.filter_star_flyout.rect().contains(self.filter_star_flyout.mapFromGlobal(pos))
        if not (over_star or over_flyout):
            self._hide_filter_star_menu()

    def _apply_filter_star_menu(self, mode):
        threshold = self.filter_star_threshold or 1
        self.set_rating_filter(threshold, mode)
        self._hide_filter_star_menu()

    def _clear_filter_star_menu(self):
        self.clear_rating_filter()
        self._hide_filter_star_menu()

    def _option_filter_clicked(self, key, mode):
        current = self.filter_option_modes.get(key)
        self.set_mark_filter_option(key, None if current == mode else mode)

    def _has_mark_filter(self):
        return bool(self.filter_rating or any(self.filter_option_modes.values()))

    def _mark_filter_signature(self):
        options = tuple((key, self.filter_option_modes.get(key)) for key in ('keep', 'reject', 'unmarked') if self.filter_option_modes.get(key))
        return (int(self.filter_rating or 0), self.filter_rating_mode if self.filter_rating else '', options)

    @staticmethod
    def _matches_mark_filter(state, mark_filter):
        rating, rating_mode, options = mark_filter
        if rating:
            if rating_mode == 'exclude':
                if state.rating >= rating:
                    return False
            elif state.rating < rating:
                return False
        for key, mode in options:
            if key == 'keep':
                hit = state.flag == 'keep'
            elif key == 'reject':
                hit = state.flag == 'reject'
            else:
                hit = not (state.rating or state.flag or state.person)
            if mode == 'include':
                if not hit:
                    return False
            elif hit:
                return False
        return True

    def set_rating_filter(self, threshold, mode='include'):
        value = max(0, min(5, int(threshold or 0)))
        if value:
            self.filter_rating = value
            self.filter_rating_mode = 'exclude' if mode == 'exclude' else 'include'
        else:
            self.filter_rating = 0
            self.filter_rating_mode = ''
        self._sync_filter_controls()
        self._update_filter_button()
        self.filter()

    def clear_rating_filter(self):
        self.filter_rating = 0
        self.filter_rating_mode = ''
        self._sync_filter_controls()
        self._update_filter_button()
        self.filter()

    def set_mark_filter_option(self, key, mode=None):
        if key not in self.filter_option_modes:
            return
        self.filter_option_modes[key] = mode if mode in ('include', 'exclude') else None
        self._sync_filter_controls()
        self._update_filter_button()
        self.filter()

    def clear_mark_filters(self, apply=True):
        self.filter_rating = 0
        self.filter_rating_mode = ''
        self.filter_option_modes = {'keep': None, 'reject': None, 'unmarked': None}
        self._sync_filter_controls()
        self._update_filter_button()
        if apply:
            self.filter()

    def reset_filters(self):
        self.search.clear()
        self.clear_mark_filters(apply=False)
        self._sync_filter_controls()
        self.filter()

    def _search_changed(self, *_):
        if self.active_person_filter and self.search.text().strip() != self.active_person_filter:
            self.active_person_filter = None
        self._sync_filter_controls()
        self.search_timer.start()
        self._update_filter_button()

    def _update_filter_button(self):
        if not hasattr(self, "filter_button"):
            return
        active = bool(self.search.text().strip() or self._has_mark_filter())
        self.filter_button.setProperty("active", "true" if active else "false")
        self.filter_button.style().unpolish(self.filter_button)
        self.filter_button.style().polish(self.filter_button)

    def _can_clear_person_filter_from_library(self):
        name = str(getattr(self, "active_person_filter", "") or "").strip()
        if not name or self.search.text().strip() != name:
            return False
        if self._has_mark_filter():
            return False
        if self.folder_scope.currentData():
            return False
        return True

    def library_nav_clicked(self):
        if self.mode.currentIndex() == 0 and self._can_clear_person_filter_from_library():
            self.active_person_filter = None
            self.search.clear()
            self.filter()
            self.statusBar().showMessage("已取消人物筛选。", 3000)
            return
        self.mode.setCurrentIndex(0)

    def filter(self, *_):
        self.search_timer.stop()
        if self.population is not None or getattr(self, "closing", False): return
        self.list_timer.stop()
        self.filter_spec = (self.search.text().casefold(), self._mark_filter_signature(), self.folder_scope.currentData())
        self.visible_rows = []; self.filter_cursor = 0
        if len(self.cards) > CATALOG_BATCH:
            self.cards_view.setEnabled(False); self.cards_view.setUpdatesEnabled(False)
            self.list_timer.start(0)
        else: self._list_step()

    def _filter_rows(self, rows, rebuilding=False):
        q, mark_filter, scope = self.filter_spec
        for i in rows:
            label, names, directory = self.search_fields[i]
            s = self.catalog.get_state(self.cards[i])
            face_hits = []
            if q and getattr(self, "face_names_by_path", None):
                for file_entry in self.cards[i].files:
                    face_hits.extend(name.casefold() for name in self._face_names_for_path(file_entry.path))
            ok = not q or q in (label + " " + s.person.casefold() + names) or any(q in name for name in face_hits)
            ok &= self._matches_mark_filter(s, mark_filter)
            if scope: ok &= in_folder_scope(directory, scope)
            item = self.cards_view.item(i)
            if item.isHidden() == ok: item.setHidden(not ok)
            if rebuilding:
                if ok: self.visible_rows.append(i)
            else:
                pos = bisect_left(self.visible_rows, i)
                present = pos < len(self.visible_rows) and self.visible_rows[pos] == i
                if ok and not present: self.visible_rows.insert(pos, i)
                elif not ok and present: self.visible_rows.pop(pos)
        if not rebuilding: self._ensure_visible_selection()

    def _ensure_visible_selection(self):
        count = self.cards_view.count()
        if self.visible_rows:
            pos = bisect_left(self.visible_rows, max(self.current_index, 0))
            row = self.visible_rows[pos % len(self.visible_rows)]
            self.cards_view.setCurrentRow(row)
            if self.current_index != row: self._on_card(row)
            self.count_chip.setText(f"{count} groups" if self.language == "en" else f"{count} 组")
            return
        self.current_index = -1; self.file_index = 0; self.cards_view.setCurrentRow(-1)
        self.preview_generation += 1; self.preview_pending = None
        prompt = "No matching photos" if self.language == "en" else "没有符合条件的素材"
        self.count_chip.setText(prompt); self.heading.setText(prompt); self.preview.setText(prompt)
        self.preview.setProperty("hasImage", False); self.files.clear(); self.person.clear()
        if hasattr(self, "face_overlay"): self.face_overlay.clear_faces()
        for button in self.rating_buttons: button.setChecked(False); button.setText("☆")
        self.keep_button.setChecked(False); self.reject_button.setChecked(False)
    def set_mode(self,i):
        self._set_view_mode(i); self.rebuild_cards()
    def rebuild_cards(self):
        if not self.catalog: return
        if not hasattr(self, "thumb_queue"):
            self.thumb_queue = {}; self.thumb_icons = {}; self.thumb_busy = False
            self.cards_view.setItemDelegate(ThumbnailDelegate(self))
        if getattr(self, "preview_cards", None) is not self.cards:
            self.preview_cards = self.cards; self.preview_generation += 1
            self.cache.clear(); self.thumb_queue.clear(); self.thumb_icons.clear()
            self.preview_pending = None
        self.cards_view.viewport().update()

    def request_thumbnail(self, row):
        if getattr(self, "closing", False) or row in self.thumb_icons or row in self.thumb_queue: return
        card = self.cards[row]
        if not card.preview_file: return
        if len(self.thumb_queue) >= 64: return
        self.thumb_queue[row] = card
        if not self.thumb_busy:
            self.thumb_busy = True; QTimer.singleShot(0, self._next_thumbnail)

    def _next_thumbnail(self):
        self.thumb_busy = False
        if getattr(self, "closing", False) or self.cards_view.iconSize().width() <= 0:
            self.thumb_queue.clear(); return
        view = self.cards_view
        while self.thumb_queue:
            row = next(iter(self.thumb_queue)); card = self.thumb_queue.pop(row)
            item = view.item(row)
            if not item or item.isHidden() or not view.visualItemRect(item).intersects(view.viewport().rect()): continue
            self.thumb_busy = True; self.thumb_queue[row] = card
            collection = self.cards
            worker = PreviewWorker(card.preview_file.path, (320, 220), True)
            def ready(path, image, error):
                if self.cards is not collection or getattr(self, "closing", False): return
                self.thumb_queue.pop(row, None)
                self.thumb_icons[row] = True
                if not error: item.setIcon(QIcon(QPixmap.fromImage(image)))
                if len(self.thumb_icons) > 128:
                    evicted = next(iter(self.thumb_icons)); del self.thumb_icons[evicted]
                    view.item(evicted).setIcon(QIcon())
                view.viewport().update()
            self._run_preview_worker(worker, ready, self._next_thumbnail)
            return
    def _on_card(self,i):
        if self.population is None and self.filter_cursor is None and 0<=i<len(self.cards):
            self.current_index=i; self.file_index=0; self.show_card()
    def select_card(self,i):
        if self.population is not None or self.filter_cursor is not None: return
        rows = self.visible_rows
        pos = bisect_right(rows,i)-1 if i < self.current_index else bisect_left(rows,i)
        if 0 <= pos < len(rows):
            self.cards_view.setCurrentRow(rows[pos]); self.cards_view.scrollToItem(self.cards_view.item(rows[pos]))
    def current_card(self): return self.cards[self.current_index] if 0<=self.current_index<len(self.cards) else None
    def reveal_media_path(self, path):
        """Jump from a face member to the matching library file without moving files."""
        if not self.cards:
            self.statusBar().showMessage('素材列表尚未准备好。', 4000)
            return False
        target = normalized_path(path)
        located = None
        for card_index, card in enumerate(self.cards):
            for file_index, entry in enumerate(card.files):
                if normalized_path(entry.path) == target:
                    located = (card_index, file_index, card, entry.path)
                    break
            if located: break
        if not located:
            self.statusBar().showMessage('当前素材库中没有找到这张照片。', 5000)
            return False
        card_index, file_index, card, file_path = located
        if hasattr(self, 'people'):
            self.people.preview_overlay.hide()
        if self.mode.currentIndex() != 0:
            self.mode.setCurrentIndex(0)
        self.search_timer.stop()
        for widget in (self.search, self.folder_scope):
            widget.blockSignals(True)
        self.search.clear()
        self.clear_mark_filters(apply=False)
        self.folder_scope.setCurrentIndex(0)
        for widget in (self.search, self.folder_scope):
            widget.blockSignals(False)
        if hasattr(self, 'scope_key'):
            self.prefs.setValue(self.scope_key, '')
        self.current_index = card_index
        self.file_index = file_index
        self.restore_selection = (card.key, file_path)
        self.filter()
        QTimer.singleShot(0, lambda: self.cards_view.scrollToItem(self.cards_view.currentItem()))
        return True
    def _on_file(self,i):
        c=self.current_card()
        if c and 0<=i<len(c.files): self.file_index=i; self.show_details(); self.load_preview()

    def open_format_file_external(self, index):
        """Open the actual selected sidecar/image with its Windows association.

        This is intentionally an external hand-off: LocalFrame only manages
        previews and marks; PSD/RAW editing remains in the user's editor.
        """
        card = self.current_card()
        if not card or not 0 <= index < len(card.files):
            return
        path = Path(card.files[index].path)
        if not path.is_file():
            QMessageBox.warning(self, "文件不存在", f"找不到文件，可能已被移动或删除：\n{path}")
            return
        opened = False
        error = ""
        try:
            opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except Exception as exc:
            error = str(exc)
        if not opened:
            detail = f"\n\n{error}" if error else "\n\n请检查该扩展名是否已关联到 Photoshop 或其他应用。"
            QMessageBox.warning(self, "无法打开文件", f"系统未能打开：\n{path}{detail}")
            return
        self.statusBar().showMessage(f"已请求系统打开 {path.name}", 4000)

    def show_card(self):
        c=self.current_card(); self.files.blockSignals(True); self.files.clear()
        for f in c.files:
            tooltip = f"{f.path.name}\n{self._format_label(f)}\n单击切换预览；双击用系统关联程序打开"
            self.files.addItem(f.path.suffix.upper().lstrip("."), tooltip, f.path)
        self.file_index=0; self.files.setCurrentIndex(0); self.files.blockSignals(False); self.show_details(); self.load_preview()
    def show_details(self):
        c=self.current_card()
        if not c or not c.files:return
        f=c.files[self.file_index]; s=self.catalog.get_state(c,f.path); self.heading.setText(f.path.name); self.heading.setToolTip(str(f.path)); self.person.setText(self._display_person_text(f.path, s.person))
        for i,button in enumerate(self.rating_buttons,1):
            button.setChecked(i<=s.rating)
        self.keep_button.blockSignals(True); self.reject_button.blockSignals(True); self.keep_button.setChecked(s.flag=='keep'); self.reject_button.setChecked(s.flag=='reject'); self.keep_button.blockSignals(False); self.reject_button.blockSignals(False)
        self.files.setCurrentIndex(self.file_index)
    def _run_preview_worker(self, worker, ready, next_job):
        self.workers.append(worker)
        def finished():
            self.release(worker)
            if not getattr(self, "closing", False): next_job()
        worker.done.connect(ready, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(finished, Qt.ConnectionType.QueuedConnection)
        worker.start()

    def load_preview(self,path=None,target=None,callback=None):
        if getattr(self, "closing", False): return
        if path is None:
            c = self.current_card()
            if not c or not c.files: return
            path = c.files[self.file_index].path
        target = self.preview if target is None else target
        key = str(path); self.preview_generation += 1
        self.preview_pending = None
        display_path = key
        schedule_faces = getattr(self, "_schedule_face_detection", None)
        if target is self.preview:
            try:
                from face_groups import face_detection_source
                proxy_path = face_detection_source(key)
                if proxy_path != Path(key) and proxy_path.is_file():
                    display_path = str(proxy_path)
            except Exception:
                display_path = key
            if callable(schedule_faces):
                schedule_faces(key)
        if key in self.cache:
            pix = self.cache.pop(key); self.cache[key] = pix
            if callback: callback(pix, "")
            else: self.show_pix(target, pix)
            return
        target.setProperty("hasImage", False); target.setPixmap(QPixmap()); target.setText("加载预览中…")
        self.preview_pending = (key, target, callback, self.preview_generation, display_path)
        if not getattr(self, "preview_busy", False): self._next_preview()

    def _next_preview(self):
        self.preview_busy = False
        request = self.preview_pending
        if request is None: return
        key, target, callback, generation, display_path = request
        self.preview_pending = None; self.preview_busy = True
        self._run_preview_worker(PreviewWorker(display_path),
            lambda p, image, err: self.preview_ready(key, image, err, target, callback, generation),
            self._next_preview)

    def preview_ready(self,path,data,error,target,callback=None,generation=None):
        if getattr(self, "closing", False) or (generation is not None and generation != self.preview_generation): return
        if error:
            if callback: callback(None, error)
            else: target.setText(f"预览不可用\n{Path(path).name}\n{error}")
            return
        pix = QPixmap.fromImage(data); self.cache[str(path)] = pix
        while len(self.cache) > 6: self.cache.pop(next(iter(self.cache)))
        if callback: callback(pix, "")
        else: self.show_pix(target, pix)

    def show_pix(self,target,pix):
        target.setProperty('hasImage',True); target.style().unpolish(target); target.style().polish(target)
        if target is self.preview:
            content_rect = target.contentsRect()
            canvas=QPixmap(content_rect.size().expandedTo(QSize(1,1)))
            canvas.fill(QColor(window_color(self._dark_theme)))
            stage_w=min(canvas.width(),int(canvas.height()*1.5)); stage_h=min(canvas.height(),int(canvas.width()/1.5))
            map_w=map_h=0.0
            origin_x=origin_y=0.0
            if self.prefs.value('fitMode','fit')=='fill':
                scaled=pix.scaled(stage_w,stage_h,Qt.AspectRatioMode.KeepAspectRatioByExpanding,Qt.TransformationMode.SmoothTransformation)
                full_w, full_h = scaled.width(), scaled.height()
                crop_x=max(0.0,(full_w-stage_w)/2.0); crop_y=max(0.0,(full_h-stage_h)/2.0)
                sx, sy = int(crop_x), int(crop_y)
                scaled=scaled.copy(sx,sy,stage_w,stage_h)
                draw_x=(canvas.width()-stage_w)//2; draw_y=(canvas.height()-stage_h)//2
                map_w, map_h = float(full_w), float(full_h)
                origin_x, origin_y = draw_x-crop_x, draw_y-crop_y
            else:
                scaled=pix.scaled(stage_w,stage_h,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
                draw_x=(canvas.width()-scaled.width())//2; draw_y=(canvas.height()-scaled.height())//2
                map_w, map_h = float(scaled.width()), float(scaled.height())
                origin_x, origin_y = float(draw_x), float(draw_y)
            painter=QPainter(canvas); painter.drawPixmap(draw_x,draw_y,scaled); painter.end()
            target.setPixmap(canvas)
            if hasattr(self, "face_overlay"):
                self.face_overlay.setProperty("fitMode", self.prefs.value('fitMode','fit'))
                self.face_overlay.sync_geometry(content_rect)
                self.face_overlay.set_image_mapping(map_w, map_h, origin_x, origin_y)
        else:
            target.setPixmap(pix.scaled(target.size(),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
    def rating(self,n):
        if self.search_timer.isActive(): self.filter()
        c=self.current_card();
        if not c or not self.catalog or not self._may_mark():return
        current=self.catalog.get_state(c,c.files[self.file_index].path).rating; n=0 if current==n else n
        try: warnings=self.catalog.apply_to_card(c,'rating',n) if self.group.isChecked() else self.catalog.set_field(c,'rating',n,c.files[self.file_index].path); self.updated(warnings,(f'Rating: {n}' if n else 'Rating cleared') if self.language=='en' else (f'星级：{n}' if n else '星级已清除'))
        except Exception as e:self.failed(str(e))
    def cycle_flag(self):
        if self.search_timer.isActive(): self.filter()
        c=self.current_card();
        if not c or not self.catalog or not self._may_mark():return
        old=self.catalog.get_state(c,c.files[self.file_index].path).flag; new={'':'keep','keep':'reject','reject':''}[old]
        try: warnings=self.catalog.apply_to_card(c,'flag',new) if self.group.isChecked() else self.catalog.set_field(c,'flag',new,c.files[self.file_index].path); self.updated(warnings,{'':'旗标清除','keep':'已标保留','reject':'已标废弃'}[new])
        except Exception as e:self.failed(str(e))
    def show_person_nav(self):
        if not self.root:
            self.statusBar().showMessage('请先选择并扫描素材文件夹。', 4000)
            return
        current_nav = self.mode.currentIndex()
        if current_nav < 0 or current_nav == 2:
            current_nav = getattr(self, "_view_index", 0)
        if current_nav != 2 and 0 <= current_nav < len(self.nav_buttons):
            self.nav_buttons[current_nav].setChecked(True)
        self.person_popup.set_groups(self.face_group_records)
        self.person_popup.show_beside(self.people_nav_button)
        self.refresh_person_groups()

    def refresh_person_groups(self):
        if not self.root or getattr(self, "closing", False):
            return
        self._run_face_worker(FaceLibraryWorker(self.root, "groups"))

    def open_people_workspace(self):
        if not self.root:
            self.statusBar().showMessage('请先选择并扫描素材文件夹。', 4000)
            return
        self.mode.setCurrentIndex(2)
        if hasattr(self, "people") and self.people.worker is None and not self.people.group_records:
            try:
                from face_groups import FaceLibrary
                if FaceLibrary.database_exists(self.root):
                    self.people.start("reload")
            except Exception:
                pass

    def organize_people_folders(self):
        if not self.root or not self.cards:
            self.statusBar().showMessage("请先扫描素材文件夹，再按人物归档。", 5000)
            return
        if getattr(self.people, "worker", None) is not None:
            self.statusBar().showMessage("人物页仍在处理，请完成后再移动文件。", 5000)
            return
        if self.catalog is not None and getattr(self.catalog, "pending", None):
            self.statusBar().showMessage("评分和标记正在保存，完成后会自动打开归档确认…", 6000)
            try:
                self.catalog.idle.connect(
                    self.organize_people_folders,
                    Qt.ConnectionType.SingleShotConnection,
                )
            except Exception:
                pass
            return

        selected_destination = QFileDialog.getExistingDirectory(
            self,
            "选择按人物归档的目标文件夹",
            str(self.root),
        )
        if not selected_destination:
            return
        destination = Path(selected_destination).expanduser()
        if not destination.is_dir():
            QMessageBox.warning(self, "目标文件夹不可用", "所选目录不存在或无法访问，未移动任何文件。")
            return
        destination = destination.resolve()

        names_by_path = {}
        for card in self.cards:
            for entry in card.files:
                names = self._face_names_for_path(entry.path)
                if names:
                    names_by_path[normalized_path(entry.path)] = names

        plan = build_folder_plan(
            self.root,
            self.cards,
            names_by_path,
            conflict_policy="mark",
            destination_root=destination,
        )
        if not plan.moves:
            QMessageBox.information(
                self,
                "暂无可移动的照片",
                "没有需要移动的已命名人物照片。\n\n"
                + f"目标位置：{destination}\n"
                + (f"{plan.already_in_place} 组照片已经位于对应文件夹。\n" if plan.already_in_place else "")
                + (f"{len(plan.skipped)} 组被跳过，请查看详细信息。" if plan.skipped else "请先在人物页命名分组。"),
                detailedText=self._folder_plan_detail(plan),
            )
            return

        folder_counts = Counter(item.folder for item in plan.moves)
        summary = "\n".join(f"· {folder}：{count} 组" for folder, count in folder_counts.most_common(20))
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("按人物移动原文件")
        dialog.setText(
            f"将移动 {plan.card_count} 组照片、共 {plan.file_count} 个文件到所选目录下的人物文件夹。\n"
            f"目标位置：{destination}\n\n"
            f"{summary}\n\n"
            "同一照片的 RAW/JPG 等格式会一起移动，已有的 XMP 边车也会随文件移动；遇到已有文件夹或同名文件时会逐个询问合并、替换或保留两者。\n"
            "仍对应多个命名人物的照片会跳过。移动后会自动重新扫描并更新人脸、评分索引。"
        )
        dialog.setDetailedText(self._folder_plan_detail(plan))
        cancel_button = dialog.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        move_button = dialog.addButton("开始移动", QMessageBox.ButtonRole.AcceptRole)
        dialog.setDefaultButton(cancel_button)
        dialog.exec()
        if dialog.clickedButton() is not move_button:
            return
        if not self._resolve_folder_conflicts(plan):
            return
        if not plan.moves:
            QMessageBox.information(self, "没有需要移动的照片", "冲突照片均已跳过，未执行文件移动。")
            return

        from app_storage import data_root
        from face_groups import FaceLibrary
        face_db_path = FaceLibrary.database_path(self.root)
        catalog_db_path = Path(self.catalog.db.path) if self.catalog is not None else None
        backup_dir = Path(data_root()) / "conflict-backups" / QDateTime.currentDateTime().toString("yyyyMMdd-HHmmss")
        self.people.start("organize", plan, face_db_path, catalog_db_path, backup_dir)

    def _resolve_folder_conflicts(self, plan):
        """Interactively choose folder merge/copy-folder and file conflict actions."""
        used_destinations = set()
        folder_decisions = {}
        file_policy = None
        kept_moves = []
        destination_root = Path(getattr(plan, "destination_root", None) or plan.root)

        for move in list(plan.moves):
            target_dir = destination_root / move.folder
            folder_key = normalized_path(target_dir)

            if target_dir.exists() and folder_key not in folder_decisions:
                box = QMessageBox(self)
                box.setIcon(QMessageBox.Icon.Question)
                box.setWindowTitle("人物文件夹已存在")
                box.setText(
                    f"目标文件夹「{move.folder}」已存在。\n\n"
                    "合并：把本次照片放入该文件夹；随后可选择同名文件保留两者、替换或跳过。\n"
                    "保留两者：本次文件放入自动编号的新人物文件夹。"
                )
                merge_button = box.addButton("合并文件夹", QMessageBox.ButtonRole.AcceptRole)
                keep_folder_button = box.addButton("保留两者", QMessageBox.ButtonRole.ActionRole)
                skip_folder_button = box.addButton("跳过该人物", QMessageBox.ButtonRole.DestructiveRole)
                cancel_button = box.addButton("取消全部", QMessageBox.ButtonRole.RejectRole)
                box.setDefaultButton(merge_button)
                box.exec()
                clicked = box.clickedButton()
                if clicked is cancel_button:
                    return False
                if clicked is skip_folder_button:
                    folder_decisions[folder_key] = "skip"
                elif clicked is keep_folder_button:
                    folder_decisions[folder_key] = "keep"
                else:
                    folder_decisions[folder_key] = "merge"

            decision = folder_decisions.get(folder_key, "merge")
            if decision == "skip":
                plan.skipped.append(SkippedCard(
                    label=Path(move.primary_source).stem,
                    directory=str(Path(move.primary_source).parent),
                    reason="用户选择跳过已存在的人物文件夹",
                    people=[move.person],
                ))
                continue
            if decision == "keep" and target_dir.exists():
                new_leaf = unique_folder_name(destination_root, move.folder)
                retarget_card_move(move, destination_root / new_leaf)
                target_dir = destination_root / new_leaf

            has_file_conflict = move.conflict or any(
                Path(item.destination).exists()
                and not Path(item.destination).samefile(Path(item.source))
                if Path(item.destination).exists() and Path(item.source).exists()
                else Path(item.destination).exists()
                for item in move.files
            )
            if has_file_conflict:
                choice = file_policy
                if choice is None:
                    choice, apply_all = self._ask_file_conflict(move)
                    if choice == "cancel":
                        return False
                    if apply_all:
                        file_policy = choice
                if choice == "skip":
                    plan.skipped.append(SkippedCard(
                        label=Path(move.primary_source).stem,
                        directory=str(Path(move.primary_source).parent),
                        reason="同名文件冲突，用户选择跳过",
                        people=[move.person],
                    ))
                    continue
                if choice == "replace":
                    for item in move.files:
                        destination = Path(item.destination)
                        source = Path(item.source)
                        same = False
                        try:
                            same = destination.exists() and source.exists() and destination.samefile(source)
                        except OSError:
                            same = False
                        if destination.exists() and not same:
                            item.replace = True
                    move.conflict = False
                else:
                    stem = available_common_stem(target_dir, move, reserved=used_destinations)
                    retarget_card_move(move, target_dir, stem)

            for item in move.files:
                used_destinations.add(normalized_path(item.destination))
            kept_moves.append(move)

        plan.moves = kept_moves
        return True

    def _ask_file_conflict(self, move):
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("同名文件冲突")
        box.setText(
            f"「{Path(move.primary_destination).name}」在文件夹「{move.folder}」中已存在。\n\n"
            "保留两者会自动加序号；替换会先用备份目录保存旧文件，再移动新文件；跳过则不移动这一组。"
        )
        keep_button = box.addButton("保留两者", QMessageBox.ButtonRole.AcceptRole)
        replace_button = box.addButton("替换旧文件", QMessageBox.ButtonRole.DestructiveRole)
        skip_button = box.addButton("跳过此组", QMessageBox.ButtonRole.ActionRole)
        cancel_button = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        apply_all = QCheckBox("本次所有同名冲突使用相同选择")
        box.setCheckBox(apply_all)
        box.setDefaultButton(keep_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is replace_button:
            return "replace", apply_all.isChecked()
        if clicked is skip_button:
            return "skip", apply_all.isChecked()
        if clicked is cancel_button or clicked is None:
            return "cancel", False
        return "number", apply_all.isChecked()

    @staticmethod
    def _folder_plan_detail(plan):
        lines = []
        if getattr(plan, "already_in_place", 0):
            lines.append(f"已在目标文件夹：{plan.already_in_place} 组")
        skipped = getattr(plan, "skipped", [])
        if skipped:
            lines.append("")
            lines.append(f"跳过 {len(skipped)} 组：")
            for item in skipped[:80]:
                people = "、".join(getattr(item, "people", []) or [])
                suffix = f"（{people}）" if people else ""
                lines.append(f"- {item.label}{suffix}：{item.reason}")
            if len(skipped) > 80:
                lines.append(f"……另有 {len(skipped) - 80} 组")
        return "\n".join(lines)

    def handle_people_folder_report(self, report):
        moved_cards = report.get("moved_cards", []) if report else []
        failures = report.get("failures", []) if report else []
        skipped = report.get("skipped", []) if report else []

        if moved_cards:
            first = moved_cards[0]
            self.restore_selection = (
                first.get("new_card_key"),
                Path(first.get("primary_destination", "")),
            )

        lines = [
            f"已移动 {len(moved_cards)} 组照片、{report.get('moved_files', 0)} 个文件。",
        ]
        if report.get("already_in_place"):
            lines.append(f"{report['already_in_place']} 组原本已在对应文件夹。")
        replaced = report.get("replaced_files", []) if report else []
        if replaced:
            lines.append(f"替换了 {len(replaced)} 个同名旧文件，旧文件已备份。")
        if skipped:
            lines.append(f"跳过 {len(skipped)} 组多人或异常照片。")
        if failures:
            lines.append(f"{len(failures)} 组移动失败并已回滚。")

        detail = []
        for item in skipped[:80]:
            people = "、".join(item.get("people", []) or [])
            detail.append(f"- {item.get('label', '')}{('（' + people + '）') if people else ''}：{item.get('reason', '')}")
        for item in failures[:80]:
            detail.append(f"- {item.get('label', '')}：{item.get('error', '')}")
        if replaced:
            detail.append("")
            detail.append("已替换文件备份：")
            for item in replaced[:40]:
                detail.append(f"- {item.get('destination', '')} -> {item.get('backup', '')}")

        if failures:
            QMessageBox.warning(self, "人物归档完成，但有失败项", "\n".join(lines), detailedText="\n".join(detail))
        elif skipped:
            QMessageBox.information(self, "人物归档完成", "\n".join(lines), detailedText="\n".join(detail))
        else:
            self.statusBar().showMessage(lines[0], 6000)

        if moved_cards:
            self.scan()

    def filter_by_person_name(self, name):
        if not name:
            return
        if self.mode.currentIndex() == 2:
            self.mode.setCurrentIndex(0)
        self.active_person_filter = str(name)
        self.search.setText(str(name))
        self.search_timer.stop()
        self.filter()
        self.statusBar().showMessage(f'已按人物「{name}」筛选当前图库。', 4000)

    def toggle_current_faces(self, enabled):
        self.prefs.setValue("facesEnabled", bool(enabled))
        self.prefs.sync()
        if hasattr(self, "people"):
            self.people.toggle.blockSignals(True)
            self.people.toggle.setChecked(bool(enabled))
            self.people.toggle.blockSignals(False)
        if not enabled:
            self.face_generation += 1
            self.current_face_request = None
            self.current_face_path = None
            self.pending_face_name = None
            if hasattr(self, "face_overlay"):
                self.face_overlay.clear_faces()
            self.statusBar().showMessage('已关闭当前照片的人脸框。', 2500)
            return
        card = self.current_card()
        if card and 0 <= self.file_index < len(card.files):
            self.current_face_request = None
            self._schedule_face_detection(str(card.files[self.file_index].path))
        else:
            self.statusBar().showMessage('请先选择一张照片，再检测人脸。', 3500)

    def _schedule_face_detection(self, path):
        if getattr(self, "closing", False) or not self.root or not hasattr(self, "face_button"):
            return
        if not self.face_button.isChecked() or self.mode.currentIndex() != 0:
            return
        path = str(path)
        if self.current_face_request == path:
            return
        try:
            resolved = Path(path).resolve()
            resolved.relative_to(self.root.resolve())
        except Exception:
            if hasattr(self, "face_overlay"):
                self.face_overlay.clear_faces()
            return
        path = str(resolved)
        path_key = normalized_path(path)
        if self.current_face_path and path_key != self.current_face_path:
            self.pending_face_name = None
            if hasattr(self, "face_overlay"):
                self.face_overlay.clear_faces()
            self.current_face_path = None
        self.current_face_request = path
        self.face_generation += 1
        serial = self.face_generation
        self.statusBar().showMessage('正在检测当前照片中的人脸…')
        self._run_face_worker(FaceLibraryWorker(
            self.root,
            "detect",
            {"path": path, "serial": serial},
            library_settings=self.face_library_settings(),
        ))

    def _run_face_worker(self, worker):
        if getattr(self, "closing", False):
            return
        self.workers.append(worker)
        worker.done.connect(self._face_worker_done)
        worker.failed.connect(self._face_worker_failed)
        worker.finished.connect(lambda w=worker: self.release(w))
        worker.start()

    def _update_face_name_map(self, relative_map):
        if not self.root:
            return
        root = self.root.resolve()
        self.face_names_by_path = {
            normalized_path(root / relative_path): list(names)
            for relative_path, names in (relative_map or {}).items()
        }
        if self.search.text().strip():
            self.filter()

    def _face_worker_done(self, action, payload):
        if getattr(self, "closing", False):
            return
        if action == "groups":
            self.face_group_records = list(payload.get("groups", []))
            self._update_face_name_map(payload.get("names", {}))
            if self.person_popup.isVisible():
                self.person_popup.set_groups(self.face_group_records)
            return
        if action in ("detect", "manual"):
            serial = payload.get("serial")
            if serial is not None and serial != self.face_generation:
                return
            if not self.face_button.isChecked() or self.mode.currentIndex() != 0:
                return
            self._update_face_name_map(payload.get("names", {}))
            current = self.current_card()
            current_path = str(current.files[self.file_index].path) if current and current.files else ""
            if payload.get("path") and Path(payload["path"]) == Path(current_path):
                faces = payload.get("faces", [])
                self.current_face_path = normalized_path(payload["path"])
                self.current_face_meta = {
                    "key": payload.get("key"),
                    "source_path": payload.get("source_path"),
                    "width": payload.get("width", 0),
                    "height": payload.get("height", 0),
                    "raw_width": payload.get("raw_width", 0),
                    "raw_height": payload.get("raw_height", 0),
                    "orientation": payload.get("orientation", 1),
                }
                self.face_overlay.set_faces(
                    faces, payload.get("width", 0), payload.get("height", 0)
                )
                proxy_note = ""
                source_path = payload.get("source_path")
                if source_path and Path(source_path) != Path(payload["path"]):
                    proxy_note = f'（使用同源 {Path(source_path).suffix.upper().lstrip(".")} 预览图）'
                if action == "manual":
                    if payload.get("face_ids"):
                        self._apply_face_label_payload(payload)
                    elif payload.get("face_id") is not None:
                        self.statusBar().showMessage("已添加手动人脸框，请输入姓名。", 3000)
                        self.name_face(int(payload["face_id"]))
                elif not self._resolve_pending_face_name(faces):
                    if faces:
                        self.statusBar().showMessage(f'检测到 {len(faces)} 张人脸{proxy_note}；点击或拖拽人脸框可命名。', 4500)
                    elif self.pending_face_name:
                        self.statusBar().showMessage(f'未自动检测到人脸{proxy_note}；可直接在照片上拖拽框选面部。', 6000)
                    else:
                        self.statusBar().showMessage(f'当前照片未检测到人脸{proxy_note}；可拖拽手动框选。', 4500)
            return
        if action == "label":
            self._apply_face_label_payload(payload)
            return
        if action == "delete":
            self._apply_face_delete_payload(payload)
            return

    def _apply_face_label_payload(self, payload):
        if payload.get("deleted"):
            self._apply_face_delete_payload(payload)
            return
        self.face_group_records = list(payload.get("groups", []))
        self._update_face_name_map(payload.get("names", {}))
        if self.person_popup.isVisible():
            self.person_popup.set_groups(self.face_group_records)
        face_ids = set(payload.get("face_ids", []))
        name = payload.get("name", "")
        for face in getattr(self.face_overlay, "faces", []):
            if int(face.get("face_id", -1)) in face_ids:
                face["name"] = name
        self.face_overlay.update()
        self.pending_face_name = None
        current = self.current_card()
        if current and current.files and self.current_face_path == normalized_path(current.files[self.file_index].path):
            self.person.setText(name)
        matched = int(payload.get("auto_matched", 0))
        self.statusBar().showMessage(
            f'已检测到{matched}个相似人脸，已自动命名', 6000
        )
        if self.mode.currentIndex() == 2 and hasattr(self, "people") and self.people.worker is None:
            self.people.start("reload")

    def _apply_face_delete_payload(self, payload):
        self.face_group_records = list(payload.get("groups", []))
        self._update_face_name_map(payload.get("names", {}))
        if self.person_popup.isVisible():
            self.person_popup.set_groups(self.face_group_records)
        deleted_id = payload.get("deleted_face_id")
        current = self.current_card()
        current_path = str(current.files[self.file_index].path) if current and current.files else ""
        overlay_ids = {
            int(face.get("face_id", -1)) for face in getattr(self.face_overlay, "faces", [])
        }
        path_matches = bool(
            payload.get("path")
            and current_path
            and Path(payload["path"]) == Path(current_path)
        )
        if path_matches or (deleted_id is not None and int(deleted_id) in overlay_ids):
            if path_matches and "faces" in payload:
                self.face_overlay.set_faces(
                    payload.get("faces", []), payload.get("width", 0), payload.get("height", 0)
                )
            else:
                self.face_overlay.faces = [
                    face for face in self.face_overlay.faces
                    if int(face.get("face_id", -1)) != int(deleted_id)
                ]
                self.face_overlay.update()
            if self.face_overlay.selected_face_id == deleted_id:
                self.face_overlay.selected_face_id = None
            names = []
            for face in self.face_overlay.faces:
                name = str(face.get("name") or "").strip()
                if name and name not in names:
                    names.append(name)
            self.person.setText("、".join(names))
        self.pending_face_name = None
        self.statusBar().showMessage('已删除人脸框；原图、评分和边车文件未改动。', 4500)
        if self.mode.currentIndex() == 2 and hasattr(self, "people") and self.people.worker is None:
            self.people.start("reload")

    def _enable_manual_face_fallback(self):
        """Keep the visible preview interactive when automatic detection fails."""
        if not self.root or not getattr(self, "face_button", None) or not self.face_button.isChecked():
            return False
        if self.mode.currentIndex() != 0 or not hasattr(self, "face_overlay"):
            return False
        card = self.current_card()
        if not card or not card.files or not (0 <= self.file_index < len(card.files)):
            return False
        path = Path(card.files[self.file_index].path)
        pix = self.cache.get(str(path))
        if pix is None or pix.isNull() or pix.width() <= 1 or pix.height() <= 1:
            return False
        try:
            from face_groups import FaceLibrary, face_detection_source
            source = Path(face_detection_source(path))
            key = FaceLibrary.relative_key(self.root, source)
        except Exception:
            source = path
            try:
                key = path.resolve().relative_to(self.root.resolve()).as_posix()
            except Exception:
                return False
        orientation, raw_w, raw_h, display_w, display_h = read_image_orientation_size(source)
        if display_w <= 1 or display_h <= 1:
            # Preview pixels are already display-oriented; keep normalized dragging usable
            # even when the source header cannot be decoded.
            orientation, raw_w, raw_h = 1, pix.width(), pix.height()
            display_w, display_h = pix.width(), pix.height()
        self.current_face_request = str(path.resolve())
        self.current_face_path = normalized_path(path)
        self.current_face_meta = {
            "key": key,
            "source_path": str(source),
            "width": display_w,
            "height": display_h,
            "raw_width": raw_w,
            "raw_height": raw_h,
            "orientation": orientation,
            "manual_fallback": True,
        }
        self.face_overlay.set_faces([], display_w, display_h)
        self.face_overlay.raise_()
        self.face_overlay.update()
        return True

    def _face_worker_failed(self, action, message):
        if action == "detect":
            decode_failure = "无法解码图片" in message
            fallback_ready = False if decode_failure else self._enable_manual_face_fallback()
            if not fallback_ready:
                self.current_face_request = None
                self.current_face_path = None
                self.current_face_meta = None
                self.pending_face_name = None
                if hasattr(self, "face_overlay"):
                    self.face_overlay.clear_faces()
            if decode_failure:
                message = f'{message}；可在同目录放置同名 JPG/JPEG，或先导出为 JPG/PNG 后再手动框选'
                self.statusBar().showMessage(f'当前图片无法建立框选预览：{message}', 7000)
            elif fallback_ready:
                prefix = f'自动人脸识别暂不可用：{message}' if message else '自动人脸识别暂不可用'
                suffix = '；请在照片上拖拽框选面部并命名。'
                if self.pending_face_name:
                    suffix = f'；仍可直接拖拽框选，将命名为「{self.pending_face_name}」。'
                self.statusBar().showMessage(prefix + suffix, 7000)
            else:
                self.statusBar().showMessage(f'当前图片人脸识别不可用：{message}', 6000)
        elif action in ("label", "manual"):
            QMessageBox.warning(self, '人物命名失败', message)
        elif action == "delete":
            self.statusBar().showMessage(f'删除人脸框失败：{message}', 5000)
        else:
            self.statusBar().showMessage(message, 4000)

    def _face_names_for_path(self, path):
        if not path:
            return []
        key = normalized_path(path)
        lookup_keys = [key]
        try:
            from face_groups import face_detection_source
            proxy_path = face_detection_source(path)
            if proxy_path != Path(path):
                proxy_key = normalized_path(proxy_path)
                if proxy_key not in lookup_keys:
                    lookup_keys.append(proxy_key)
        except Exception:
            pass
        names = []
        for lookup_key in lookup_keys:
            for name in self.face_names_by_path.get(lookup_key, []):
                if name and name not in names:
                    names.append(name)
        current = self.current_card()
        if current and current.files and key == normalized_path(current.files[self.file_index].path):
            for face in getattr(self.face_overlay, "faces", []):
                name = str(face.get("name") or "").strip()
                if name and name not in names:
                    names.append(name)
        return names

    def _display_person_text(self, path, catalog_person=""):
        names = self._face_names_for_path(path)
        if names:
            return "、".join(names)
        return catalog_person or ""

    def draw_manual_face(self, nx, ny, nw, nh):
        if not self.root or not self.current_face_meta:
            self.statusBar().showMessage("请先开启右上角人脸检测，再拖拽框选。", 4000)
            return
        meta = self.current_face_meta
        width, height = int(meta.get("width") or 0), int(meta.get("height") or 0)
        if width <= 1 or height <= 1 or not meta.get("key"):
            self.statusBar().showMessage("当前预览缺少尺寸信息，无法保存手动人脸框。", 5000)
            return
        display_box = (nx * width, ny * height, nw * width, nh * height)
        orientation = int(meta.get("orientation") or 1)
        inverse_orientation = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 8, 7: 7, 8: 6}.get(orientation, 1)
        if inverse_orientation != 1:
            box = _orient_face_box(display_box, width, height, inverse_orientation)
        else:
            box = display_box
        name = self.pending_face_name
        self.statusBar().showMessage("正在保存手动人脸框…")
        self._run_face_worker(FaceLibraryWorker(
            self.root,
            "manual",
            {
                "path": self.current_face_request or self.current_face_path,
                "key": meta["key"],
                "source_path": meta["source_path"],
                "box": box,
                "width": width,
                "height": height,
                "raw_width": meta.get("raw_width"),
                "raw_height": meta.get("raw_height"),
                "orientation": orientation,
                "name": name or "",
            },
            library_settings=self.face_library_settings(),
        ))

    def _assign_face_name(self, face_id, name):
        name = (name or "").strip()
        if not self.root or not name:
            return
        self.statusBar().showMessage('正在匹配相似人脸…')
        self._run_face_worker(FaceLibraryWorker(
            self.root,
            "label",
            {"face_id": int(face_id), "name": name},
            library_settings=self.face_library_settings(),
        ))

    def _delete_face(self, face_id):
        if not self.root:
            return
        meta = self.current_face_meta or {}
        card = self.current_card()
        current_path = (
            str(card.files[self.file_index].path)
            if card and card.files and 0 <= self.file_index < len(card.files)
            else ""
        )
        self.statusBar().showMessage('正在删除人脸框…')
        self._run_face_worker(FaceLibraryWorker(
            self.root,
            "delete",
            {
                "face_id": int(face_id),
                "path": current_path or self.current_face_request or "",
                "source_path": meta.get("source_path") or "",
                "width": int(meta.get("width") or 0),
                "height": int(meta.get("height") or 0),
                "raw_width": int(meta.get("raw_width") or 0),
                "raw_height": int(meta.get("raw_height") or 0),
                "orientation": int(meta.get("orientation") or 1),
            },
            library_settings=self.face_library_settings(),
        ))

    def _resolve_pending_face_name(self, faces):
        name = self.pending_face_name
        if not name:
            return False
        if len(faces) == 1:
            self._assign_face_name(faces[0]["face_id"], name)
        elif len(faces) > 1:
            self.statusBar().showMessage('当前照片有多张人脸，请点击要分配姓名的人脸；也可以拖拽新增人脸框。', 5000)
        else:
            self.statusBar().showMessage('未检测到人脸；请在照片上拖拽框选要命名的面部。', 6000)
        return True

    def name_face(self, face_id):
        if not self.root:
            return
        face = next((item for item in self.face_overlay.faces if item.get("face_id") == face_id), None)
        if face is None:
            return
        if self.pending_face_name:
            name = self.pending_face_name
            self.pending_face_name = None
            self._assign_face_name(face_id, name)
            return
        known = [
            (str(name), int(count or 0))
            for _id, name, count in self.face_group_records
            if str(name or "").strip()
        ]
        current_name = str(face.get("name") or "").strip()
        current_key = normalize_person_name(current_name).casefold()
        if current_name and all(
            normalize_person_name(name).casefold() != current_key for name, _count in known
        ):
            known.insert(0, (current_name, 0))
        name, ok = FaceNameDialog.get_name(self, known, current_name=current_name)
        if not ok:
            return
        name = (name or "").strip()
        if not name:
            self._delete_face(face_id)
            return
        self._assign_face_name(face_id, name)

    def save_person(self):
        card = self.current_card()
        if not card or not card.files or not self.root:
            return
        name = self.person.text().strip()
        if not name:
            faces = list(getattr(self.face_overlay, "faces", []))
            selected_id = getattr(self.face_overlay, "selected_face_id", None)
            selected = next((face for face in faces if face.get("face_id") == selected_id), None)
            if selected is not None and str(selected.get("name") or "").strip():
                self._delete_face(selected["face_id"])
                return
            if len(faces) == 1 and str(faces[0].get("name") or "").strip():
                self._delete_face(faces[0]["face_id"])
                return
            self.statusBar().showMessage('请输入要匹配的人物姓名；选择已命名人脸并留空可删除人脸框。', 4000)
            return
        path = str(card.files[self.file_index].path)
        faces = list(getattr(self.face_overlay, "faces", []))
        selected_id = getattr(self.face_overlay, "selected_face_id", None)
        selected = next((face for face in faces if face.get("face_id") == selected_id), None)

        if selected is not None:
            self._assign_face_name(selected["face_id"], name)
            return
        if len(faces) == 1:
            self._assign_face_name(faces[0]["face_id"], name)
            return
        if len(faces) > 1:
            self.pending_face_name = name
            self.statusBar().showMessage('当前照片有多张人脸，请点击要分配该姓名的人脸；没有合适框时可拖拽新增。', 5000)
            return

        self.pending_face_name = name
        if not self.face_button.isChecked():
            self.face_button.setChecked(True)
        elif self.current_face_request != path:
            self._schedule_face_detection(path)
        elif self.current_face_meta:
            self.statusBar().showMessage('未检测到人脸；请直接在照片上拖拽框选面部，框选后会使用该姓名。', 6000)
        else:
            self.statusBar().showMessage('正在识别人脸，完成后将自动匹配姓名…', 3000)
    def batch_person(self):
        c=self.current_card();
        if not c or not self._may_mark():return
        value,ok=QInputDialog.getText(self,'同目录批量人物',f'设置目录 {c.directory} 下所有素材组的人物名：',text=self.person.text())
        if ok:
            self.catalog.apply_person_to_directory(self.cards, c.directory, value.strip())
            self.statusBar().showMessage("正在后台批量保存人物标签…")

    def _directory_saved(self, count):
        if getattr(self, "closing", False): return
        self.refresh_captions = True
        self.filter()  # Uses the latest search/scope, in CATALOG_BATCH-row timer steps.
        self.show_details()
        self.statusBar().showMessage(f"已批量更新 {count} 组", 6000)

    def updated(self,warnings,msg,rows=None):
        affected = (self.current_index,) if rows is None else tuple(rows)
        for row in affected: self.cards_view.item(row).setText(self.caption(self.cards[row]))
        self.show_details()
        if self.filter_cursor is not None or self.search_timer.isActive(): self.filter()
        else: self._filter_rows(affected)
        self.statusBar().showMessage(msg,4000)
        if warnings:QMessageBox.warning(self,'标记写入提醒','\n'.join(warnings[:6]))
    def fullscreen(self):
        if self.current_card():
            Fullscreen(self).exec()
            if self.current_card(): self.show_details(); self.load_preview()
    def _update_zip_from_mime(self, mime):
        if mime is None or not mime.hasUrls(): return None
        for url in mime.urls():
            if url.isLocalFile():
                path = Path(url.toLocalFile())
                if path.suffix.lower() == '.zip': return path
        return None
    def dragEnterEvent(self, event):
        if self._update_zip_from_mime(event.mimeData()): event.acceptProposedAction()
        else: event.ignore()
    def dragMoveEvent(self, event):
        if self._update_zip_from_mime(event.mimeData()): event.acceptProposedAction()
        else: event.ignore()
    def dropEvent(self, event):
        path = self._update_zip_from_mime(event.mimeData())
        if path is None: event.ignore(); return
        event.acceptProposedAction(); self.start_update_from_zip(path)
    def start_update_from_zip(self, path):
        if getattr(self, '_update_progress', None) is not None:
            return False
        try:
            info = updater.inspect_update_package(path)
        except updater.UpdatePackageError as exc:
            QMessageBox.warning(self, '无法更新', str(exc)); return False
        if not getattr(sys, 'frozen', False):
            QMessageBox.information(self, '仅便携版支持更新', '拖拽更新包自动更新仅在打包后的便携版中可用。'); return False
        target = updater.application_dir()
        if not (target / updater.EXE_NAME).is_file():
            QMessageBox.warning(self, '无法更新', '找不到当前 LocalFrame.exe。'); return False
        en = self.language == 'en'
        incoming_version = updater.version_tuple(info.version)
        current_version = updater.version_tuple(APP_VERSION)
        if not incoming_version:
            if en:
                message = ('This archive has no version metadata (update.json), so it cannot be verified. '
                           f'Please use a package such as LocalFrame-{APP_VERSION}-Portable-Models.zip.')
            else:
                message = ('更新包缺少版本信息（update.json），无法确认版本，已取消更新。\n'
                           f'请拖入新版便携包，例如 LocalFrame-{APP_VERSION}-Portable-Models.zip；'
                           '不要拖入旧的 LocalFrame.zip。')
            QMessageBox.warning(self, 'Incompatible update package' if en else '更新包版本无效', message)
            return False
        if incoming_version < current_version:
            if en:
                message = (f'Current version is v{APP_VERSION}, but this package is v{info.version}. '
                           'Older packages cannot be installed over a newer version.')
            else:
                message = (f'当前版本为 v{APP_VERSION}，该更新包为较旧的 v{info.version}。\n'
                           '不能使用旧包覆盖新版本，已取消更新。')
            QMessageBox.warning(self, 'Older update package' if en else '更新包版本较旧', message)
            return False
        version_line = f'v{info.version}' if info.version and info.version != '未知版本' else ('new version' if en else '新版本')
        if en:
            prompt = (f'LocalFrame {version_line} detected (signed by {info.author}).\n\n'
                      'Only application files will be replaced. Settings, indexes, face data in LocalFrameData '
                      'and your photos will not be changed.\nThe application will restart automatically after updating.'
                      '\n\nUpdate now?')
        else:
            prompt = (f'检测到 LocalFrame {version_line}（签名：{info.author}）。\n\n'
                      '将只替换程序文件，LocalFrameData 中的设置、索引和人脸数据以及照片都不会被改动。\n'
                      '更新完成后应用会自动重启。\n\n现在更新吗？')
        answer = QMessageBox.question(self, 'Confirm update' if en else '确认更新', prompt)
        if answer != QMessageBox.StandardButton.Yes: return False
        import time
        work = target / f'.localframe-update-{int(time.time())}-{os.getpid()}'
        dialog = UpdateProgressDialog(self, version_line, Path(path).name)
        self._update_progress = dialog
        worker = UpdateStageWorker(path, work, info, target, os.getpid(), self)
        self._update_worker = worker
        worker.progress.connect(self._on_update_progress)
        worker.ready.connect(self._on_update_ready)
        worker.failed.connect(self._on_update_failed)
        dialog.finished.connect(lambda _code, d=dialog: self._clear_update_progress(d))
        dialog.set_progress(0, '正在准备更新…' if not en else 'Preparing update…',
                            '正在读取更新包' if not en else 'Reading update package')
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        worker.start()
        return True

    def _clear_update_progress(self, dialog):
        if getattr(self, '_update_progress', None) is dialog:
            self._update_progress = None
            self._update_worker = None

    def _on_update_progress(self, done, total, relative):
        dialog = getattr(self, '_update_progress', None)
        if dialog is None:
            return
        en = self.language == 'en'
        ratio = max(0.0, min(1.0, done / max(1, total)))
        percent = min(90, 2 + int(ratio * 88))
        detail = f'{format_bytes(done)} / {format_bytes(total)}  {relative}'
        dialog.set_progress(percent, 'Extracting update files…' if en else '正在解压更新文件…', detail)

    def _on_update_ready(self, _plan):
        dialog = getattr(self, '_update_progress', None)
        if dialog is None:
            return
        en = self.language == 'en'
        dialog.set_progress(96, 'Starting update helper…' if en else '正在启动更新程序…',
                            'The window will close and LocalFrame will restart automatically.' if en
                            else '即将关闭当前窗口并自动重启 LocalFrame，请稍候…')
        QTimer.singleShot(700, self._finish_update_restart)

    def _finish_update_restart(self):
        dialog = getattr(self, '_update_progress', None)
        if dialog is not None:
            en = self.language == 'en'
            dialog.set_progress(100, 'Update ready, restarting…' if en else '更新准备完成，正在重启…',
                                'LocalFrame will reopen in a moment.' if en else '新版本即将重新打开。')
            self._update_progress = None
            dialog.finish()
        self._update_worker = None
        self._updating = True
        self.close()

    def _on_update_failed(self, message):
        dialog = getattr(self, '_update_progress', None)
        if dialog is None:
            QMessageBox.warning(self, '更新失败', message)
            return
        dialog.set_failed(message)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            mime = getattr(event, 'mimeData', lambda: None)()
            path = self._update_zip_from_mime(mime)
            if path is not None:
                event.acceptProposedAction()
                if event.type() == QEvent.Type.Drop:
                    QTimer.singleShot(0, lambda p=path: self.start_update_from_zip(p))
                return True
        if obj is getattr(self, "preview", None) and event.type() == QEvent.Resize:
            card = self.current_card()
            if card and 0 <= self.file_index < len(card.files):
                pix = self.cache.get(str(card.files[self.file_index].path))
                if pix is not None: self.show_pix(obj, pix)
        if event.type() == QEvent.Type.Enter and obj in getattr(self, "filter_rating_buttons", ()):
            try:
                threshold = self.filter_rating_buttons.index(obj) + 1
            except ValueError:
                threshold = 0
            if threshold:
                self._show_filter_star_menu(threshold)
        elif event.type() == QEvent.Type.Leave and (obj is getattr(self, "filter_popover", None) or obj in getattr(self, "filter_rating_buttons", ())):
            timer = getattr(self, "filter_star_hide_timer", None)
            if timer is not None:
                timer.start()
        return super().eventFilter(obj, event)
    def closeEvent(self,e):
        if getattr(self, "draining_close", False): e.ignore(); return
        overlay = getattr(self, "_onboarding_overlay", None)
        if overlay is not None:
            try: overlay.finish(True)
            except Exception: pass
        self.draining_close = True
        self.closing = True
        for w in self.workers:
            if isinstance(w,(ScanWorker, PeopleWorker, FaceLibraryWorker)) and w.isRunning(): w.requestInterruption()
        # Drain queued writes/decodes without freezing the native event loop on exit.
        if self.catalog:
            self.retire_catalog(self.catalog)
        if self.workers or (self.catalog and self.catalog.pending):
            from PySide6.QtCore import QEventLoop
            loop = QEventLoop(); timer = QTimer(); timer.setInterval(30)
            timer.timeout.connect(lambda: loop.quit() if not self.workers
                                  and not (self.catalog and self.catalog.pending) else None)
            self.setEnabled(False); self.statusBar().showMessage("正在等待后台任务完成并保存标记…")
            timer.start(); loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents); timer.stop()
        self.catalog = None
        self.draining_close = False
        e.accept()

def main():
    if sys.platform == 'win32':
        import ctypes
        global _APP_MUTEX_HANDLE
        create_mutex = ctypes.windll.kernel32.CreateMutexW
        create_mutex.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        create_mutex.restype = ctypes.c_void_p
        _APP_MUTEX_HANDLE = create_mutex(None, False, 'Local\\LocalFrameRunning-6322B1A6-703B-41B7-91BB-B807772C6C3B')
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f'LocalFrame.Desktop.{APP_VERSION}')
    except (AttributeError, OSError):
        pass
    app=QApplication(sys.argv); app.setApplicationName('LocalFrame'); app.setOrganizationName('LocalFrame'); app.setApplicationVersion(APP_VERSION); app.setStyle('Fusion')
    icon=app_icon()
    if not icon.isNull(): app.setWindowIcon(icon)
    win=MainWindow(); win.setWindowIcon(icon); win.show()
    if os.environ.get('LOCALFRAME_SMOKE_TEST'):
        QTimer.singleShot(800,win.close)
        QTimer.singleShot(1200,app.quit)
    return app.exec()
if __name__=='__main__':raise SystemExit(main())
