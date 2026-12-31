"""Icons, drawn here so that there are no image files."""
import hashlib
import math

from PySide6.QtCore import QPointF, QRectF, Qt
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


def app_icon():
    """A branch leaving its line, on a blue tile."""
    pixmap = QPixmap(256, 256)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#3b6fd4"))
    painter.drawRoundedRect(QRectF(8, 8, 240, 240), 56, 56)
    painter.setPen(QPen(QColor("#ffffff"), 20, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.drawLine(QPointF(86, 70), QPointF(86, 186))
    painter.drawPolyline(QPolygonF([QPointF(86, 160), QPointF(174, 116), QPointF(174, 90)]))
    painter.setBrush(QColor("#ffffff"))
    for x, y in ((86, 66), (86, 192), (174, 78)):
        painter.drawEllipse(QPointF(x, y), 16, 16)
    painter.end()
    return QIcon(pixmap)


def creature(seed):
    """The cells of a 7 x 7 pixel creature, the same for the same seed. Mirrored, with a body and two eyes."""
    bits = int.from_bytes(hashlib.md5(seed.encode()).digest(), "big")
    body = {(x, y) for x in (2, 3) for y in (2, 3, 4)}
    maybe = [(x, y) for y in range(7) for x in range(4) if (x, y) not in body]
    left = body | {cell for i, cell in enumerate(maybe) if bits >> i & 1}
    left.discard((2, 3))  # the eye
    return left | {(6 - x, y) for x, y in left}


def draw_creature(painter, left, top, cell, seed, color):
    """The creature of seed, each of its cells a square of CELL whole pixels."""
    for x, y in creature(seed):
        painter.fillRect(left + x * cell, top + y * cell, cell, cell, QColor(color))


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


def settings_icon():
    """A gear."""
    teeth = [(32 + r * math.cos(math.radians(a + d)), 32 + r * math.sin(math.radians(a + d)))
             for a in range(0, 360, 45) for d, r in ((-14, 20), (-8, 28), (8, 28), (14, 20))]
    hole = [(32 + 8 * math.cos(i * math.pi / 12), 32 + 8 * math.sin(i * math.pi / 12)) for i in range(25)]
    return line_icon(teeth + teeth[:1], hole)


def todo_icon():
    """Two ticked rows."""
    return line_icon([(6, 16), (13, 23), (25, 9)], [(34, 17), (58, 17)],
                     [(6, 46), (13, 53), (25, 39)], [(34, 47), (58, 47)])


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


