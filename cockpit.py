"""Claude Cockpit: several Claude Code sessions side by side, each with its git worktree."""
import glob
import json
import math
import os
import shutil
import signal
import sys
import time
import uuid
import zlib

from PySide6.QtCore import QEvent, QPointF, QProcess, QSettings, QSize, QStandardPaths, Qt, QTimer
from PySide6.QtGui import (QAction, QColor, QFont, QFontInfo, QIcon, QKeySequence, QPainter, QPen, QPixmap,
                           QPolygonF, QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFontComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMenu, QMessageBox, QPushButton, QSplitter, QStackedWidget, QStyle,
                               QSpinBox, QStyledItemDelegate, QStyleOptionViewItem, QTabBar, QTabWidget, QToolBar,
                               QVBoxLayout, QWidget)

import cockpit_new
import cockpit_todo
from git_ops import git, main_checkout, worktrees
from git_pane import GitPanel
from terminal import DEFAULT_FONT, Terminal

POLL_MS = 2000
STAR_ROLE = Qt.UserRole + 1  # Qt.UserRole holds the task id
STAR_BACKGROUND = "#fff1a8"
HERE = os.path.dirname(os.path.abspath(__file__))
# where the side chat runs, unless the settings say otherwise: in the platform's folder for application data
ASK_DIR = os.path.normpath(os.path.join(QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation),
                                        "claude_cockpit", "ask"))
COMMIT_PROMPT = ("Commit the current work: stage only the files that belong to it (no unrelated, generated, "
                 "temporary or secret files), write a commit message that follows this repository's conventions, and "
                 "commit. Do not push. Then list what you committed and what you left out.")
COMMIT_MODELS = ["haiku", "sonnet", "opus"]  # besides the chat itself
COMMIT_TOOLS = ",".join(f"Bash(git {c}:*)" for c in ("status", "diff", "log", "add", "commit"))  # nobody to ask
COLORS = ["#2471a3", "#229954", "#d68910", "#7d3c98", "#17a589", "#c0392b", "#ba4a00", "#2e4053"]


def status_label(entry):
    """(text, color) for the `claude agents --json` entry of one of our Claude processes."""
    status = entry.get("status")
    if status == "waiting":
        return f"needs you: {entry.get('waitingFor', 'input')}", "#c0392b"
    if status == "busy":
        return "working", "#2471a3"
    if status == "idle":
        return "idle", "#229954"
    return "starting", "#666666"


def age_label(seconds):
    """" · 4m" for how long a session has been in its state, nothing in the first minute."""
    minutes = int(seconds // 60)
    if not minutes:
        return ""
    return f" · {minutes}m" if minutes < 60 else f" · {minutes // 60}h {minutes % 60}m"


def script_command(script):
    """How a Claude runs one of our scripts."""
    path = os.path.join(HERE, script)
    if sys.platform != "win32":
        return path
    python = sys.executable.replace("pythonw.exe", "python.exe")
    return " ".join(f'"{p}"'.replace("\\", "/") for p in (python, path))  # "/" works in Bash and PowerShell


def shell_argv():
    """The shell of a Terminal tab."""
    if sys.platform == "win32":
        return [shutil.which("pwsh") or "powershell.exe"]
    return [os.environ.get("SHELL", "/bin/bash")]


def worktree_command(folder, repo, branch):
    """(argv, path) that creates a worktree for branch under folder."""
    path = os.path.join(folder, os.path.basename(repo), branch)
    exists = git(repo, "for-each-ref", f"refs/heads/{branch}", f"refs/remotes/*/{branch}")
    return ["git", "worktree", "add", *([path, branch] if exists else ["-b", branch, path])], path


def has_transcript(session_id):
    return bool(glob.glob(os.path.expanduser(f"~/.claude/projects/*/{session_id}.jsonl")))


def claude_argv(session_id, name, prompt="", worktree_dir=""):
    """Resume the conversation if it has a transcript, else start one under that id."""
    how = "--resume" if has_transcript(session_id) else "--session-id"
    with open(os.path.join(HERE, "instructions.md"), encoding="utf-8") as f:
        instructions = f.read().replace("{script}", script_command("cockpit_new.py"))
    instructions = instructions.replace("{todo}", script_command("cockpit_todo.py"))
    instructions = instructions.replace("{notes}", cockpit_new.NOTES)
    worktrees_in = worktree_dir.replace("\\", "/") or "a folder the app asks the user for"
    instructions = instructions.replace("{worktrees}", worktrees_in)
    return ["claude", how, session_id, "--name", name, "--append-system-prompt", instructions,
            *(["--", prompt] if prompt else [])]


def session_color(cwd):
    return COLORS[zlib.crc32(cwd.encode()) % len(COLORS)]


def checkout_of(cwd):
    """Root of the git checkout cwd is in, or None."""
    return (git(cwd, "rev-parse", "--show-toplevel").strip() or None) if os.path.isdir(cwd) else None


def branch_of(repo):
    """Checked-out branch, also in a repository without commits."""
    return git(repo, "symbolic-ref", "--short", "HEAD").strip() or "HEAD"


def checkout_for(repo, branch):
    """Where a session on that branch runs: the repository folder without one, None if it has no worktree yet."""
    path = next((p for p, label in worktrees(repo) if label == branch), None) if branch else repo
    return path and os.path.realpath(path)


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


class TodoDelegate(QStyledItemDelegate):
    """Draws the clickable star of each task, and the separator above the finished ones."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.icons = {filled: star_icon(filled) for filled in (False, True)}

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.data(Qt.UserRole) is not None:
            option.features |= QStyleOptionViewItem.HasDecoration
            option.icon = self.icons[bool(index.data(STAR_ROLE))]
            option.decorationSize = QSize(16, 16)

    def paint(self, painter, option, index):
        if index.data(Qt.UserRole) is not None:
            return super().paint(painter, option, index)
        painter.save()
        painter.setPen(QColor("#999999"))
        text = painter.boundingRect(option.rect, Qt.AlignCenter, "Done")
        painter.drawText(option.rect, Qt.AlignCenter, "Done")
        y = option.rect.center().y()
        painter.drawLine(option.rect.left() + 4, y, text.left() - 6, y)
        painter.drawLine(text.right() + 6, y, option.rect.right() - 4, y)
        painter.restore()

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
            cockpit_todo.move(item.data(Qt.UserRole), next((n for n in after if n is not None), None))
            self.parent().load()


class TodoPanel(QWidget):
    """The shared to-do list: tick to finish, double-click to change, drag to reorder, click the star (or S), Del to delete."""

    def __init__(self):
        super().__init__()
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
        lay.addWidget(QLabel("To do"))
        lay.addWidget(self.entry)
        lay.addWidget(self.list)
        self.load()

    def load(self):
        """Show the file's tasks. Rows are reused, so this is safe inside the list's own signals."""
        if self.list.state() == QAbstractItemView.EditingState:  # would throw away what is being typed
            return
        todos = cockpit_todo.load()
        current = self.list.currentItem() and self.list.currentItem().data(Qt.UserRole)
        done = [t for t in todos if t["done"]]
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
            item.setData(Qt.BackgroundRole, QColor(STAR_BACKGROUND) if lit else None)
            # black on the light background, whatever the theme's text color is
            item.setData(Qt.ForegroundRole, QColor("#999999") if todo["done"] else QColor("black") if lit else None)
            if todo["id"] == current:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)

    def add(self):
        cockpit_todo.add(self.entry.text())
        self.entry.clear()
        self.load()
        last = sum(not t["done"] for t in cockpit_todo.load()) - 1  # the new task ends the open ones
        if last >= 0:
            self.list.scrollToItem(self.list.item(last))

    def on_changed(self, item):
        fields = {"done": item.checkState() == Qt.Checked}
        text = " ".join(item.text().split())
        if text:  # an emptied task keeps its old text
            fields["text"] = text
        cockpit_todo.update(item.data(Qt.UserRole), **fields)
        self.load()

    def toggle_star(self, item):
        if item and item.data(Qt.UserRole) is not None:
            cockpit_todo.update(item.data(Qt.UserRole), star=not item.data(STAR_ROLE))
            self.load()

    def delete(self, item):
        if item and item.data(Qt.UserRole) is not None:
            cockpit_todo.remove(item.data(Qt.UserRole))
            self.load()

    def menu(self, pos):
        item = self.list.itemAt(pos)
        number = item and item.data(Qt.UserRole)  # load() may reuse the row while the menu is open
        menu = QMenu(self)
        if number is not None:
            star = not item.data(STAR_ROLE)
            menu.addAction("Star" if star else "Unstar").triggered.connect(
                lambda: (cockpit_todo.update(number, star=star), self.load()))
            menu.addAction("Delete").triggered.connect(lambda: (cockpit_todo.remove(number), self.load()))
        menu.addAction("Delete all done").triggered.connect(
            lambda: (cockpit_todo.remove(*[t["id"] for t in cockpit_todo.load() if t["done"]]), self.load()))
        menu.exec(self.list.viewport().mapToGlobal(pos))


class BranchBox(QComboBox):
    """The branches of a repository, read again each time the list is opened: the form stays on screen."""

    def __init__(self):
        super().__init__(editable=True, insertPolicy=QComboBox.NoInsert)
        self.repo = None

    def load(self, repo):
        self.repo = repo
        self.clear()
        if repo:
            self.addItems(git(repo, "for-each-ref", "--sort=-committerdate", "--format=%(refname:short)",
                              "refs/heads").splitlines())
        self.setCurrentText("")

    def showPopup(self):
        typed = self.currentText()
        self.load(self.repo)
        self.setCurrentText(typed)
        super().showPopup()


class SessionForm(QWidget):
    """Repository and branch of a new session."""

    browse_from = ""  # the repositories folder of the settings

    def __init__(self, repos):
        super().__init__()
        self.repo = QComboBox(sizeAdjustPolicy=QComboBox.AdjustToMinimumContentsLengthWithIcon,
                              minimumContentsLength=10)  # a long name must not widen the column
        browse = QPushButton("Browse…", clicked=self.browse, autoDefault=False)
        self.branch = BranchBox()
        self.branch.lineEdit().setPlaceholderText("Branch (empty: no worktree)")
        self.branch.setToolTip("With the branch left empty, Claude runs in the repository folder itself")
        row = QHBoxLayout()
        row.addWidget(self.repo, 1)
        row.addWidget(browse)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(row)
        lay.addWidget(self.branch)
        self.repo.currentIndexChanged.connect(lambda _: self.load_branches())
        for repo in repos:  # main checkouts
            self.add_repo(repo)

    def add_repo(self, repo):
        """List a repository by its folder name, if it is not there yet, and return its row."""
        row = self.repo.findData(repo)
        if row < 0:
            row, name = self.repo.count(), os.path.basename(repo)
            self.repo.addItem(f"{name} ({os.path.dirname(repo)})" if self.repo.findText(name) >= 0 else name, repo)
            self.repo.setItemData(row, repo, Qt.ToolTipRole)
        return row

    def select_repo(self, repo):
        self.repo.setCurrentIndex(self.add_repo(repo))

    def load_branches(self):
        self.repo.setToolTip(self.repo.currentData() or "")
        self.branch.load(self.repo.currentData())

    def browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Repository", self.browse_from or os.path.expanduser("~"))
        repo = folder and main_checkout(folder)
        if repo:
            self.select_repo(os.path.normpath(repo))

    def choice(self):
        return self.repo.currentData(), self.branch.currentText().strip()


class SuggestionDialog(QDialog):
    """A session a Claude suggested. It pops up by itself, so Enter must not confirm it."""

    def __init__(self, parent, repos, sessions, repo, branch, prompt):
        super().__init__(parent)
        self.setWindowTitle("New Session, suggested by Claude")
        self.resize(600, 0)
        self.form = SessionForm(repos)
        self.form.select_repo(repo)
        self.form.branch.setCurrentText(branch)
        self.message = QLabel(f"First message: {prompt}", wordWrap=True, visible=bool(prompt))
        self.message.setTextFormat(Qt.PlainText)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        for button in self.buttons.buttons():
            button.setAutoDefault(False)
            button.setDefault(False)
        lay = QVBoxLayout(self)
        lay.addWidget(self.form)
        lay.addWidget(self.message)
        lay.addWidget(self.buttons)
        self.sessions, self.prompt = sessions, prompt
        self.form.repo.currentIndexChanged.connect(lambda _: self.check())  # after the form has read the branches
        self.form.branch.currentTextChanged.connect(lambda _: self.check())
        self.check()

    def check(self):
        """Say so when OK would only go to a session there is, which does not get the message."""
        exists = checkout_for(*self.form.choice()) in self.sessions
        self.buttons.button(QDialogButtonBox.Ok).setText("Go to Session" if exists else "OK")
        note = "This worktree already has a session. Not sent" if exists else "First message"
        self.message.setText(f"{note}: {self.prompt}")


class PathEdit(QWidget):
    """A line for a path, with a Browse button. For a command, the file picked is quoted."""

    def __init__(self, value, placeholder, command=False):
        super().__init__()
        self.command = command
        self.line = QLineEdit(value, placeholderText=placeholder, minimumWidth=360)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.line, 1)
        lay.addWidget(QPushButton("Browse…", clicked=self.browse, autoDefault=False))

    def browse(self):
        start = self.line.text() or os.path.expanduser("~")
        if self.command:
            path = QFileDialog.getOpenFileName(self, "Program")[0]
            path = path and f'"{path}"'
        else:
            path = QFileDialog.getExistingDirectory(self, "Folder", start)
        if path:
            self.line.setText(path)

    def value(self):
        text = self.line.text().strip()
        if self.command or not text:
            return text
        return os.path.abspath(os.path.expanduser(text))


class SettingsDialog(QDialog):
    """The terminals' font, the model of AI Commit, the folders and the diff tool. changed(family, size) is called on
    every font change, to preview it."""

    def __init__(self, parent, family, size, changed, commit_model, paths):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.family = QFontComboBox()
        self.family.setFontFilters(QFontComboBox.MonospacedFonts)
        # "monospace" is an alias, show the font behind it
        self.family.setCurrentFont(QFont(QFontInfo(QFont(family)).family()))
        self.size = QSpinBox(minimum=8, maximum=40, value=size, suffix=" px")
        self.commit_model = QComboBox()
        self.commit_model.addItem("Same as the chat", "")
        for model in COMMIT_MODELS:
            self.commit_model.addItem(model.capitalize(), model)
        self.commit_model.setCurrentIndex(max(0, self.commit_model.findData(commit_model)))
        self.commit_model.setToolTip("Commits in the background, on a copy of the conversation")
        self.paths = {}  # setting -> PathEdit
        rows = (("worktree_dir", "Worktree folder", "Asked for when the first worktree is made"),
                ("repos_dir", "Repositories folder", "Empty: only repositories opened with Browse"),
                ("ask_dir", "Side chat folder", ASK_DIR),
                ("diff_tool", "Diff tool", "Empty: git's diff.tool, else Meld"))
        for key, _, placeholder in rows:
            self.paths[key] = PathEdit(paths.get(key, ""), placeholder, command=key == "diff_tool")
        self.paths["ask_dir"].setToolTip("Used the next time the side chat starts, with a new conversation")
        self.paths["diff_tool"].setToolTip("A command that takes two files, for example: code --wait --diff")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form = QFormLayout(self)
        form.addRow("Terminal font", self.family)
        form.addRow("Font size", self.size)
        form.addRow("AI Commit model", self.commit_model)
        for key, label, _ in rows:
            form.addRow(label, self.paths[key])
        form.addRow(buttons)
        for signal_ in (self.family.currentFontChanged, self.size.valueChanged):
            signal_.connect(lambda _: changed(*self.choice()))

    def choice(self):
        return self.family.currentFont().family(), self.size.value()


class Cockpit(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Claude Cockpit")
        self.resize(1900, 1050)
        self.settings = QSettings("claude_cockpit", "cockpit")
        # worktree -> {"id": conversation, "name"}; one session per worktree, kept across restarts
        self.sessions = json.loads(self.settings.value("sessions", "{}"))
        self.others = []  # `claude agents --json`: every running Claude, ours among them
        self.terminals = {}  # worktree -> Terminal running its claude, never re-pointed
        self.tabs = {}  # worktree -> QTabWidget: its claude, then any shells
        self.since = {}  # worktree -> (status of its Claude, when it was first seen)
        self.current = None
        self.ask = None  # Terminal of the side chat, the same for every session
        self.ask_id = self.settings.value("ask", "") or str(uuid.uuid4())
        self.asking = False  # a suggested session is on screen
        Terminal.font_choice = (self.settings.value("font_family", DEFAULT_FONT),
                                int(self.settings.value("font_size", 16)))
        for stale in glob.glob(os.path.join(cockpit_new.REQUESTS, "*.json")):  # sent while the app was closed
            os.remove(stale)

        self.list = QListWidget()
        self.list.currentItemChanged.connect(self.on_session)
        self.list.itemClicked.connect(self.on_session)  # a second click restarts an exited Claude
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.session_menu)
        SessionForm.browse_from = self.settings.value("repos_dir", "")
        self.form = SessionForm(self.repos())
        self.new_button = QPushButton("New Session", clicked=self.start_from_form)
        self.form.repo.currentIndexChanged.connect(lambda _: self.update_new_button())
        self.form.branch.currentTextChanged.connect(lambda _: self.update_new_button())
        self.form.branch.lineEdit().returnPressed.connect(self.start_from_form)
        self.filter = QLineEdit(placeholderText="Filter sessions", clearButtonEnabled=True)
        self.filter.textChanged.connect(self.apply_filter)
        left = QWidget()
        lay = QVBoxLayout(left)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.form)
        lay.addWidget(self.new_button)
        lay.addWidget(self.filter)
        lay.addWidget(self.list)
        self.todos = TodoPanel()
        column = QSplitter(Qt.Vertical)
        column.addWidget(left)
        column.addWidget(self.todos)
        column.setSizes([650, 350])

        self.header = QLabel("Pick a session, or start a new one")
        self.header.setTextFormat(Qt.PlainText)
        self.stack = QStackedWidget()
        self.stack.addWidget(QWidget())  # shown while nothing is selected
        center = QWidget()
        lay = QVBoxLayout(center)
        lay.setContentsMargins(0, 0, 0, 0)
        self.shell_button = QPushButton(terminal_icon(), "Terminal", clicked=self.new_shell, enabled=False,
                                        toolTip="Open a shell in this session's worktree")
        self.command_buttons = [
            QPushButton(icon, "", enabled=False, toolTip=tip,
                        clicked=lambda _=False, command=command: self.send_command(command))
            for command, icon, tip in (
                ("/compact", compact_icon(), "/compact: summarize the conversation to free up context"),
                ("/clear", clear_icon(), "/clear: start a new conversation (/resume brings this one back)"))]
        row = QHBoxLayout()
        row.addWidget(self.header, 1)
        for button in self.command_buttons:
            row.addWidget(button)
        row.addWidget(self.shell_button)
        lay.addLayout(row)
        lay.addWidget(self.stack, 1)

        self.git = GitPanel()
        self.git.diff_tool = self.settings.value("diff_tool", "")
        self.git.set_repo(None)
        self.git.centralWidget().setEnabled(False)

        ask = QWidget()
        self.ask_layout = QVBoxLayout(ask)
        self.ask_layout.setContentsMargins(0, 0, 0, 0)
        self.side = QTabWidget()
        self.side.addTab(self.git, "Git")
        self.committing = False  # in the background
        self.commit_button = QAction(commit_icon(), "AI Commit", self, enabled=False,
                                     triggered=self.ai_commit,
                                     toolTip="Have Claude stage the files of its work and commit them, "
                                             "in the background (model: see Settings)")
        toolbar = self.git.findChild(QToolBar)
        toolbar.insertAction(toolbar.actions()[0], self.commit_button)
        self.side.addTab(ask, "Ask")
        self.side.tabBarClicked.connect(lambda i: i == 1 and self.open_ask())

        split = QSplitter(Qt.Horizontal)
        for widget in (column, center, self.side):
            split.addWidget(widget)
        split.setSizes([300, 950, 650])
        self.setCentralWidget(split)

        toolbar = QToolBar(movable=False)
        toolbar.addAction("Settings…").triggered.connect(self.edit_settings)
        self.addToolBar(toolbar)
        self.setContextMenuPolicy(Qt.NoContextMenu)  # a right click could hide the toolbar for good

        self.lister = QProcess(self)
        self.lister.finished.connect(self.on_listed)
        QTimer(self, interval=POLL_MS, timeout=self.poll).start()
        self.refresh()
        self.poll()
        self.save_repos()
        # off while there is a single tab, so the terminal keeps the keys (word jump)
        self.tab_keys = [QShortcut(QKeySequence(key), self, enabled=False, activated=lambda step=step: self.step_tab(step))
                         for key, step in (("Alt+Left", -1), ("Alt+Right", 1))]
        for key, action in (("Alt+Up", lambda: self.step_session(-1)), ("Alt+Down", lambda: self.step_session(1)),
                            ("Alt+J", self.next_waiting)):
            QShortcut(QKeySequence(key), self, activated=action)

    # ------------------------------------------------------------ settings

    def edit_settings(self):
        before = Terminal.font_choice
        paths = {key: self.settings.value(key, "") for key in ("worktree_dir", "repos_dir", "ask_dir", "diff_tool")}
        dialog = SettingsDialog(self, *before, self.set_font, self.settings.value("commit_model", ""), paths)
        if dialog.exec() == QDialog.Accepted:
            self.set_font(*dialog.choice())
            self.settings.setValue("font_family", dialog.choice()[0])
            self.settings.setValue("font_size", dialog.choice()[1])
            self.settings.setValue("commit_model", dialog.commit_model.currentData())
            for key, edit in dialog.paths.items():
                self.settings.setValue(key, edit.value())
            self.apply_paths()
        else:
            self.set_font(*before)

    def apply_paths(self):
        self.git.diff_tool = self.settings.value("diff_tool", "")
        SessionForm.browse_from = self.settings.value("repos_dir", "")
        for repo in self.repos():
            self.form.add_repo(repo)
        self.save_repos()

    def set_font(self, family, size):
        Terminal.font_choice = (family, size)
        for terminal in self.findChildren(Terminal):
            terminal.apply_font()

    # ------------------------------------------------------------ session list

    def poll(self):
        if self.lister.state() == QProcess.NotRunning:
            self.lister.start("claude", ["agents", "--json"])
        self.take_request()
        self.todos.load()  # a Claude may have changed it

    def on_listed(self, code, _status):
        try:
            self.others = json.loads(bytes(self.lister.readAllStandardOutput()))
        except ValueError:
            self.statusBar().showMessage(f"claude agents failed ({code})")
            return
        entry = next((e for e in self.others if self.ask and e.get("pid") == self.ask.pty.pid), {})
        if entry.get("sessionId", self.ask_id) != self.ask_id:  # /clear or /resume
            self.ask_id = entry["sessionId"]
            self.settings.setValue("ask", self.ask_id)
        self.refresh()

    def live(self, path):
        """The running entry of our Claude in that worktree, {} while it starts, None if there is none."""
        terminal = self.terminals.get(path)
        if not terminal or terminal.pty.exited:
            return None
        return next((e for e in self.others if e.get("pid") == terminal.pty.pid), {})

    def refresh(self):
        items = {self.list.item(i).data(Qt.UserRole): self.list.item(i) for i in range(self.list.count())}
        changed = False
        for path, session in self.sessions.items():
            item = items.get(path)
            if not item:  # new ones go to the end: rows never move under the mouse
                item = QListWidgetItem(dot(session_color(path)), "")
                item.setData(Qt.UserRole, path)
                item.setToolTip(path)
                self.list.addItem(item)
            entry = self.live(path)
            if entry:  # /clear and /resume change the conversation, so remember the latest one
                latest = {"id": entry.get("sessionId", session["id"]), "name": entry.get("name") or session["name"]}
                changed |= latest != session
                session.update(latest)
            text, color = ("closed", "#999999") if entry is None else status_label(entry)
            text += self.track(path, (entry or {}).get("status"))
            item.setText(f"{session['name']}\n{os.path.basename(path)} · {text}")
            item.setForeground(QColor(color))
        self.apply_filter()  # names and states change
        self.update_new_button()
        self.update_command_buttons()
        if changed:
            self.save()
        if self.current in self.sessions:  # Claude may have moved to another folder
            self.follow(self.current)

    def track(self, path, status):
        """Note a change of state, flash the taskbar if it is one to look at, and return its age."""
        before, since = self.since.get(path, (None, 0))
        if status != before:
            since = time.monotonic()
            self.since[path] = status, since
            if status == "waiting" or (before, status) == ("busy", "idle"):
                QApplication.alert(self)  # does nothing while the window has the focus
        return age_label(time.monotonic() - since) if status else ""

    def apply_filter(self):
        """Show the sessions whose row or folder has every typed word."""
        words = self.filter.text().lower().split()
        for i in range(self.list.count()):
            item = self.list.item(i)
            text = f"{item.text()} {item.data(Qt.UserRole)}".lower()
            item.setHidden(not all(word in text for word in words))

    def step_session(self, step):
        rows = [i for i in range(self.list.count()) if not self.list.item(i).isHidden()]
        if rows:
            row = self.list.currentRow() if self.current else (-1 if step > 0 else self.list.count())
            ahead = [i for i in rows[::step] if (i - row) * step > 0]
            self.select(self.list.item((ahead or rows[::step])[0]).data(Qt.UserRole))

    def next_waiting(self):
        count, row = self.list.count(), self.list.currentRow() if self.current else -1
        for i in range(1, count + 1):
            path = self.list.item((row + i) % count).data(Qt.UserRole)
            if (self.live(path) or {}).get("status") == "waiting":
                self.select(path)
                return
        self.statusBar().showMessage("No session is waiting for you", 3000)

    def save(self):
        self.settings.setValue("sessions", json.dumps(self.sessions))

    def session_menu(self, pos):
        item = self.list.itemAt(pos)
        if not item:
            return
        menu = QMenu(self)
        menu.addAction("Remove from list (stops its Claude, keeps the worktree)").triggered.connect(
            lambda: self.remove(item.data(Qt.UserRole)))
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def remove(self, path):
        self.drop_tabs(path)
        del self.sessions[path]
        self.save()
        self.list.blockSignals(True)
        for i in reversed(range(self.list.count())):
            if self.list.item(i).data(Qt.UserRole) == path:
                self.list.takeItem(i)
        self.list.setCurrentItem(None)
        self.list.blockSignals(False)
        self.update_new_button()
        self.show_session(None)

    # ------------------------------------------------------------ selected session

    def on_session(self, item):
        self.show_session(item.data(Qt.UserRole) if item else None)

    def show_session(self, path, prompt=""):
        """The one place that switches: terminal, header and git pane always change together."""
        self.current = path
        session = self.sessions.get(path)
        self.shell_button.setEnabled(bool(session) and os.path.isdir(path))
        self.update_tab_keys()  # for no session, or one with tabs already
        self.update_command_buttons()
        if not session:
            self.stack.setCurrentIndex(0)
            self.header.setText("Pick a session, or start a new one")
            self.header.setStyleSheet("")
            self.git.set_repo(None)
            return
        terminal = self.terminals.get(path)
        if terminal and terminal.pty.exited:  # /exit, or Claude stopped for another reason
            self.drop_terminal(path)
            terminal = None
        if not terminal and os.path.isdir(path):
            argv = claude_argv(session["id"], session["name"], prompt, self.settings.value("worktree_dir", ""))
            terminal = self.terminals[path] = Terminal(path, argv)
            self.wire_keys(terminal)
            tabs = self.tabs_of(path)
            tabs.insertTab(0, terminal, "Claude")
            for side in (QTabBar.LeftSide, QTabBar.RightSide):  # only shells can be closed
                tabs.tabBar().setTabButton(0, side, None)
            tabs.setCurrentIndex(0)
        tabs = self.tabs.get(path)
        if tabs:
            self.stack.setCurrentWidget(tabs)
            tabs.currentWidget().setFocus()
        else:  # the worktree was removed
            self.stack.setCurrentIndex(0)
        self.update_tab_keys()
        self.update_command_buttons()  # its Claude may just have been started
        self.follow(path)

    def idle(self):
        """Whether the current Claude is at its prompt: in a dialog, the Enter we send would answer it."""
        return (self.live(self.current) or {}).get("status") == "idle"

    def update_command_buttons(self):
        for button in self.command_buttons:
            button.setEnabled(self.idle())
        self.commit_button.setEnabled(self.idle() and not self.committing)

    def send_command(self, command):
        if not self.idle():  # changed since the button was enabled
            return
        terminal = self.terminals[self.current]
        self.tabs[self.current].setCurrentWidget(terminal)
        terminal.setFocus()
        terminal.pty.input("\x15" + command)  # Ctrl+U first: whatever is half typed would join the command
        # Enter on its own: in one burst with the text, Claude takes it for a pasted newline
        QTimer.singleShot(100, terminal, lambda: terminal.pty.input("\r"))

    def ai_commit(self):
        """Commit in the background, on a fork of the chat, which knows what the work was: the chat gets no prompt, and
        only the result is shown. The fork runs on the chat's model unless the settings name one."""
        if not self.idle():
            return
        path = self.current
        name, session_id = self.sessions[path]["name"], self.sessions[path]["id"]
        model = self.settings.value("commit_model", "")
        argv = ["claude", "-p", COMMIT_PROMPT, "--no-session-persistence", "--allowedTools", COMMIT_TOOLS]
        if has_transcript(session_id):  # nothing said yet: nothing to fork
            argv += ["--resume", session_id, "--fork-session"]
        if model:
            argv += ["--model", model]

        def done(code, out):
            self.committing = False
            self.update_command_buttons()
            box = QMessageBox.warning if code else QMessageBox.information
            box(self, f"AI Commit · {name}", out or f"claude failed ({code})")

        self.committing = True
        self.update_command_buttons()
        self.run(f"AI Commit with {model}" if model else "AI Commit", self.live(path).get("cwd", path), argv, done)

    def tabs_of(self, path):
        if path not in self.tabs:
            tabs = self.tabs[path] = QTabWidget(tabsClosable=True)
            tabs.tabCloseRequested.connect(lambda i, tabs=tabs: self.close_shell(tabs, tabs.widget(i)))
            self.stack.addWidget(tabs)
        return self.tabs[path]

    def wire_keys(self, terminal):
        """A focused terminal takes Alt keys before any shortcut, so it reports them itself."""
        terminal.pty.alt_key.connect(lambda key: self.on_key(terminal, key))

    def on_key(self, terminal, key):
        if key == "ArrowUp":
            self.step_session(-1)
        elif key == "ArrowDown":
            self.step_session(1)
        elif key == "KeyJ":
            self.next_waiting()
        else:
            self.on_arrow(terminal, 1 if key == "ArrowRight" else -1)

    def on_arrow(self, terminal, step):
        if terminal is not self.ask and self.tab_keys[0].isEnabled():
            self.step_tab(step)
        else:  # a single tab, or the side chat: the program in the terminal gets the key after all
            terminal.pty.input("\x1b[1;3C" if step > 0 else "\x1b[1;3D")

    def step_tab(self, step):
        tabs = self.tabs[self.current]
        tabs.setCurrentIndex((tabs.currentIndex() + step) % tabs.count())
        tabs.currentWidget().setFocus()

    def update_tab_keys(self):
        tabs = self.tabs.get(self.current)
        for shortcut in self.tab_keys:
            shortcut.setEnabled(bool(tabs) and tabs.count() > 1)

    def new_shell(self):
        path = self.current
        tabs = self.tabs_of(path)
        cwd = (self.live(path) or {}).get("cwd", path)  # where the git pane looks
        shell = Terminal(cwd, shell_argv())
        self.wire_keys(shell)
        shell.pty.ended.connect(lambda: self.close_shell(tabs, shell))
        tabs.setCurrentIndex(tabs.addTab(shell, "Terminal"))
        self.stack.setCurrentWidget(tabs)
        shell.setFocus()
        self.update_tab_keys()

    def close_shell(self, tabs, shell):
        tabs.removeTab(tabs.indexOf(shell))
        shell.dispose()
        self.update_tab_keys()

    def drop_tabs(self, path):
        """Stop everything running for that worktree."""
        self.drop_terminal(path)
        tabs = self.tabs.pop(path, None)
        if tabs:
            while tabs.count():
                self.close_shell(tabs, tabs.widget(0))
            self.stack.removeWidget(tabs)
            tabs.deleteLater()

    def follow(self, path):
        cwd = (self.live(path) or {}).get("cwd", path)
        repo = checkout_of(cwd)
        self.git.set_repo(repo)
        branch = branch_of(repo) if repo else "no git"
        name = os.path.basename(main_checkout(repo) or repo) if repo else cwd
        self.header.setText(f"{name}  ⎇ {branch}   —   {self.sessions[path]['name']}")
        self.header.setStyleSheet(f"background: {session_color(path)}; color: white; padding: 6px; "
                                  "font-weight: bold;")

    def drop_terminal(self, path):
        terminal = self.terminals.pop(path, None)
        if terminal:
            self.close_shell(self.tabs[path], terminal)

    # ------------------------------------------------------------ side chat

    def open_ask(self):
        """Show the side chat, and start its Claude if it is not running."""
        self.side.setCurrentIndex(1)
        if self.ask and self.ask.pty.exited:
            self.ask.dispose()
            self.ask = None
        if not self.ask:
            folder = self.settings.value("ask_dir", "") or ASK_DIR
            try:
                os.makedirs(folder, exist_ok=True)
            except OSError as e:
                QMessageBox.warning(self, "Ask", f"Cannot use the side chat folder:\n{e}")
                return
            if self.settings.value("ask_folder", "") != folder:  # Claude resumes only in the folder it started in
                self.ask_id = str(uuid.uuid4())
                self.settings.setValue("ask_folder", folder)
            self.settings.setValue("ask", self.ask_id)
            worktree_dir = self.settings.value("worktree_dir", "")
            self.ask = Terminal(folder, claude_argv(self.ask_id, "ask", worktree_dir=worktree_dir))
            self.wire_keys(self.ask)
            self.ask_layout.addWidget(self.ask)
        self.ask.setFocus()

    # ------------------------------------------------------------ new session

    def repos(self):
        saved = self.settings.value("repos", [], list)
        cloned = cockpit_new.cloned_in(self.settings.value("repos_dir", ""))
        found = {os.path.normpath(m) for r in (*saved, *cloned) if os.path.isdir(r) and (m := main_checkout(r))}
        return sorted(found, key=os.path.basename)

    def save_repos(self):
        """For `cockpit_new.py --list`."""
        os.makedirs(cockpit_new.STATE, exist_ok=True)
        with open(os.path.join(cockpit_new.STATE, "repos.json"), "w") as f:
            json.dump(self.repos(), f)
        with open(os.path.join(cockpit_new.STATE, cockpit_new.REPOS_FOLDER), "w", encoding="utf-8") as f:
            f.write(self.settings.value("repos_dir", ""))

    def take_request(self):
        """Show the oldest session a Claude suggested, one at a time."""
        requests = sorted(glob.glob(os.path.join(cockpit_new.REQUESTS, "*.json")))
        if self.asking or not requests:
            return
        with open(requests[0]) as f:
            request = json.load(f)
        os.remove(requests[0])
        self.asking = True  # poll() goes on while the dialog is open
        QApplication.alert(self)
        try:
            dialog = SuggestionDialog(self, self.repos(), self.sessions, **request)
            if dialog.exec() == QDialog.Accepted:
                self.new_session(*dialog.form.choice(), request["prompt"])
        finally:
            self.asking = False

    def update_new_button(self):
        repo, branch = self.form.choice()
        exists = bool(repo) and checkout_for(repo, branch) in self.sessions
        self.new_button.setText("Go to Session" if exists else "New Session")

    def start_from_form(self):
        self.new_session(*self.form.choice())

    def new_session(self, repo, branch, prompt=""):
        if not repo or branch.startswith("-"):
            QMessageBox.warning(self, "New Session", "Choose a repository and a valid branch name.")
            return
        self.settings.setValue("repos", sorted({*self.settings.value("repos", [], list), repo}))
        self.save_repos()
        self.form.add_repo(repo)  # a suggestion may name a new one
        path = checkout_for(repo, branch)
        if path:
            self.start_claude(repo, branch, path, prompt)
            return

        folder = self.settings.value("worktree_dir", "")
        if not folder:
            folder = QFileDialog.getExistingDirectory(self, "Folder for new worktrees", os.path.expanduser("~"))
            if not folder:
                return
            folder = os.path.normpath(folder)
            self.settings.setValue("worktree_dir", folder)
        argv, path = worktree_command(folder, repo, branch)

        def created(code, out):
            if not code and os.path.isdir(path):
                self.start_claude(repo, branch, path, prompt)
            else:
                QMessageBox.warning(self, "New Session", f"Could not create the worktree:\n{out}")

        self.run("Creating worktree", repo, argv, created)

    def start_claude(self, repo, branch, path, prompt):
        path = os.path.realpath(path)
        if path in self.sessions:  # one session per worktree
            self.statusBar().showMessage("That worktree already has a session")
            self.select(path)
            return
        def same(other):  # Windows paths differ in case and slashes
            return os.path.normcase(os.path.realpath(other)) == os.path.normcase(path)

        if any(e.get("cwd") and same(e["cwd"]) for e in self.others if e.get("pid")):
            QMessageBox.warning(self, "New Session", f"Claude already runs outside this app in\n{path}")
            return
        self.sessions[path] = {"id": str(uuid.uuid4()), "name": f"{os.path.basename(repo)}:{branch or branch_of(repo)}"}
        self.save()
        self.filter.clear()  # the new session must be visible
        self.form.branch.setCurrentText("")  # not before: after an error it is there to correct
        self.refresh()
        self.select(path, prompt)

    def select(self, path, prompt=""):
        self.list.blockSignals(True)
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == path:
                self.list.setCurrentRow(i)
        self.list.blockSignals(False)
        self.show_session(path, prompt)

    def run(self, title, cwd, argv, then):
        """Run argv in cwd without blocking the window; then(code, output)."""
        proc = QProcess(self)
        proc.setWorkingDirectory(cwd)
        proc.setProcessChannelMode(QProcess.MergedChannels)

        def done(code, _status=None):
            out = bytes(proc.readAll()).decode("utf-8", errors="replace").strip()
            proc.deleteLater()
            self.statusBar().clearMessage()
            then(code, out)

        proc.finished.connect(done)
        proc.errorOccurred.connect(lambda _: done(1) if proc.state() == QProcess.NotRunning else None)
        self.statusBar().showMessage(f"{title}…")
        proc.start(argv[0], argv[1:])
        proc.closeWriteChannel()

    def closeEvent(self, event):
        busy = [s["name"] for path, s in self.sessions.items()
                if (self.live(path) or {}).get("status") in ("busy", "waiting")]
        if any(self.ask and e.get("pid") == self.ask.pty.pid and e.get("status") in ("busy", "waiting")
               for e in self.others):
            busy.append("Ask")
        if busy and QMessageBox.question(
                self, "Quit", "Claude is not finished in:\n\n" + "\n".join(busy)
                + "\n\nQuit and stop it?") != QMessageBox.Yes:
            event.ignore()
            return
        for path in list(self.tabs):
            self.drop_tabs(path)  # stops Claude and the shells; the conversations are resumed next time
        if self.ask:
            self.ask.dispose()
            self.ask = None
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    QTimer(app, interval=200, timeout=lambda: None).start()
    window = Cockpit()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
