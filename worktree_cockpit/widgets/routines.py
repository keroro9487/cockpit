"""The Watch panel of the left column, and the windows that set up what is watched."""
import os
import re
import shutil
import time

from PySide6.QtCore import QRect, QSize, Qt, QTime, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPalette, QRegion
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu, QPlainTextEdit, QPushButton, QSpinBox,
                               QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTabWidget, QTimeEdit, QToolButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from worktree_cockpit import routines
from worktree_cockpit.widgets import theme

UNITS = (("minutes", 1), ("hours", 60))
DEFAULT_MINUTES = {"command": 5, "claude": 240}  # every run of a Claude costs tokens
TAG_ROLE = Qt.UserRole + 1  # whether a [tag] that the text starts with is colored
WHEN_ROLE = Qt.UserRole + 2  # the time of a row of the Watch tab
BAD_ROLE = Qt.UserRole + 3  # whether that row is a problem
TAG = re.compile(r"\[([^\]\n]+)\]")  # "[Release] v1.0"
URL = re.compile(r"https?://\S+")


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


class TagDelegate(QStyledItemDelegate):
    """Draws the [tag] that a text starts with in the accent color, and the rest as usual."""

    def paint(self, painter, option, index):
        tag = index.data(TAG_ROLE) and TAG.match(index.data(Qt.DisplayRole))
        if not tag:
            return super().paint(painter, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        style = opt.widget.style()
        area = style.subElementRect(QStyle.SE_ItemViewItemText, opt, opt.widget)
        margin = style.pixelMetric(QStyle.PM_FocusFrameHMargin, opt, opt.widget) + 1
        box = QRect(area.left() + margin, area.top(), opt.fontMetrics.horizontalAdvance(tag[0]), area.height())
        # the same text twice, each time only a part of it: so the tag is exactly where the style puts it
        for region, color in ((QRegion(opt.rect) - QRegion(box), None), (QRegion(box) & QRegion(opt.rect),
                                                                        QColor(theme.current.accent))):
            painter.save()
            painter.setClipRegion(region, Qt.IntersectClip)
            if color:
                opt.palette.setColor(QPalette.Text, color)
                opt.palette.setColor(QPalette.HighlightedText, color)
            style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
            painter.restore()


def two_lines(what, where):
    """(title, detail) of a row of the Watch tab. The address that a text ends with is the detail, in place of where."""
    title = " ".join(what.split())
    link = URL.search(title)
    if link and link.start() and link.end() == len(title):
        return title[:link.start()].rstrip(" :-–—") or title, link[0]
    return title, where


class WatchDelegate(QStyledItemDelegate):
    """Draws an item whose text is "title\\ndetail": a bar in the color of its kind, the title with the time at its
    right, and the detail below it, small and muted. The [tag] that a notice starts with has the accent
    color."""

    PAD = 7

    @staticmethod
    def small(font):
        font = QFont(font)
        if font.pointSizeF() > 0:
            font.setPointSizeF(font.pointSizeF() * 0.9)
        else:
            font.setPixelSize(max(1, round(font.pixelSize() * 0.9)))
        return font

    def sizeHint(self, option, index):
        return QSize(0, QFontMetrics(option.font).height() + 2 + QFontMetrics(self.small(option.font)).height()
                     + 2 * self.PAD)

    def paint(self, painter, option, index):
        t = theme.current
        title, _, detail = index.data(Qt.DisplayRole).partition("\n")
        when = index.data(WHEN_ROLE)
        selected = option.state & QStyle.State_Selected
        row, small = option.rect, self.small(option.font)
        metrics, small_metrics = QFontMetrics(option.font), QFontMetrics(small)
        painter.save()
        if selected or option.state & QStyle.State_MouseOver:
            painter.fillRect(row, QColor(t.selection if selected else t.raised))
        painter.fillRect(row.left(), row.bottom(), row.width(), 1, QColor(t.raised))
        painter.fillRect(row.left(), row.top() + 4, 3, row.height() - 8,
                         QColor(t.red if index.data(BAD_ROLE) else t.accent))
        inner = row.adjusted(12, self.PAD, -8, -self.PAD)
        top = QRect(inner.left(), inner.top(), inner.width(), metrics.height())
        bottom = QRect(inner.left(), top.bottom() + 3, inner.width(), small_metrics.height())
        room = top.width() - (small_metrics.horizontalAdvance(when) + 10 if when else 0)
        painter.setFont(option.font)
        painter.setPen(QColor(t.strong if selected else t.text))
        title = metrics.elidedText(title, Qt.ElideRight, room)
        tag = not index.data(BAD_ROLE) and TAG.match(title)
        if tag:
            painter.setPen(QColor(t.accent))
            painter.drawText(top, Qt.AlignVCenter, tag[0])
            painter.setPen(QColor(t.strong if selected else t.text))
        skip = len(tag[0]) if tag else 0
        painter.drawText(top.adjusted(metrics.horizontalAdvance(title[:skip]), 0, 0, 0), Qt.AlignVCenter, title[skip:])
        painter.setFont(small)
        painter.setPen(QColor(t.text if selected else t.muted))
        painter.drawText(top, Qt.AlignVCenter | Qt.AlignRight, when)
        painter.drawText(bottom, Qt.AlignVCenter, small_metrics.elidedText(detail, Qt.ElideRight, bottom.width()))
        painter.restore()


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
        self.list = QListWidget()
        self.list.setItemDelegate(WatchDelegate(self.list))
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
            item = QListWidgetItem("\n".join(two_lines(what, where)), self.list)
            item.setData(Qt.UserRole, data)
            item.setData(WHEN_ROLE, when)
            item.setData(BAD_ROLE, bad)
            item.setToolTip(tip if what in tip else f"{what}\n{tip}")  # the row may have no room for all of it

    def menu(self, pos):
        item = self.list.itemAt(pos)
        if not item:
            return
        menu = QMenu(self)
        self.menu_asked.emit(item.data(Qt.UserRole), menu)
        if not menu.isEmpty():
            menu.exec(self.list.viewport().mapToGlobal(pos))


def table(columns):
    tree = QTreeWidget(rootIsDecorated=False)
    tree.setHeaderLabels(columns)
    return tree


def fill(tree, rows):
    """rows: (data, cells, tooltip, color) each. The selected row stays selected."""
    current = tree.currentItem() and tree.currentItem().data(0, Qt.UserRole)
    scroll = tree.verticalScrollBar().value()
    tree.clear()
    for data, cells, tip, color in rows:
        item = QTreeWidgetItem(tree, cells)
        item.setData(0, Qt.UserRole, data)
        for column in range(len(cells)):
            item.setToolTip(column, tip)
            item.setForeground(column, QColor(color))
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
        self.results.setItemDelegateForColumn(0, TagDelegate(self.results))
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
        fill(self.routines, [row[:4] for row in found])
        for i, row in enumerate(found):
            self.routines.topLevelItem(i).setCheckState(0, Qt.Checked if row[4] else Qt.Unchecked)
        self.routines.resizeColumnToContents(0)
        self.routines.blockSignals(False)
        fill(self.results, [(r["data"], [r["what"], r["where"], r["when"], r["state"]],
                             r["tip"], theme.current.red if r["bad"] else theme.current.text) for r in results])
        for i, r in enumerate(results):
            self.results.topLevelItem(i).setData(0, TAG_ROLE, r["data"][0] == "notice")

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
