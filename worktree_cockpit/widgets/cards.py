"""The session rows drawn as cards, and the header above the terminal."""
from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import QLabel, QStyle, QStyledItemDelegate

from worktree_cockpit.sessions import session_color
from worktree_cockpit.widgets import theme
from worktree_cockpit.widgets.icons import draw_creature


class SessionDelegate(QStyledItemDelegate):
    """Draws an item whose text is "name\\nlast prompt or folder · state", whose foreground is the state's color and whose
    Qt.UserRole is the worktree. PROGRESS, if not empty, goes to the right of the name."""

    PROGRESS = Qt.UserRole + 1

    def sizeHint(self, option, index):
        lines = 2 if index.flags() & Qt.ItemIsEnabled else 1  # a section's title has no second line
        return QSize(0, lines * QFontMetrics(option.font).height() + 22 * lines // 2)

    def paint(self, painter, option, index):
        if not index.flags() & Qt.ItemIsEnabled:  # the title of a section, over a line
            painter.save()
            painter.setPen(QColor(theme.current.muted))
            area = option.rect.adjusted(10, 0, -10, -3)
            painter.drawText(area, Qt.AlignBottom, index.data(Qt.DisplayRole))
            left = area.left() + QFontMetrics(option.font).horizontalAdvance(index.data(Qt.DisplayRole)) + 8
            middle = area.bottom() - QFontMetrics(option.font).height() // 2
            painter.drawLine(left, middle, area.right(), middle)
            painter.restore()
            return
        name, _, detail = index.data(Qt.DisplayRole).partition("\n")
        doing, _, state = detail.partition(" · ")
        color = index.data(Qt.ForegroundRole).color()
        selected = option.state & QStyle.State_Selected
        card = QRectF(option.rect).adjusted(4, 3, -4, -3)
        shape = QPainterPath()
        shape.addRoundedRect(card, 8, 8)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        background = QColor(theme.current.raised if selected or option.state & QStyle.State_MouseOver else theme.current.surface)
        painter.fillPath(shape, background)
        event = state.endswith((" · CI failed", " · review", " · conflict", " · routine"))
        finished = state.endswith(" · can remove")
        if state.startswith("needs you") or event or finished:  # stands out from across the room
            tint = QColor(color if state.startswith("needs you") else theme.current.red if event else theme.current.green)
            tint.setAlpha(45)
            painter.fillPath(shape, tint)
        painter.setClipPath(shape)
        painter.fillRect(QRectF(card.left(), card.top(), 4, card.height()), QColor(session_color(index.data(Qt.UserRole))))
        painter.setClipping(False)
        if selected or state.startswith("needs you"):
            painter.setPen(QColor(theme.current.accent) if selected else color)
            painter.drawPath(shape)

        inner = card.toRect().adjusted(14, 6, -10, -6)
        path = index.data(Qt.UserRole)
        cell = max(1, min(inner.height(), 35) // 7)  # whole pixels, so that the squares stay sharp
        side = 7 * cell
        painter.setRenderHint(QPainter.Antialiasing, False)
        draw_creature(painter, inner.left(), inner.top() + (inner.height() - side) // 2, cell, path, session_color(path))
        painter.setRenderHint(QPainter.Antialiasing)
        inner.setLeft(inner.left() + side + 10)
        height = inner.height() // 2
        top = QRect(inner.left(), inner.top(), inner.width(), height)
        bottom = top.translated(0, height)
        bold = QFont(option.font)
        bold.setBold(True)
        painter.setFont(bold)
        painter.setPen(QColor(theme.current.strong if selected else theme.current.text))
        metrics = QFontMetrics(option.font)
        progress = metrics.elidedText(index.data(self.PROGRESS) or "", Qt.ElideRight, top.width() // 2)
        room = top.width() - (metrics.horizontalAdvance(progress) + 8 if progress else 0)
        painter.drawText(top, Qt.AlignVCenter, QFontMetrics(bold).elidedText(name, Qt.ElideRight, room))
        painter.setFont(option.font)
        painter.setPen(QColor(theme.current.muted))
        painter.drawText(top, Qt.AlignVCenter | Qt.AlignRight, progress)

        state = metrics.elidedText(f"● {state}", Qt.ElideRight, bottom.width() * 2 // 3)
        painter.setFont(option.font)
        painter.setPen(color)
        painter.drawText(bottom, Qt.AlignVCenter | Qt.AlignRight, state)
        painter.setPen(QColor(theme.current.muted))
        room = bottom.width() - metrics.horizontalAdvance(state) - 8
        painter.drawText(bottom, Qt.AlignVCenter, metrics.elidedText(doing, Qt.ElideRight, room))
        painter.restore()


class Header(QLabel):
    """The session's own repository:branch over a line in its color, and a warning chip while its Claude is
    somewhere else. With no session it is a plain label."""

    def __init__(self, text):
        super().__init__(text)
        self.setTextFormat(Qt.PlainText)
        self.setMinimumHeight(38)
        self.setContentsMargins(10, 0, 0, 0)
        self.hint, self.session = text, None

    def show_session(self, home, color, away="", where=""):
        """home and away are repository:branch; where is the folder of away."""
        self.session = home, color, away
        self.setText(f"{home}   {away}" if away else home)  # what a screen reader gets
        self.setToolTip(f"{where}\nThe git pane on the right shows this place." if away else "")
        self.update()

    def clear_session(self, text=""):
        self.session = None
        self.setToolTip("")
        self.setText(text or self.hint)

    def paintEvent(self, event):
        if not self.session:
            return super().paintEvent(event)
        home, color, away = self.session
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(0, self.height() - 2, self.width(), 2, QColor(color))
        metrics = QFontMetrics(self.font())
        height = metrics.height() + 8
        top = (self.height() - 2 - height) // 2
        width = min(metrics.horizontalAdvance(home), max(0, self.width() - 10))
        painter.setPen(QColor(theme.current.muted))
        painter.drawText(QRect(10, top, width, height), Qt.AlignVCenter,
                         metrics.elidedText(home, Qt.ElideRight, width))
        if not away:
            return
        fill, edge, ink, _ = theme.current.refs["tag"]
        x = 10 + width + 14
        box = QRect(x, top, max(0, min(metrics.horizontalAdvance(away) + 20, self.width() - x)), height)
        painter.setPen(QColor(edge))
        painter.setBrush(QColor(fill))
        painter.drawRoundedRect(box, 6, 6)
        painter.setPen(QColor(ink))
        painter.drawText(box, Qt.AlignCenter, metrics.elidedText(away, Qt.ElideRight, box.width() - 12))
