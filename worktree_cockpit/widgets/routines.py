"""The Watch tab of the left column, and the dialogs that set up what is watched."""
import os
import time

from PySide6.QtCore import Qt, QTime, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMenu, QPlainTextEdit, QPushButton, QSpinBox, QTimeEdit, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from worktree_cockpit import routines
from worktree_cockpit.widgets import theme

UNITS = (("minutes", 1), ("hours", 60))
DEFAULT_MINUTES = {"command": 5, "claude": 240}  # every run of a Claude costs tokens


def every(minutes):
    return f"{minutes // 60}h" if minutes % 60 == 0 else f"{minutes}m"


def buttons_of(dialog):
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


class RoutineDialog(QDialog):
    def __init__(self, parent, repos, repo, routine=None):
        """repos: (name, repository) to choose from; repo: the one chosen for a new routine."""
        super().__init__(parent)
        routine = routine or {}
        self.setWindowTitle("Edit routine" if routine else "New routine")
        self.setMinimumWidth(520)
        self.repo = QComboBox()
        for name, each in repos:
            self.repo.addItem(name, each)
        self.repo.setCurrentIndex(max(0, self.repo.findData(routine.get("repo", repo))))
        self.repo.setEnabled(not routine)
        self.name = QLineEdit(routine.get("name", ""))
        self.kind = QComboBox()
        self.kind.addItem("Command (no tokens)", "command")
        self.kind.addItem("Claude prompt", "claude")
        self.kind.setCurrentIndex(self.kind.findData(routine.get("kind", "command")))
        self.body = QPlainTextEdit(routine.get("body", ""))
        self.schedule = QComboBox()
        self.schedule.addItems(["Every", "Daily at"])
        minutes = routine.get("minutes") or DEFAULT_MINUTES[self.kind.currentData()]
        in_hours = minutes % 60 == 0
        self.amount = QSpinBox(minimum=1, maximum=10000, value=minutes // 60 if in_hours else minutes)
        self.unit = QComboBox()
        for name, factor in UNITS:
            self.unit.addItem(name, factor)
        self.unit.setCurrentIndex(1 if in_hours else 0)
        self.at = QTimeEdit(QTime.fromString(routine.get("at") or "09:00", "HH:mm"), displayFormat="HH:mm")
        when = QHBoxLayout()
        for widget in (self.schedule, self.amount, self.unit, self.at):
            when.addWidget(widget)
        when.addStretch()
        self.schedule.setCurrentIndex(1 if routine.get("at") else 0)
        self.where = QComboBox()
        self.where.addItem("The repository folder", "main")
        self.where.addItem("Every worktree, one after another", "worktrees")
        self.where.setCurrentIndex(self.where.findData(routine.get("where", "main")))
        self.tools = QLineEdit(routine.get("tools") or routines.DEFAULT_TOOLS)
        self.tools.setCursorPosition(0)  # show the start of a long list
        self.note = QLabel(wordWrap=True)
        self.enabled = QCheckBox("Run on schedule", checked=routine.get("enabled", True))
        buttons = buttons_of(self)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.form = QFormLayout(self)
        self.form.addRow("Repository", self.repo)
        self.form.addRow("Name", self.name)
        self.form.addRow("Type", self.kind)
        self.form.addRow("Command", self.body)
        self.form.addRow("Schedule", when)
        self.form.addRow("Run in", self.where)
        self.form.addRow("Allowed tools", self.tools)
        self.form.addRow("", self.note)
        self.form.addRow("", self.enabled)
        self.form.addRow(buttons)
        self.schedule.currentIndexChanged.connect(self.show_schedule)
        self.kind.currentIndexChanged.connect(self.show_kind)
        self.name.textChanged.connect(self.check)
        self.body.textChanged.connect(self.check)
        self.new = not routine
        self.show_schedule()
        self.show_kind()
        self.check()

    def show_schedule(self):
        daily = self.schedule.currentIndex() == 1
        self.amount.setVisible(not daily)
        self.unit.setVisible(not daily)
        self.at.setVisible(daily)

    def show_kind(self):
        kind = self.kind.currentData()
        claude = kind == "claude"
        self.form.labelForField(self.body).setText("Prompt" if claude else "Command")
        self.form.setRowVisible(self.tools, claude)
        self.note.setText(
            "Nobody is asked during a run: a tool that is neither listed here nor allowed by your Claude settings is "
            "denied. The default only reads. Once it needs you, it waits until you have seen to it." if claude else
            "A line for the shell (PowerShell on Windows). An exit code other than 0 means that it needs you.")
        if self.new:  # the schedule that suits the type, until the user has chosen
            minutes = DEFAULT_MINUTES[kind]
            self.unit.setCurrentIndex(1 if minutes % 60 == 0 else 0)
            self.amount.setValue(minutes // 60 if minutes % 60 == 0 else minutes)

    def check(self):
        self.ok.setEnabled(bool(self.repo.count() and self.name.text().strip() and self.body.toPlainText().strip()))

    def fields(self):
        daily = self.schedule.currentIndex() == 1
        return {"name": " ".join(self.name.text().split()), "kind": self.kind.currentData(),
                "body": self.body.toPlainText().strip(),
                "minutes": None if daily else self.amount.value() * self.unit.currentData(),
                "at": self.at.time().toString("HH:mm") if daily else None,
                "where": self.where.currentData(), "tools": self.tools.text().strip(),
                "enabled": self.enabled.isChecked()}


class ChecksDialog(QDialog):
    """The built-in checks: how often, and for the repository on screen, what for."""

    def __init__(self, parent, on, minutes, repo_name, kinds, off):
        super().__init__(parent)
        self.setWindowTitle("Built-in checks")
        self.enabled = QCheckBox("Look at the sessions' worktrees", checked=on)
        self.minutes = QSpinBox(minimum=1, maximum=24 * 60, value=minutes, suffix=" minutes")
        form = QFormLayout(self)
        form.addRow("", self.enabled)
        form.addRow("Every", self.minutes)
        self.kinds = {}
        if repo_name:
            for kind, label in kinds.items():
                box = self.kinds[kind] = QCheckBox(label, checked=kind not in off)
                form.addRow(repo_name if len(self.kinds) == 1 else "", box)
        form.addRow("", QLabel("CI and review comments need the gh CLI, signed in."))
        form.addRow(buttons_of(self))


def state_text(routine, running, now):
    """(text, color) of a routine's row."""
    states = [r["state"] for r in routine["results"].values()]
    if running:
        return "running", theme.current.accent
    bad = [s for s in states if s in routines.BAD]
    if bad:
        return ("needs you" if "need_you" in bad else "failed"), theme.current.red
    if routine.get("now") or routine["queue"] and routine["enabled"]:
        return "waiting to run", theme.current.text
    if not routine["enabled"]:
        return "off", theme.current.muted
    minutes = max(0, int((routine["next"] - now + 59) // 60))
    ahead = f"{minutes // 60}h {minutes % 60}m" if minutes >= 60 else f"{minutes}m"
    return f"{'ok · ' if 'ok' in states else ''}next in {ahead}", theme.current.text


def routine_rows(found, running, now):
    """(data, text, tooltip, color, children) of each routine, its folders as the children."""
    rows = []
    for routine in found:
        text, color = state_text(routine, routine["id"] in running, now)
        when = routine["at"] and f"daily {routine['at']}" or every(routine["minutes"])
        children = []
        for folder, result in routine["results"].items():
            state = result["state"] or "seen"
            ran = f" {time.strftime('%H:%M', time.localtime(result['ran']))}" if result.get("ran") else ""
            summary = (result.get("summary") or "").strip()
            last = summary.splitlines()[-1] if summary else ""
            shade = theme.current.red if state in routines.BAD else theme.current.muted
            children.append((("result", routine["id"], folder), f"{os.path.basename(folder)}: {state}{ran}  {last}",
                             f"{folder}\n{summary}", shade, []))
        rows.append((("routine", routine["id"]),
                     f"{routine['name']} ({os.path.basename(routine['repo'])}, {when}) · {text}", routine["body"], color,
                     children))
    return rows


class WatchPanel(QWidget):
    """A tree of what is watched and what was found. The window says what is in it, and does what is asked of it."""

    add = Signal()
    check_now = Signal()
    activated = Signal(tuple)  # the data of the row that was double-clicked
    menu_asked = Signal(tuple, QMenu)  # the data of the row, and the menu to fill

    def __init__(self):
        super().__init__()
        self.shown = None  # what the tree was built from
        top = QHBoxLayout()
        top.addStretch()
        top.addWidget(QPushButton("Add routine", clicked=lambda: self.add.emit(), autoDefault=False))
        top.addWidget(QPushButton("Check now", clicked=lambda: self.check_now.emit(), autoDefault=False,
                                  toolTip="Run the built-in checks now"))
        self.tree = QTreeWidget(headerHidden=True, indentation=14)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.itemDoubleClicked.connect(lambda item, _: self.activated.emit(item.data(0, Qt.UserRole)))
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.menu)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(top)
        lay.addWidget(self.tree)

    def show_rows(self, rows):
        if rows == self.shown:  # not anew at each poll: the selection and the scroll would be lost
            return
        self.shown = rows
        scroll = self.tree.verticalScrollBar().value()
        current = self.tree.currentItem() and self.tree.currentItem().data(0, Qt.UserRole)
        self.tree.clear()

        def put(parent, row):
            data, text, tip, color, children = row
            item = QTreeWidgetItem(parent, [text])
            item.setData(0, Qt.UserRole, data)
            item.setToolTip(0, tip)
            item.setForeground(0, QColor(color))
            item.setExpanded(True)
            if data == current:
                self.tree.setCurrentItem(item)
            for child in children:
                put(item, child)

        for row in rows:
            put(self.tree, row)
        self.tree.verticalScrollBar().setValue(scroll)

    def menu(self, pos):
        item = self.tree.itemAt(pos)
        if not item:
            return
        menu = QMenu(self)
        self.menu_asked.emit(item.data(0, Qt.UserRole), menu)
        if not menu.isEmpty():
            menu.exec(self.tree.viewport().mapToGlobal(pos))
