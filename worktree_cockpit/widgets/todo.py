"""The to-do list of the left column."""
import os

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QKeySequence, QPainter, QPalette, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QStyle, QStyledItemDelegate, QStyleOptionViewItem, QVBoxLayout, QWidget)

from worktree_cockpit.cli import todo as cli_todo
from worktree_cockpit.widgets import theme
from worktree_cockpit.widgets.icons import star_icon, todo_icon


STAR_ROLE = Qt.UserRole + 1  # Qt.UserRole holds the task id


class TodoDelegate(QStyledItemDelegate):
    """Draws each task as a card with a clickable star, and the separator above the finished ones."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.draw_icons()

    def draw_icons(self):
        self.icons = {filled: star_icon(filled) for filled in (False, True)}

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.data(Qt.UserRole) is not None:
            option.rect = option.rect.adjusted(4, 2, -4, -2)  # inside the card, which paint() draws
            option.state &= ~(QStyle.State_Selected | QStyle.State_MouseOver)  # or the style fills a square
            option.backgroundBrush = QBrush()
            option.features |= QStyleOptionViewItem.HasDecoration
            option.icon = self.icons[bool(index.data(STAR_ROLE))]
            option.decorationSize = QSize(16, 16)

    def paint(self, painter, option, index):
        if index.data(Qt.UserRole) is not None:
            selected = option.state & QStyle.State_Selected
            fill = index.data(Qt.BackgroundRole) or QColor(
                theme.current.raised if selected or option.state & QStyle.State_MouseOver else theme.current.surface)
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QColor(theme.current.accent) if selected else Qt.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(option.rect.adjusted(2, 2, -2, -2), 6, 6)
            painter.restore()
            return super().paint(painter, option, index)
        painter.save()
        painter.setPen(QColor(theme.current.muted))
        text = painter.boundingRect(option.rect, Qt.AlignCenter, "Done")
        painter.drawText(option.rect, Qt.AlignCenter, "Done")
        y = option.rect.center().y()
        painter.drawLine(option.rect.left() + 4, y, text.left() - 6, y)
        painter.drawLine(text.right() + 6, y, option.rect.right() - 4, y)
        painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width(), size.height() + 10)

    def star_rect(self, option, index):
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        return option.widget.style().subElementRect(QStyle.SE_ItemViewItemDecoration, option, option.widget)

    def editorEvent(self, event, model, option, index):
        mouse = (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick)
        if (event.type() in mouse and event.button() == Qt.LeftButton and index.data(Qt.UserRole) is not None
                and self.star_rect(option, index).contains(event.position().toPoint())):
            if event.type() == QEvent.MouseButtonRelease:
                self.panel.toggle_star(self.panel.list.itemFromIndex(index))
            return True  # a double click on the star must not start editing
        return super().editorEvent(event, model, option, index)


class TodoList(QListWidget):
    """A list whose tasks can be dragged to another place."""

    def __init__(self):
        super().__init__(wordWrap=True)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.restyle()

    def restyle(self):
        palette = QPalette()  # only the role set here, the rest stays the app's
        palette.setColor(QPalette.Window, QColor(theme.current.muted))  # Fusion outlines the check boxes with a shade of it
        self.setPalette(palette)

    def dropEvent(self, event):
        pos = event.position().toPoint()
        target = self.itemAt(pos)
        row = self.count() if target is None else self.row(target) + (pos.y() > self.visualItemRect(target).center().y())
        self.drop_at(self.currentItem(), row)
        event.setDropAction(Qt.IgnoreAction)  # the file has the new order; Qt must not move or remove rows
        event.accept()

    def drop_at(self, item, row):
        """Move item's task in front of the task shown at row or, below the separator, the next one."""
        if item and item.data(Qt.UserRole) is not None:
            after = (self.item(i).data(Qt.UserRole) for i in range(row, self.count()))
            cli_todo.move(item.data(Qt.UserRole), next((n for n in after if n is not None), None))
            self.parent().load()


class TodoPanel(QWidget):
    """The to-do list of one repository: tick to finish, double-click to change, drag to reorder, click the star (or S), Del to delete."""

    def __init__(self):
        super().__init__()
        self.repo = ""  # whose list is shown, as cli_todo.repo_of() names it
        self.icon = QLabel()
        self.title = QLabel("ToDo List", objectName="todoTitle")  # the tooltip says whose
        self.left = QLabel(objectName="todoLeft")  # how many tasks are still open
        self.entry = QLineEdit(placeholderText="Add a task")
        self.entry.returnPressed.connect(self.add)
        self.list = TodoList()
        self.list.setItemDelegate(TodoDelegate(self))
        self.list.itemChanged.connect(self.on_changed)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.menu)
        QShortcut(QKeySequence.Delete, self.list, context=Qt.WidgetShortcut,
                  activated=lambda: self.delete(self.list.currentItem()))
        QShortcut(QKeySequence("S"), self.list, context=Qt.WidgetShortcut,
                  activated=lambda: self.toggle_star(self.list.currentItem()))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        head.addWidget(self.icon)
        head.addWidget(self.title, 1)
        head.addWidget(self.left)
        lay.addLayout(head)
        lay.addWidget(self.entry)
        lay.addWidget(self.list)
        self.draw_icon()
        self.load()

    def draw_icon(self):
        self.icon.setPixmap(todo_icon().pixmap(16, 16))

    def restyle(self):
        """Take on the current theme."""
        self.list.restyle()
        self.list.itemDelegate().draw_icons()
        self.draw_icon()
        self.load()

    def set_repo(self, repo):
        """Show the list of another repository."""
        if repo != self.repo:
            self.repo = repo
            self.list.setCurrentRow(-1)  # rows are reused: the keys must not act on another task
        self.load()

    def load(self):
        """Show the file's tasks. Rows are reused, so this is safe inside the list's own signals."""
        if self.list.state() == QAbstractItemView.EditingState:  # would throw away what is being typed
            return
        self.title.setToolTip(os.path.basename(self.repo) or "no repository")
        todos = cli_todo.tasks(self.repo)
        current = self.list.currentItem() and self.list.currentItem().data(Qt.UserRole)
        done = [t for t in todos if t["done"]]
        self.left.setText(f"{len(todos) - len(done)} open")
        rows = [t for t in todos if not t["done"]] + ([None] + done if done else [])  # None: the separator
        self.list.blockSignals(True)
        while self.list.count() > len(rows):
            self.list.takeItem(self.list.count() - 1)
        for row, todo in enumerate(rows):
            item = self.list.item(row) or QListWidgetItem(self.list)
            if todo is None:
                item.setFlags(Qt.NoItemFlags)
                for role in (Qt.UserRole, STAR_ROLE, Qt.CheckStateRole, Qt.BackgroundRole, Qt.ForegroundRole):
                    item.setData(role, None)
                item.setText("")
                continue
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable | Qt.ItemIsUserCheckable
                          | Qt.ItemIsDragEnabled)
            item.setData(Qt.UserRole, todo["id"])
            item.setText(todo["text"])
            item.setCheckState(Qt.Checked if todo["done"] else Qt.Unchecked)
            font = item.font()
            font.setStrikeOut(todo["done"])
            item.setFont(font)
            star = todo.get("star", False)
            lit = star and not todo["done"]
            item.setData(STAR_ROLE, star)
            item.setData(Qt.BackgroundRole, QColor(theme.current.star_bg) if lit else None)
            item.setData(Qt.ForegroundRole, QColor(theme.current.muted) if todo["done"]
                         else QColor(theme.current.star_text) if lit else None)
            if todo["id"] == current:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)

    def add(self):
        cli_todo.add(self.entry.text(), self.repo)
        self.entry.clear()
        self.load()
        last = sum(not t["done"] for t in cli_todo.tasks(self.repo)) - 1  # the new task ends the open ones
        if last >= 0:
            self.list.scrollToItem(self.list.item(last))

    def on_changed(self, item):
        fields = {"done": item.checkState() == Qt.Checked}
        text = " ".join(item.text().split())
        if text:  # an emptied task keeps its old text
            fields["text"] = text
        cli_todo.update(item.data(Qt.UserRole), **fields)
        self.load()

    def toggle_star(self, item):
        if item and item.data(Qt.UserRole) is not None:
            cli_todo.update(item.data(Qt.UserRole), star=not item.data(STAR_ROLE))
            self.load()

    def delete(self, item):
        if item and item.data(Qt.UserRole) is not None:
            cli_todo.remove(item.data(Qt.UserRole))
            self.load()

    def menu(self, pos):
        item = self.list.itemAt(pos)
        number = item and item.data(Qt.UserRole)  # load() may reuse the row while the menu is open
        menu = QMenu(self)
        if number is not None:
            star = not item.data(STAR_ROLE)
            menu.addAction("Star" if star else "Unstar").triggered.connect(
                lambda: (cli_todo.update(number, star=star), self.load()))
            menu.addAction("Delete").triggered.connect(lambda: (cli_todo.remove(number), self.load()))
        menu.addAction("Delete all done").triggered.connect(
            lambda: (cli_todo.remove(*[t["id"] for t in cli_todo.tasks(self.repo) if t["done"]]),
                     self.load()))
        menu.exec(self.list.viewport().mapToGlobal(pos))
