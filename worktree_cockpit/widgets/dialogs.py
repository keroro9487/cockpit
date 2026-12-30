"""The dialogs: a suggested session, the unfinished work, the clean-up, the Run commands, and the settings."""
import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontInfo
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFontComboBox, QFormLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QSpinBox,
                               QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from worktree_cockpit.sessions import ASK_DIR, COMMIT_MODELS, checkout_for
from worktree_cockpit.widgets import theme
from worktree_cockpit.widgets.session_form import SessionForm

MIN_FONT_SIZE, MAX_FONT_SIZE = 8, 40  # pixels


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


class RunCommandsDialog(QDialog):
    """The commands the Run button offers in a repository, a name and a command line each."""

    def __init__(self, parent, repo, commands):
        super().__init__(parent)
        self.setWindowTitle("Run commands")
        self.resize(700, 300)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Name", "Command"])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        for name, command in commands:
            self.add(name, command)
        add = QPushButton("Add", clicked=lambda: self.table.editItem(self.add()), autoDefault=False)
        remove = QPushButton("Remove", clicked=lambda: self.table.removeRow(self.table.currentRow()),
                             autoDefault=False)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        row.addWidget(buttons)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Commands of {repo}, run in the session's worktree:"))
        lay.addWidget(self.table)
        lay.addLayout(row)
        if not commands:
            self.add()

    def add(self, name="", command=""):
        """A new row; returns its first cell."""
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, text in enumerate((name, command)):
            self.table.setItem(row, column, QTableWidgetItem(text))
        self.table.setCurrentCell(row, 0)
        return self.table.item(row, 0)

    def commands(self):
        """[name, command] of each row with a command. A name left out is taken from it, a repeated one numbered."""
        found = {}
        for row in range(self.table.rowCount()):
            name, command = (self.table.item(row, column).text().strip() for column in (0, 1))
            if not command:
                continue
            name = base = name or os.path.basename(command.split()[0])
            number = 1
            while name in found:
                number += 1
                name = f"{base} {number}"
            found[name] = command
        return [list(pair) for pair in found.items()]


class UnfinishedDialog(QDialog):
    """Uncommitted and unpushed work, a row per worktree or branch: those without a session first."""

    def __init__(self, parent, rows):
        super().__init__(parent)
        self.setWindowTitle("Unfinished work")
        self.resize(900, 450)
        self.tree = QTreeWidget(rootIsDecorated=False)
        self.tree.setHeaderLabels(["Repository", "Branch", "Changed files", "Unpushed commits", "Session"])
        for row in sorted(rows, key=lambda row: bool(row[5])):
            repo, path, branch, changed, unpushed, session = row
            where = "yes" if session else "none" if path else "none, no worktree"
            item = QTreeWidgetItem([os.path.basename(repo), branch, str(changed or ""), str(unpushed or ""), where])
            item.setData(0, Qt.UserRole, row)
            item.setToolTip(0, path or repo)
            self.tree.addTopLevelItem(item)
        for column in range(self.tree.columnCount()):
            self.tree.resizeColumnToContents(column)
        self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self.tree.itemActivated.connect(lambda *_: self.accept())
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        if rows:
            buttons.addButton("Show", QDialogButtonBox.AcceptRole).clicked.connect(self.accept)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Uncommitted or unpushed work:" if rows else "Everything is committed and pushed."))
        lay.addWidget(self.tree)
        lay.addWidget(buttons)

    def choice(self):
        """The selected row, None if there is none."""
        item = self.tree.currentItem()
        return item and item.data(0, Qt.UserRole)


class CleanUpDialog(QDialog):
    """The sessions that look done with, ticked where that is sure. rows: (path, name, reason, sure)."""

    def __init__(self, parent, rows):
        super().__init__(parent)
        self.setWindowTitle("Clean up sessions")
        self.resize(700, 400)
        self.tree = QTreeWidget(rootIsDecorated=False)
        self.tree.setHeaderLabels(["Session", "Why"])
        for path, name, reason, sure in sorted(rows, key=lambda row: not row[3]):
            item = QTreeWidgetItem([name, reason])
            item.setData(0, Qt.UserRole, path)
            item.setToolTip(0, path)
            item.setCheckState(0, Qt.Checked if sure else Qt.Unchecked)
            self.tree.addTopLevelItem(item)
        for column in range(self.tree.columnCount()):
            self.tree.resizeColumnToContents(column)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel if rows else QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        if rows:
            buttons.addButton("Remove from list", QDialogButtonBox.AcceptRole).clicked.connect(self.accept)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Remove the ticked sessions from the list. Their worktrees and branches are kept."
                             if rows else "Every session still has work."))
        lay.addWidget(self.tree)
        lay.addWidget(buttons)

    def choice(self):
        """The worktrees of the ticked sessions."""
        items = map(self.tree.topLevelItem, range(self.tree.topLevelItemCount()))
        return [item.data(0, Qt.UserRole) for item in items if item.checkState(0) == Qt.Checked]


class PathEdit(QWidget):
    """A line for a path, with a Browse button and an optional hint below. For a command, the file picked is quoted."""

    def __init__(self, value, placeholder, command=False, hint=""):
        super().__init__()
        self.command = command
        self.line = QLineEdit(value, placeholderText=placeholder, minimumWidth=360)
        row = QHBoxLayout()
        row.addWidget(self.line, 1)
        row.addWidget(QPushButton("Browse…", clicked=self.browse, autoDefault=False))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(row)
        if hint:
            label = QLabel(hint)
            label.setTextFormat(Qt.PlainText)
            label.setEnabled(False)  # grey in every palette
            lay.addWidget(label)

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
    """The theme, the code font and the font sizes, the model of AI Commit, the folders and the diff tool.
    changed(family, size, diff_size, git_size) is called on every font change and themed(name) on every theme picked,
    to preview them.
    """

    def __init__(self, parent, family, size, diff_size, git_size, changed, commit_model, paths, theme_name, themed):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.theme = QComboBox()
        self.theme.addItems(theme.NAMES)
        self.theme.setCurrentText(theme_name)
        self.theme.currentTextChanged.connect(themed)
        self.family = QFontComboBox()
        self.family.setFontFilters(QFontComboBox.MonospacedFonts)
        # "monospace" is an alias, show the font behind it
        self.family.setCurrentFont(QFont(QFontInfo(QFont(family)).family()))
        self.size = QSpinBox(minimum=MIN_FONT_SIZE, maximum=MAX_FONT_SIZE, value=size, suffix=" px")
        self.diff_size = QSpinBox(minimum=MIN_FONT_SIZE, maximum=MAX_FONT_SIZE, value=diff_size, suffix=" px")
        self.diff_size.setToolTip("The diff and the commit message")
        self.git_size = QSpinBox(minimum=MIN_FONT_SIZE, maximum=MAX_FONT_SIZE, value=git_size, suffix=" px")
        self.git_size.setToolTip("The log, the file list and the rest of the git pane")
        self.commit_model = QComboBox()
        self.commit_model.addItem("Same as the chat", "")
        for model in COMMIT_MODELS:
            self.commit_model.addItem(model.capitalize(), model)
        self.commit_model.setCurrentIndex(max(0, self.commit_model.findData(commit_model)))
        self.commit_model.setToolTip("Commits in the background, on a copy of the conversation")
        self.paths = {}  # setting -> PathEdit
        for key, placeholder, hint in (
                ("worktree_dir", "Asked for when the first worktree is made",
                 f"New branches go to this folder{os.sep}project{os.sep}branch"),
                ("ask_dir", "Default", "Claude starts a new conversation if you change this"),
                ("diff_tool", "Empty: git's diff.tool, else Meld", "")):
            self.paths[key] = PathEdit(paths.get(key, ""), placeholder, command=key == "diff_tool", hint=hint)
        self.paths["ask_dir"].setToolTip(f"Default: {ASK_DIR}")
        self.paths["diff_tool"].setToolTip("A command that takes two files, for example: code --wait --diff")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        sections = (("Appearance", (("Theme", self.theme), ("Code font", self.family), ("Terminal font size", self.size),
                                    ("Diff font size", self.diff_size),
                                    ("Git pane font size", self.git_size))),
                    ("Folders", (("Create worktrees in", self.paths["worktree_dir"]),
                                 ("Run Ask session in", self.paths["ask_dir"]))),
                    ("Git", (("Diff tool", self.paths["diff_tool"]), ("AI Commit model", self.commit_model))))
        lay = QVBoxLayout(self)
        forms = []
        for title, rows in sections:
            box = QGroupBox(title)
            forms.append(QFormLayout(box))
            for label, widget in rows:
                forms[-1].addRow(label, widget)
            lay.addWidget(box)
        lay.addWidget(buttons)
        # each section lays out its own labels: give them one width, so the fields line up across sections
        labels = [form.itemAt(row, QFormLayout.LabelRole).widget() for form in forms for row in range(form.rowCount())]
        width = max(label.sizeHint().width() for label in labels)
        for label in labels:
            label.setMinimumWidth(width)
        for signal_ in (self.family.currentFontChanged, self.size.valueChanged, self.diff_size.valueChanged,
                        self.git_size.valueChanged):
            signal_.connect(lambda _: changed(*self.choice()))

    def choice(self):
        return self.family.currentFont().family(), self.size.value(), self.diff_size.value(), self.git_size.value()
