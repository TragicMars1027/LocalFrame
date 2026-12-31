"""LocalFrame control marks on a shared 16-unit drawing grid."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QLabel


_LINES = {
    "layout": [((6, 3), (6, 13))],
    "search": [((10, 10), (14, 14))],
    "filter": [((2, 3), (14, 3), (9, 8), (9, 12), (7, 13), (7, 8), (2, 3))],
    "size": [((3, 8), (7, 4)), ((3, 5), (3, 8), (6, 8)),
             ((9, 12), (13, 8)), ((10, 8), (13, 8), (13, 11))],
    "settings": [((2, 5), (5, 5)), ((9, 5), (14, 5)),
                 ((2, 11), (8, 11)), ((12, 11), (14, 11))],
    "keep": [((2.5, 8), (6, 11.5), (13.5, 4))],
    "reject": [((3.5, 3.5), (12.5, 12.5)), ((12.5, 3.5), (3.5, 12.5))],
    "star": [((8, 1.5), (10, 5.7), (14.6, 6.4), (11.3, 9.6), (12.1, 14.1),
              (8, 12), (3.9, 14.1), (4.7, 9.6), (1.4, 6.4), (6, 5.7))],
}


def _paint(painter, rect, name, color, filled=False):
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(rect.x(), rect.y())
    painter.scale(rect.width() / 16, rect.height() / 16)
    painter.setPen(QPen(color, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.setBrush(color if filled and name == "star" else Qt.NoBrush)
    if name == "layout":
        painter.drawRoundedRect(QRectF(1.5, 2.5, 13, 11), 1.5, 1.5)
    elif name == "search":
        painter.drawEllipse(QRectF(2, 2, 9.5, 9.5))
    elif name == "settings":
        for x, y in ((5, 3), (8, 9)):
            painter.drawEllipse(QRectF(x, y, 4, 4))
    elif name == "grid":
        painter.drawRoundedRect(QRectF(2.5, 2.5, 4.8, 4.8), 1.2, 1.2)
        painter.drawRoundedRect(QRectF(8.7, 2.5, 4.8, 4.8), 1.2, 1.2)
        painter.drawRoundedRect(QRectF(2.5, 8.7, 4.8, 4.8), 1.2, 1.2)
        painter.drawRoundedRect(QRectF(8.7, 8.7, 4.8, 4.8), 1.2, 1.2)
    elif name == "list":
        for y in (3.5, 8, 12.5):
            painter.drawLine(QPointF(5.5, y), QPointF(13.5, y))
        painter.drawEllipse(QPointF(3, 3.5), .7, .7)
        painter.drawEllipse(QPointF(3, 8), .7, .7)
        painter.drawEllipse(QPointF(3, 12.5), .7, .7)
    elif name == "people":
        painter.drawEllipse(QRectF(5.2, 2.4, 5.6, 5.6))
        path = QPainterPath()
        path.moveTo(2.8, 13.6)
        path.cubicTo(3.2, 10.4, 5.4, 9.2, 8, 9.2)
        path.cubicTo(10.6, 9.2, 12.8, 10.4, 13.2, 13.6)
        painter.drawPath(path)
    for points in _LINES.get(name, ()):
        line = QPolygonF([QPointF(x, y) for x, y in points])
        if name == "star":
            painter.drawPolygon(line)
        else:
            painter.drawPolyline(line)
    painter.restore()


class LineLabel(QLabel):
    def __init__(self, name, size=14):
        super().__init__()
        self.name = name
        self.setObjectName("sidebarIcon")
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        painter = QPainter(self)
        _paint(painter, self.rect(), self.name, self.palette().windowText().color())
        painter.end()


def line_icon(name, color, on_color=None):
    """Supply native-resolution variants and a filled checked-state rating."""
    icon = QIcon()
    states = (QIcon.Off, QIcon.On) if on_color is not None or name == "star" else (QIcon.Off,)
    for state in states:
        draw_color = QColor(on_color) if state == QIcon.On and on_color is not None else color
        for ratio in (1, 2, 3):
            pixmap = QPixmap(16 * ratio, 16 * ratio)
            pixmap.setDevicePixelRatio(ratio)
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            _paint(painter, QRectF(0, 0, 16, 16), name, draw_color, state == QIcon.On)
            painter.end()
            icon.addPixmap(pixmap, QIcon.Normal, state)
    return icon
