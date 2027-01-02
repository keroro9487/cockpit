"""The Watch tab of the left column, and the windows that set up what is watched."""
import os
import shutil
import time

from PySide6.QtCore import Qt, QTime, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu, QPlainTextEdit, QPushButton, QSpinBox,
                               QTabWidget, QTimeEdit, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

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
    def __init__(self, parent, routine=None):
        super().__init__(parent)
        routine = routine or {}
        self.setWindowTitle("Edit routine" if routine else "New routine")
        self.setMinimumWidth(520)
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
            "A line for the shell (PowerShell on Windows). An exit code other than 0 means that it needs you. A line "
            f"of output that starts with “{routines.NOTICE.strip()}” is shown as news.")
        if self.new:  # the schedule that suits the type, until the user has chosen
            minutes = DEFAULT_MINUTES[kind]
            self.unit.setCurrentIndex(1 if minutes % 60 == 0 else 0)
            self.amount.setValue(minutes // 60 if minutes % 60 == 0 else minutes)

    def check(self):
        self.ok.setEnabled(bool(self.name.text().strip() and self.body.toPlainText().strip()))

    def fields(self):
        daily = self.schedule.currentIndex() == 1
        return {"name": " ".join(self.name.text().split()), "kind": self.kind.currentData(),
                "body": self.body.toPlainText().strip(),
                "minutes": None if daily else self.amount.value() * self.unit.currentData(),
                "at": self.at.time().toString("HH:mm") if daily else None,
                "where": self.where.currentData(), "tools": self.tools.text().strip(),
                "enabled": self.enabled.isChecked()}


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


class WatchPanel(QWidget):
    """What needs the user in the repository on screen, and no more: the rest is in the Manage window."""

    manage = Signal()
    activated = Signal(tuple)  # the data of the row that was clicked
    menu_asked = Signal(tuple, QMenu)  # the data of the row, and the menu to fill

    def __init__(self):
        super().__init__()
        self.shown = None  # what was shown last
        # the window puts it beside the tabs: a row of its own would say again what the tab says
        self.manage_button = QToolButton(text="Manage…", autoRaise=True,
                                         toolTip="Routines, built-in checks and all results")
        self.manage_button.clicked.connect(lambda: self.manage.emit())
        self.list = QListWidget(wordWrap=True, spacing=3)
        self.list.itemClicked.connect(lambda item: self.activated.emit(item.data(Qt.UserRole)))
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.menu)
        self.foot = QLabel(wordWrap=True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.list)
        lay.addWidget(self.foot)

    def show_problems(self, rows, foot):
        """rows: (data, what is wrong or new, where, tooltip, whether it is wrong, time or "") each."""
        if (rows, foot) == self.shown:  # not anew at each poll: the selection and scroll would be lost
            return
        self.shown = rows, foot
        self.foot.setText(foot)
        self.list.clear()
        for data, what, where, tip, bad, when in rows:
            first = " ".join(filter(None, (when, '✖' if bad else '●', what)))  # the time leads
            item = QListWidgetItem(f"{first}\n     {where}", self.list)
            item.setData(Qt.UserRole, data)
            item.setToolTip(tip)
            highlight(item.font(), item.setFont)
            item.setForeground(QColor(theme.current.red if bad else theme.current.accent))

    def menu(self, pos):
        item = self.list.itemAt(pos)
        if not item:
            return
        menu = QMenu(self)
        self.menu_asked.emit(item.data(Qt.UserRole), menu)
        if not menu.isEmpty():
            menu.exec(self.list.viewport().mapToGlobal(pos))


def highlight(font, apply):
    font.setBold(True)
    apply(font)


def table(columns):
    tree = QTreeWidget(rootIsDecorated=False)
    tree.setHeaderLabels(columns)
    return tree


def fill(tree, rows):
    """rows: (data, cells, tooltip, color, whether to highlight it) each. The selected row stays selected."""
    current = tree.currentItem() and tree.currentItem().data(0, Qt.UserRole)
    scroll = tree.verticalScrollBar().value()
    tree.clear()
    for data, cells, tip, color, strong in rows:
        item = QTreeWidgetItem(tree, cells)
        item.setData(0, Qt.UserRole, data)
        for column in range(len(cells)):
            item.setToolTip(column, tip)
            item.setForeground(column, QColor(color))
            if strong:
                highlight(item.font(column), lambda font: item.setFont(column, font))
        if data == current:
            tree.setCurrentItem(item)
    for column in range(tree.columnCount() - 1):
        tree.resizeColumnToContents(column)
    tree.verticalScrollBar().setValue(scroll)


class ManageDialog(QDialog):
    """The routines, built-in checks and results of one repository. window: the main window, which does what is asked
    for here."""

    def __init__(self, window, repo, kinds):
        super().__init__(window)
        self.window, self.repo = window, repo
        self.shown = None  # what the tables were built from
        self.setWindowTitle(f"Watch · {os.path.basename(repo)}")
        self.resize(860, 520)
        self.tabs = QTabWidget()

        page = QWidget()
        lay = QVBoxLayout(page)
        self.routines = table(["Routine", "Type", "Runs", "State"])
        self.routines.itemDoubleClicked.connect(lambda *_: self.edit())
        self.routines.itemChanged.connect(self.tick)
        self.routines.currentItemChanged.connect(lambda *_: self.enable())
        lay.addWidget(QLabel("Your own checks. Untick one to stop it from running on schedule."))
        lay.addWidget(self.routines)
        row = QHBoxLayout()
        self.actions = {}
        for label, act in (("Add…", lambda: window.edit_routine(None, self, repo)), ("Edit…", self.edit),
                           ("Run now", lambda: window.run_now(self.number())),
                           ("Stop", lambda: window.stop_routine(self.number())),
                           ("Delete…", lambda: window.delete_routine(self.number(), self))):
            button = self.actions[label] = QPushButton(label, autoDefault=False)
            button.clicked.connect(lambda _=False, act=act: (act(), self.load(), self.enable()))
            row.addWidget(button)
        row.addStretch()
        lay.addLayout(row)
        self.tabs.addTab(page, "Routines")

        page = self.checks_page(window, repo, kinds)
        self.tabs.addTab(page, "Built-in checks")

        self.results = table(["What", "Where", "When", "Result"])
        self.results.itemDoubleClicked.connect(
            lambda item, _: window.open_row(item.data(0, Qt.UserRole), self))
        self.tabs.addTab(self.results, "Results")

        lay = QVBoxLayout(self)
        lay.addWidget(self.tabs)
        close = QPushButton("Close", clicked=self.accept, autoDefault=False)
        lay.addWidget(close, 0, Qt.AlignRight)
        self.load()
        self.enable()

    def checks_page(self, window, repo, kinds):
        """One switch, and under it all that only matters while it is on, greyed out together while it is off."""
        page = QWidget()
        lay = QVBoxLayout(page)
        self.on = QCheckBox("Check this repository's sessions")
        bold = self.on.font()
        bold.setBold(True)
        self.on.setFont(bold)
        lay.addWidget(self.on)
        lay.addWidget(QLabel("Looks at each session's worktree in the background. No Claude, no tokens.",
                             wordWrap=True))
        self.settings = QWidget()
        inner = QVBoxLayout(self.settings)
        inner.setContentsMargins(24, 12, 0, 0)

        row = QHBoxLayout()
        self.minutes = QSpinBox(minimum=1, maximum=24 * 60, value=window.watch_minutes(repo), suffix=" minutes")
        row.addWidget(QLabel("Every"))
        row.addWidget(self.minutes)
        row.addWidget(QPushButton("Check now", clicked=lambda: window.check_now(repo), autoDefault=False))
        row.addStretch()
        inner.addLayout(row)

        self.gh = bool(shutil.which("gh"))
        self.kinds = {}
        for heading, group in (("The branch", ("behind", "merged")), ("Its pull request on GitHub", ("ci", "review"))):
            inner.addSpacing(12)
            inner.addWidget(QLabel(f"<b>{heading}</b>"))
            for kind in group:
                box = self.kinds[kind] = QCheckBox(kinds[kind])
                box.toggled.connect(lambda on, kind=kind: (window.set_kind(repo, kind, on), self.show_kinds()))
                inner.addWidget(box)
        inner.addWidget(QLabel("Needs the gh CLI, signed in." if self.gh else
                               "Not available: the gh CLI is not installed.", wordWrap=True))

        lay.addWidget(self.settings)
        lay.addStretch()
        self.on.toggled.connect(lambda on: (window.set_repo_watched(repo, on), self.show_kinds()))
        self.minutes.valueChanged.connect(lambda minutes: window.set_watch_minutes(repo, minutes))
        self.show_kinds()
        return page

    def show_kinds(self):
        off = self.window.off_of(self.repo)
        on = not set(self.kinds) <= set(off)
        for kind, box in (("", self.on), *self.kinds.items()):
            usable = self.gh or kind not in ("ci", "review")
            box.blockSignals(True)
            box.setChecked(on if not kind else kind not in off and usable)
            box.setEnabled(usable)
            box.blockSignals(False)
        self.settings.setEnabled(on)

    def load(self):
        now = time.time()
        found = []
        for routine in routines.load():
            if routine["repo"] != self.repo:
                continue
            state, color = state_text(routine, routine["id"] in self.window.runner.running, now)
            when = routine["at"] and f"daily {routine['at']}" or f"every {every(routine['minutes'])}"
            cells = [routine["name"], "Claude" if routine["kind"] == "claude" else "Command", when, state]
            found.append((routine["id"], cells, routine["body"], color, routine["enabled"]))
        results = [r for r in self.window.watch_results() if r["repo"] == self.repo]
        if (found, results) == self.shown:
            return
        self.shown = found, results
        self.routines.blockSignals(True)
        fill(self.routines, [(*row[:4], False) for row in found])
        for i, row in enumerate(found):
            self.routines.topLevelItem(i).setCheckState(0, Qt.Checked if row[4] else Qt.Unchecked)
        self.routines.resizeColumnToContents(0)
        self.routines.blockSignals(False)
        rows = []
        for r in results:
            new = r["data"][0] == "notice" and r["state"] == "new"
            color = theme.current.red if r["bad"] else theme.current.accent if new else theme.current.text
            rows.append((r["data"], [r["what"], r["where"], r["when"], r["state"]], r["tip"], color, r["bad"] or new))
        fill(self.results, rows)

    def number(self):
        item = self.routines.currentItem()
        return item and item.data(0, Qt.UserRole)

    def enable(self):
        number = self.number()
        running = number in self.window.runner.running
        for label, button in self.actions.items():
            button.setEnabled(label == "Add…" or bool(number) and (label != "Stop" or running)
                              and (label != "Run now" or not running))

    def edit(self):
        if self.number():
            self.window.edit_routine(self.number(), self)
            self.load()

    def tick(self, item, column):
        self.window.enable_routine(item.data(0, Qt.UserRole), item.checkState(0) == Qt.Checked)
        self.load()
