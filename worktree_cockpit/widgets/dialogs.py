"""The dialogs: the unfinished work, the removal of sessions, the Run commands, and the settings."""
import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontInfo
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFontComboBox, QFormLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QSlider, QSpinBox,
                               QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from worktree_cockpit.sessions import ASK_DIR, MODELS, TASK_MODEL
from worktree_cockpit.widgets import theme

MIN_FONT_SIZE, MAX_FONT_SIZE = 8, 40  # pixels


class RunCommandsDialog(QDialog):
    """The commands the Run button offers in a session, a name and a command line each."""

    def __init__(self, parent, session, commands):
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
        lay.addWidget(QLabel(f"Commands of {session}, run in its worktree:"))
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


class RemoveDialog(QDialog):
    """Ask which sessions go from the list, and whether their worktrees and branches go too. rows: (path, name,
    repository, whether its worktree may be deleted)."""

    def __init__(self, parent, rows):
        super().__init__(parent)
        self.setWindowTitle("Remove sessions")
        self.resize(800, 360)
        self.tree = QTreeWidget(rootIsDecorated=False)
        self.tree.setHeaderLabels(["Session", "Repository", "Worktree"])
        for path, name, repo, deletable in rows:
            item = QTreeWidgetItem([name, repo, path if deletable else f"{path} (kept)"])
            item.setData(0, Qt.UserRole, path)
            item.setCheckState(0, Qt.Checked)
            self.tree.addTopLevelItem(item)
        for column in range(self.tree.columnCount()):
            self.tree.resizeColumnToContents(column)
        self.delete_box = QCheckBox("Also delete worktree and local branch (ignored files such as .env go with it)")
        self.delete_box.setEnabled(any(row[3] for row in rows))
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        buttons.addButton("Remove", QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Remove the ticked sessions from the list? Their Claude and terminals are stopped."))
        lay.addWidget(self.tree)
        lay.addWidget(self.delete_box)
        lay.addWidget(buttons)

    def choice(self):
        """The worktrees of the ticked sessions."""
        items = map(self.tree.topLevelItem, range(self.tree.topLevelItemCount()))
        return [item.data(0, Qt.UserRole) for item in items if item.checkState(0) == Qt.Checked]

    def delete_files(self):
        return self.delete_box.isChecked()


class PathEdit(QWidget):
    """A line for a path, with a Browse button and an optional hint below. For a command, the file picked is quoted.
    With files, a file dialog filter, a file is picked; else a folder.
    """

    def __init__(self, value, placeholder, command=False, hint="", files=""):
        super().__init__()
        self.command, self.files = command, files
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
        if self.files:
            path = QFileDialog.getOpenFileName(self, "File", start, self.files)[0]
        elif self.command:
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


def model_box(unset, chosen):
    """A choice of model, or of none under the name unset."""
    box = QComboBox()
    box.addItem(unset, "")
    for model in MODELS:
        box.addItem(model.capitalize(), model)
    box.setCurrentIndex(max(0, box.findData(chosen)))
    return box


class SettingsDialog(QDialog):
    """The theme, the code font and the font sizes, the models of AI Commit and of tasks given to
    Claude, the folders, the diff tool and whether Claude has its task list.
    changed(family, size, diff_size, git_size) is called on every font change, themed(name) on every theme picked and
    pictured(path, opacity) on every change of the terminal's background image, to preview them.
    """

    def __init__(self, parent, family, size, diff_size, git_size, changed, commit_model, paths, theme_name, themed,
                 task_list=False, picture=("", 20), pictured=None, task_model=TASK_MODEL, task_idle=10):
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
        self.image = PathEdit(picture[0], "None", files="Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp)")
        self.image.line.setClearButtonEnabled(True)
        self.opacity = QSlider(Qt.Horizontal, minimum=5, maximum=100, value=picture[1])
        self.opacity.setToolTip("How strongly the image shows behind the text")
        background = QWidget()  # the image and its opacity, one setting
        lay = QVBoxLayout(background)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.image)
        opacity_row = QWidget()
        row = QHBoxLayout(opacity_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("Image opacity"))
        row.addWidget(self.opacity, 1)
        lay.addWidget(opacity_row)
        opacity_row.setEnabled(bool(picture[0]))  # nothing to fade without an image
        self.image.line.textChanged.connect(lambda text: opacity_row.setEnabled(bool(text.strip())))
        self.commit_model = model_box("Same as the chat", commit_model)
        self.commit_model.setToolTip("Commits in the background, on a copy of the conversation")
        self.task_model = model_box("Claude's default", task_model)
        self.task_model.setToolTip("For the sessions that the app starts for tasks in To do")
        self.task_idle = QSpinBox(minimum=0, maximum=600, value=task_idle, suffix=" min", specialValueText="At once")
        self.task_idle.setToolTip("How long none of your own sessions was at work before the tasks in To do are started.\n"
                                  "At once: they do not wait for that")
        self.task_list = QCheckBox("Show progress on the cards (after Restart)", checked=task_list)
        self.task_list.setToolTip("Gives Claude its task tools, which use some more tokens.\n"
                                  "Claude decides when to keep a list, mostly for work of several steps.")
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
                                    ("Git pane font size", self.git_size),
                                    ("Terminal background", background))),
                    ("Folders", (("Create worktrees in", self.paths["worktree_dir"]),
                                 ("Run Ask session in", self.paths["ask_dir"]))),
                    ("Git", (("Diff tool", self.paths["diff_tool"]), ("AI Commit model", self.commit_model))),
                    ("Claude", (("To do task model", self.task_model), ("Start To do after idle", self.task_idle),
                                ("Task list", self.task_list))))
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
        if pictured:
            for signal_ in (self.image.line.textChanged, self.opacity.valueChanged):
                signal_.connect(lambda _: pictured(*self.picture()))

    def picture(self):
        return self.image.value(), self.opacity.value()

    def choice(self):
        return self.family.currentFont().family(), self.size.value(), self.diff_size.value(), self.git_size.value()
