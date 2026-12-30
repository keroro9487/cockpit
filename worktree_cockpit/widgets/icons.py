"""Icons, drawn here so that there are no image files."""
import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF

from worktree_cockpit.widgets import theme


def star_icon(filled):
    """A five-pointed star: gold if the task is starred, else a muted outline."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor("#d99a00" if filled else theme.current.muted), 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.setBrush(QColor("#ffc31f") if filled else Qt.NoBrush)
    painter.drawPolygon(QPolygonF([QPointF(32 + r * math.sin(i * math.pi / 5), 34 - r * math.cos(i * math.pi / 5))
                                   for i, r in enumerate([29, 13] * 5)]))
    painter.end()
    return QIcon(pixmap)


def line_icon(*strokes):
    """An icon of polylines on a 64 x 64 grid."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor(theme.current.icon), 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    for stroke in strokes:
        painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in stroke]))
    painter.end()
    return QIcon(pixmap)


def arrow_icon(down):
    """Down for pull, up for push."""
    tip, wing = (54, 36) if down else (10, 28)
    return line_icon([(32, 10), (32, 54)], [(14, wing), (32, tip), (50, wing)])


def terminal_icon():
    """A window with a prompt."""
    return line_icon([(6, 10), (58, 10), (58, 54), (6, 54), (6, 10)],
                     [(16, 22), (27, 32), (16, 42)], [(33, 43), (47, 43)])


def run_icon():
    """A play triangle."""
    return line_icon([(18, 10), (52, 32), (18, 54), (18, 10)])


def restart_icon():
    """An arrow around a circle."""
    arc = [(32 + 21 * math.cos(math.radians(a)), 34 + 21 * math.sin(math.radians(a))) for a in range(-30, 271, 15)]
    return line_icon(arc, [(53, 8), (51, 24), (35, 22)])


def compact_icon():
    """Two arrows pressing on a line."""
    return line_icon([(12, 32), (52, 32)],
                     [(32, 4), (32, 22)], [(23, 14), (32, 23), (41, 14)],
                     [(32, 60), (32, 42)], [(23, 50), (32, 41), (41, 50)])


def clear_icon():
    """A broom."""
    return line_icon([(54, 6), (36, 28)], [(27, 20), (45, 37)],
                     [(27, 20), (6, 40), (24, 58), (45, 37)], [(16, 49), (26, 39)])


def save_icon():
    """An arrow into a tray."""
    return line_icon([(32, 6), (32, 40)], [(18, 26), (32, 40), (46, 26)], [(8, 42), (8, 56), (56, 56), (56, 42)])


def restore_icon():
    """An arrow out of a tray."""
    return line_icon([(32, 40), (32, 6)], [(18, 20), (32, 6), (46, 20)], [(8, 42), (8, 56), (56, 56), (56, 42)])


def commit_icon():
    """A commit on its branch line."""
    circle = [(32 + 14 * math.cos(i * math.pi / 12), 32 + 14 * math.sin(i * math.pi / 12)) for i in range(25)]
    return line_icon([(4, 32), (18, 32)], circle, [(46, 32), (60, 32)])


def plus_icon():
    return line_icon([(32, 10), (32, 54)], [(10, 32), (54, 32)])


def unfinished_icon():
    """An hourglass."""
    return line_icon([(14, 8), (50, 8)], [(14, 56), (50, 56)],
                     [(18, 8), (18, 18), (46, 46), (46, 56)], [(46, 8), (46, 18), (18, 46), (18, 56)])


def clean_up_icon():
    """A list with a row crossed off."""
    return line_icon([(8, 14), (56, 14)], [(8, 32), (30, 32)], [(8, 50), (30, 50)],
                     [(40, 33), (56, 49)], [(56, 33), (40, 49)])
