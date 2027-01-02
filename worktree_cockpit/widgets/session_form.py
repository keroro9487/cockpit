"""The repository and branch fields of a new session."""
import os
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from worktree_cockpit.git.ops import git, main_checkout


def branch_for(text, number):
    """A branch name for a task of the to-do list: its English words and numbers, so that a ticket key leads it if
    it leads the task; else the task's number."""
    name = ""
    for word in re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", text):
        longer = f"{name}_{word}" if name else word
        if len(longer) > 40:
            break
        name = longer
    return name or f"task-{number}"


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
        folder = QFileDialog.getExistingDirectory(self, "Repository", os.path.expanduser("~"))
        repo = folder and main_checkout(folder)
        if repo:
            self.select_repo(os.path.normpath(repo))

    def choice(self):
        return self.repo.currentData(), self.branch.currentText().strip()
