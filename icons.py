"""Icons, drawn here so that there are no image files."""
import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF


def dot(color):
    pixmap = QPixmap(12, 12)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(1, 1, 10, 10)
    painter.end()
    return QIcon(pixmap)


def star_icon(filled):
    """A five-pointed star: gold if the task is starred, else a gray outline."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor("#d99a00" if filled else "#999999"), 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.setBrush(QColor("#ffc31f") if filled else Qt.NoBrush)
    painter.drawPolygon(QPolygonF([QPointF(32 + r * math.sin(i * math.pi / 5), 34 - r * math.cos(i * math.pi / 5))
                                   for i, r in enumerate([29, 13] * 5)]))
    painter.end()
    return QIcon(pixmap)


def line_icon(*strokes):
    """A gray icon of polylines on a 64 x 64 grid."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor("#555555"), 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    for stroke in strokes:
        painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in stroke]))
    painter.end()
    return QIcon(pixmap)


def terminal_icon():
    """A window with a prompt."""
    return line_icon([(6, 10), (58, 10), (58, 54), (6, 54), (6, 10)],
                     [(16, 22), (27, 32), (16, 42)], [(33, 43), (47, 43)])


def compact_icon():
    """Two arrows pressing on a line."""
    return line_icon([(12, 32), (52, 32)],
                     [(32, 4), (32, 22)], [(23, 14), (32, 23), (41, 14)],
                     [(32, 60), (32, 42)], [(23, 50), (32, 41), (41, 50)])


def clear_icon():
    """A broom."""
    return line_icon([(54, 6), (36, 28)], [(27, 20), (45, 37)],
                     [(27, 20), (6, 40), (24, 58), (45, 37)], [(16, 49), (26, 39)])


def commit_icon():
    """A commit on its branch line."""
    circle = [(32 + 14 * math.cos(i * math.pi / 12), 32 + 14 * math.sin(i * math.pi / 12)) for i in range(25)]
    return line_icon([(4, 32), (18, 32)], circle, [(46, 32), (60, 32)])
