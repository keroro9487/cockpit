"""The dialogs: a suggested session, and the settings."""
import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontInfo
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFontComboBox, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from app.sessions import ASK_DIR, COMMIT_MODELS, checkout_for
from app.widgets.session_form import SessionForm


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
