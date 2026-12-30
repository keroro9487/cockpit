"""The bot tasks of the left column, and the dialog that edits one."""
import os
import time

from PySide6.QtCore import Qt, QTime, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QSpinBox, QTimeEdit, QVBoxLayout, QWidget)

from worktree_cockpit import bots
from worktree_cockpit.widgets import theme


class TaskDialog(QDialog):
    def __init__(self, parent, task=None):
        super().__init__(parent)
        task = task or {}
        self.setWindowTitle("Edit bot task" if task else "New bot task")
        self.setMinimumWidth(520)
        self.name = QLineEdit(task.get("name", ""))
        self.prompt = QPlainTextEdit(task.get("prompt", ""))
        self.schedule = QComboBox()
        self.schedule.addItems(["Every", "Daily at"])
        self.hours = QSpinBox(minimum=1, maximum=24 * 30, suffix=" hours", value=task.get("hours") or 4)
        self.at = QTimeEdit(QTime.fromString(task.get("at") or "09:00", "HH:mm"), displayFormat="HH:mm")
        when = QHBoxLayout()
        for widget in (self.schedule, self.hours, self.at):
            when.addWidget(widget)
        when.addStretch()
        self.schedule.currentIndexChanged.connect(self.show_schedule)
        self.schedule.setCurrentIndex(1 if task.get("at") else 0)
        self.show_schedule()
        self.where = QComboBox()
        self.where.addItem("The repository folder", "main")
        self.where.addItem("Every worktree, one after another", "worktrees")
        self.where.setCurrentIndex(self.where.findData(task.get("where", "main")))
        self.tools = QLineEdit(task.get("tools", bots.DEFAULT_TOOLS))
        self.tools.setCursorPosition(0)  # show the start of a long list
        self.enabled = QCheckBox("Run on schedule", checked=task.get("enabled", True))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.name.textChanged.connect(self.check)
        self.prompt.textChanged.connect(self.check)
        self.check()
        note = QLabel("Nobody is asked during a run: what is not listed here, or allowed by your Claude settings, "
                      "is denied. The default only reads.", wordWrap=True)
        form = QFormLayout(self)
        form.addRow("Name", self.name)
        form.addRow("Prompt", self.prompt)
        form.addRow("Schedule", when)
        form.addRow("Run in", self.where)
        form.addRow("Allowed tools", self.tools)
        form.addRow("", note)
        form.addRow("", self.enabled)
        form.addRow(buttons)

    def show_schedule(self):
        daily = self.schedule.currentIndex() == 1
        self.hours.setVisible(not daily)
        self.at.setVisible(daily)

    def check(self):
        self.ok.setEnabled(bool(self.name.text().strip() and self.prompt.toPlainText().strip()))

    def fields(self):
        daily = self.schedule.currentIndex() == 1
        return {"name": " ".join(self.name.text().split()), "prompt": self.prompt.toPlainText().strip(),
                "hours": None if daily else self.hours.value(),
                "at": self.at.time().toString("HH:mm") if daily else None,
                "where": self.where.currentData(), "tools": self.tools.text().strip(),
                "enabled": self.enabled.isChecked()}


def state_label(task, held, now):
    """(text, color) of a task's row; held: another task of the repository waits for the user."""
    state = task["state"]
    if state == "running":
        return "running", theme.current.accent
    if state == "need_you":
        return "needs you", theme.current.red
    if state == "failed":
        return "failed", theme.current.red
    if held:
        return "paused", theme.current.muted
    last = f"done {time.strftime('%H:%M', time.localtime(task['ran']))} · " if state == "done" else ""
    if task.get("now") or task.get("queue") and task["enabled"]:
        return last + "waiting to run", theme.current.text
    if not task["enabled"]:
        return last + "off", theme.current.muted
    minutes = max(0, int((task["next"] - now) // 60))
    ahead = f"{minutes // 60}h {minutes % 60}m" if minutes >= 60 else f"{minutes}m"
    return f"{last}next in {ahead}", theme.current.text


class BotPanel(QWidget):
    """The tasks of one repository: double-click to see a run that needs you, or to edit."""

    open_run = Signal(dict)  # the task whose conversation is to be opened
    changed = Signal()

    def __init__(self, runner):
        super().__init__()
        self.runner = runner
        self.repo = ""
        self.title = QLabel()
        self.add_button = QPushButton("Add task", clicked=lambda: self.edit(None))
        self.continue_button = QPushButton("Continue", clicked=self.resume,
                                           toolTip="You have seen to it: let this repository's tasks run again")
        self.list = QListWidget(wordWrap=True, spacing=3)
        self.list.itemDoubleClicked.connect(self.activate)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.menu)
        top = QHBoxLayout()
        top.addWidget(self.title, 1)
        top.addWidget(self.continue_button)
        top.addWidget(self.add_button)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(top)
        lay.addWidget(self.list)
        self.load()

    def set_repo(self, repo):
        if repo != self.repo:
            self.repo = repo
            self.list.setCurrentRow(-1)
        self.load()

    def load(self):
        self.title.setText(f"Bots · {os.path.basename(self.repo) or 'no repository'}")
        self.add_button.setEnabled(bool(self.repo))
        found = bots.tasks(self.repo)
        held = bots.blocked(found, self.repo)
        self.continue_button.setVisible(held)
        while self.list.count() > len(found):
            self.list.takeItem(self.list.count() - 1)
        for row, task in enumerate(found):
            item = self.list.item(row) or QListWidgetItem(self.list)
            text, color = state_label(task, held, time.time())
            item.setData(Qt.UserRole, task["id"])
            item.setText(f"{task['name']}\n{text}")
            item.setToolTip(task.get("summary") or task["prompt"])
            item.setForeground(QColor(color))

    def task(self, item):
        return item and next((t for t in bots.tasks(self.repo) if t["id"] == item.data(Qt.UserRole)), None)

    def done(self):
        self.load()
        self.changed.emit()

    def edit(self, task):
        repo = self.repo  # the session on screen may change while the dialog is open
        dialog = TaskDialog(self, task)
        if dialog.exec() != QDialog.Accepted:
            return
        fields = dialog.fields()
        if task:
            bots.update(task["id"], next=bots.next_run(fields, time.time()), queue=[], **fields)
        else:
            bots.add(repo, fields, time.time())
        self.done()

    def activate(self, item):
        task = self.task(item)
        if not task:
            return
        if task["state"] in bots.BLOCKING and task.get("session"):
            self.show_result(task)
        else:
            self.edit(task)

    def show_result(self, task):
        box = QMessageBox(QMessageBox.Information, f"Bot · {task['name']}",
                          f"{task.get('cwd', '')}\n\n{task.get('summary', '')}", QMessageBox.Close, self)
        box.setTextFormat(Qt.PlainText)
        open_button = box.addButton("Open conversation", QMessageBox.AcceptRole)
        open_button.setEnabled(bool(task.get("session")) and task["state"] != "running")
        box.exec()
        if box.clickedButton() is open_button:
            self.open_run.emit(task)

    def resume(self):
        bots.resume(self.repo)
        self.done()

    def run_now(self, number):
        bots.update(number, now=True)
        self.done()

    def remove(self, task):
        if QMessageBox.question(self, "Bot", f"Delete the task “{task['name']}”?") != QMessageBox.Yes:
            return
        self.runner.stop(task["id"])
        bots.remove(task["id"])
        self.done()

    def menu(self, pos):
        task = self.task(self.list.itemAt(pos))
        if not task:
            return
        number, running = task["id"], task["state"] == "running"
        menu = QMenu(self)
        run = menu.addAction("Run now", lambda: self.run_now(number))
        run.setEnabled(not running and not bots.blocked(bots.load(), self.repo))
        if running:
            menu.addAction("Stop", lambda: (self.runner.stop(number), self.done()))
        if task.get("ran") or task["state"] in bots.BLOCKING:
            menu.addAction("Last result…", lambda: self.show_result(task))
        menu.addAction("Edit…", lambda: self.edit(task))
        menu.addAction("Delete…", lambda: self.remove(task))
        menu.exec(self.list.viewport().mapToGlobal(pos))
