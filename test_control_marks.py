import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter
from PySide6.QtWidgets import QApplication, QListWidget, QStyle, QStyleOptionViewItem

from film_widgets import FilmCaptionDelegate
from line_icons import line_icon


class ControlMarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_rating_fill_at_two_pixel_densities(self):
        icon = line_icon("star", QColor("#262726"))
        for ratio in (1, 2):
            def center(state):
                image = icon.pixmap(QSize(16, 16), ratio, QIcon.Normal, state).toImage()
                return image.pixelColor(image.width() // 2, image.height() // 2)
            self.assertEqual(center(QIcon.Off).alpha(), 0)
            self.assertEqual(center(QIcon.On), QColor("#262726"))

    def test_marker_only_on_selected_filmstrip_frame(self):
        view = QListWidget()
        view.setGridSize(QSize(120, 96))
        view.addItem("Frame 01")
        delegate = FilmCaptionDelegate(view)
        delegate.marker_color = QColor("#ed210a")
        for selected, wrapping, flow, expected in (
            (True, False, view.Flow.LeftToRight, 48),
            (False, False, view.Flow.LeftToRight, 0),
            (True, True, view.Flow.LeftToRight, 0),
            (True, False, view.Flow.TopToBottom, 0),
        ):
            view.setFlow(flow)
            view.setWrapping(wrapping)
            option = QStyleOptionViewItem()
            option.rect = QRect(0, 0, 120, 96)
            if selected:
                option.state |= QStyle.State_Selected
            image = QImage(option.rect.size(), QImage.Format_ARGB32)
            image.fill(Qt.transparent)
            with QPainter(image) as painter:
                delegate.paint(painter, option, view.model().index(0, 0))
            pixels = sum(image.pixelColor(x, y) == delegate.marker_color
                         for x in range(image.width()) for y in range(image.height()))
            self.assertEqual(pixels, expected)
