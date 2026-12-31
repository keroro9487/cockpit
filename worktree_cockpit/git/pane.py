"""The git pane.

From git_ui, MIT license, see LICENSE."""
import os
import shutil
import sys
import tempfile

from PySide6.QtCore import (QEvent, QProcess, QProcessEnvironment, QRect, QTimer, Qt, Signal)
from PySide6.QtGui import (QAction, QBrush, QColor, QFont, QFontMetrics, QIcon, QPainter, QPalette, QPen,
                           QTextBlockFormat, QTextCursor)
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
                               QStyle, QStyleOptionViewItem, QStyledItemDelegate, QTextBrowser, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from worktree_cockpit.git.ops import (LOG_DATE, LOG_FORMAT, ai_input, change_marks, commit_message,
                         default_remote_branch, diff_revs, diff_tool, difftool_command, discard, edit_check, git, git_run, graph_rows,
                         in_progress, is_ancestor, log_state, parse_log, parse_name_status, parse_refs, push_args, rebase_targets,
                         rebasing, reword, side_by_side, split_status, stage, stash_apply, stash_drop, stash_push, stashes,
                         unstage)
from worktree_cockpit.terminal.terminal import DEFAULT_FONT
from worktree_cockpit.widgets import theme
from worktree_cockpit.widgets.background import Background, Latest
from worktree_cockpit.widgets.icons import arrow_icon

AI_TOOL = "claude"
# No tools, hooks or settings: the diff is untrusted input
AI_ARGS = ["-p", "--model", "haiku", "--safe-mode", "--tools", "", "--no-session-persistence", "--system-prompt",
           "Write a git commit message for the staged diff on stdin: a subject line of at most 72 characters, then, "
           "only if the change needs explaining, a blank line and a short body wrapped at 72 characters. Follow the "
           "style of the recent commit subjects. Reply with the message only, without quotes or code fences."]
POLL_MS = 2000
MIN_MESSAGE_W = 100  # pixels, of the log's Message column
LOG_LIMIT = 500
LANE_W = 14
LANE_COLORS = ["#c0392b", "#2471a3", "#229954", "#d68910", "#7d3c98", "#17a589", "#ba4a00", "#6c7a96"]
GRAPH_ROLE = Qt.UserRole + 1
REFS_ROLE = Qt.UserRole + 2
STATUS_COLORS = {"M": "yellow", "T": "yellow", "A": "green", "D": "red", "R": "purple", "C": "purple",
                 "??": "muted", "U": "red"}  # names of theme colors


class ChangeMap(QWidget):
    """Strip beside the diff's scrollbar: one tick per run of changed rows, scaled to the whole file.
    Click or drag to jump there."""

    def __init__(self, scrollbar):
        super().__init__()
        self.scrollbar = scrollbar
        self.marks, self.total = [], 0
        self.setFixedWidth(12)

    def set_marks(self, marks, total):
        self.marks, self.total = marks, total
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(theme.current.diff_pad))
        for start, count, kind in self.marks:
            top = start * self.height() // self.total
            painter.fillRect(1, top, self.width() - 2, max(2, count * self.height() // self.total),
                             QColor(getattr(theme.current, f"mark_{kind}")))

    def mousePressEvent(self, event):
        if self.total:
            row = int(event.position().y() * self.total / self.height())
            self.scrollbar.setValue(row - self.scrollbar.pageStep() // 2)

    mouseMoveEvent = mousePressEvent


def code_font():
    """The font of the diff and of commit messages."""
    family, size = DiffView.font_choice
    font = QFont(family)
    font.setStyleHint(QFont.TypeWriter)
    font.setPixelSize(size)  # pixels, as in the terminals
    return font


class DiffView(QWidget):
    font_choice = (DEFAULT_FONT, 16)  # family, size in pixels

    def __init__(self):
        super().__init__()
        self.header = QLabel()
        self.header.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.left, self.right = QPlainTextEdit(), QPlainTextEdit()
        for ed in (self.left, self.right):
            ed.setReadOnly(True)
            ed.setLineWrapMode(QPlainTextEdit.NoWrap)
        for a, b in ((self.left, self.right), (self.right, self.left)):
            a.verticalScrollBar().valueChanged.connect(b.verticalScrollBar().setValue)
            a.horizontalScrollBar().valueChanged.connect(b.horizontalScrollBar().setValue)
        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.left)
        split.addWidget(self.right)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.header)
        self.map = ChangeMap(self.right.verticalScrollBar())
        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(split, 1)
        body.addWidget(self.map)
        lay.addLayout(body, 1)
        self.apply_font()

    def apply_font(self):
        font = code_font()
        for ed in (self.left, self.right):
            ed.setFont(font)
            ed.setTabStopDistance(4 * ed.fontMetrics().horizontalAdvance(" "))

    def clear(self):
        self.header.setText("")
        self.left.clear()
        self.right.clear()
        self.map.set_marks([], 0)

    def show_diff(self, title, diff_text):
        self.header.setText(title)
        rows = side_by_side(diff_text)
        if not rows:
            msg = "Binary file" if "Binary files" in diff_text else "No textual changes"
            rows = [(None, msg, None, msg, "gap")]
        left = {"chg": "del", "del": "del", "add": "pad", "gap": "gap"}
        right = {"chg": "add", "add": "add", "del": "pad", "gap": "gap"}
        colors = {kind: getattr(theme.current, f"diff_{kind}") for kind in ("del", "add", "pad", "gap")}
        self._fill(self.left, [(r[0], r[1], colors.get(left.get(r[4]))) for r in rows])
        self._fill(self.right, [(r[2], r[3], colors.get(right.get(r[4]))) for r in rows])
        self.map.set_marks(change_marks(rows), len(rows))
        first = next((i for i, r in enumerate(rows) if r[4] != "same"), 0)
        self.left.verticalScrollBar().setValue(max(0, first - 5))

    @staticmethod
    def _fill(editor, lines):
        """lines: (number or None, text or None, background color or None)."""
        editor.clear()
        cur = QTextCursor(editor.document())
        cur.beginEditBlock()
        for i, (no, text, color) in enumerate(lines):
            fmt = QTextBlockFormat()
            if color:
                fmt.setBackground(QBrush(QColor(color)))
            if i:
                cur.insertBlock(fmt)
            else:
                cur.setBlockFormat(fmt)
            num = f"{no:>5}  " if no is not None else "       "
            cur.insertText(num + (text or ""))
        cur.endEditBlock()


class GraphDelegate(QStyledItemDelegate):
    """Draws a graph_rows() row stored in GRAPH_ROLE."""

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        row = index.data(GRAPH_ROLE)
        if not row:
            return
        col, top, bottom = row
        r = option.rect
        x = lambda lane: r.left() + LANE_W * lane + LANE_W // 2
        mid = r.top() + r.height() // 2
        painter.save()
        painter.setClipRect(r)
        painter.setRenderHint(QPainter.Antialiasing)
        for segments, y1, y2, color_end in ((top, r.top(), mid, 0), (bottom, mid, r.bottom() + 1, 1)):
            for seg in segments:
                painter.setPen(QPen(QColor(LANE_COLORS[seg[color_end] % len(LANE_COLORS)]), 2))
                painter.drawLine(x(seg[0]), y1, x(seg[1]), y2)
        painter.setPen(QPen(QColor(theme.current.text), 1))
        painter.setBrush(QColor(LANE_COLORS[col % len(LANE_COLORS)]))
        painter.drawEllipse(x(col) - 4, mid - 4, 8, 8)
        painter.restore()


class RefsDelegate(QStyledItemDelegate):
    """Draws the (kind, label) badges stored in REFS_ROLE in front of the item's text."""

    def paint(self, painter, option, index):
        refs = index.data(REFS_ROLE)
        if not refs:
            return super().paint(painter, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""
        opt.widget.style().drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        painter.save()
        painter.setClipRect(opt.rect)
        painter.setRenderHint(QPainter.Antialiasing)
        x, top, height = opt.rect.left() + 3, opt.rect.top() + 1, opt.rect.height() - 2
        for kind, label in refs:
            background, border, color, bold = theme.current.refs[kind]
            font = QFont(opt.font)
            font.setBold(bold)
            box = QRect(x, top, QFontMetrics(font).horizontalAdvance(label) + 10, height)
            painter.setFont(font)
            painter.setPen(QColor(border))
            painter.setBrush(QColor(background))
            painter.drawRoundedRect(box, 3, 3)
            painter.setPen(QColor(color))
            painter.drawText(box, Qt.AlignCenter, label)
            x = box.right() + 5
        selected = opt.state & QStyle.State_Selected
        painter.setFont(opt.font)
        painter.setPen(opt.palette.color(QPalette.HighlightedText if selected else QPalette.Text))
        rest = QRect(x + 2, opt.rect.top(), max(0, opt.rect.right() - x - 2), opt.rect.height())
        painter.drawText(rest, Qt.AlignVCenter | Qt.AlignLeft,
                         QFontMetrics(opt.font).elidedText(text, Qt.ElideRight, rest.width()))
        painter.restore()


class MessageDialog(QDialog):
    def __init__(self, parent, message, warning="", title="Edit Commit Message", accept=QDialogButtonBox.Save):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(700, 400)
        self.editor = QPlainTextEdit(message.rstrip("\n"))
        self.editor.setFont(code_font())
        buttons = QDialogButtonBox(accept | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        if warning:
            label = QLabel(warning)
            label.setWordWrap(True)
            label.setStyleSheet(f"color: {theme.current.yellow};")
            lay.addWidget(label)
        lay.addWidget(self.editor)
        lay.addWidget(buttons)
        self.buttons = buttons

    def add_generate_button(self, repo):
        """A button that replaces the message with one AI_TOOL writes from the staged changes of repo."""
        button = self.buttons.addButton("Generate with AI", QDialogButtonBox.ActionRole)
        if not shutil.which(AI_TOOL):
            button.setEnabled(False)
            button.setToolTip(f"Needs the '{AI_TOOL}' command (Claude Code) on your PATH")
            return
        button.setToolTip("Send the staged diff to Claude and fill in the message it writes (Ctrl+Z to undo)")
        proc = QProcess(self)
        proc.setWorkingDirectory(tempfile.gettempdir())

        def done(code, _status):
            button.setEnabled(True)
            button.setText("Generate with AI")
            out = bytes(proc.readAllStandardOutput()).decode("utf-8", errors="replace").strip()
            err = bytes(proc.readAllStandardError()).decode("utf-8", errors="replace").strip()
            if code or not out:
                QMessageBox.warning(self, "Generate with AI", f"{AI_TOOL} failed:\n{err or out or proc.errorString()}")
                return
            cursor = self.editor.textCursor()  # not setPlainText(): that would drop the undo history
            cursor.select(QTextCursor.Document)
            cursor.insertText(out)

        def generate():
            button.setEnabled(False)
            button.setText("Generating…")
            proc.start(AI_TOOL, AI_ARGS)
            proc.write(ai_input(repo).encode())
            proc.closeWriteChannel()

        def stop(_result):  # the dialog closed while generating
            proc.blockSignals(True)
            proc.kill()
            proc.waitForFinished(1000)

        button.clicked.connect(generate)
        proc.finished.connect(done)
        proc.errorOccurred.connect(lambda _: done(1, None) if proc.state() == QProcess.NotRunning else None)
        self.finished.connect(stop)

    def message(self):
        text = self.editor.toPlainText().strip()
        return text + "\n" if text else ""


class GitPanel(QMainWindow):
    """Log, changed files, diff and stashes of one repository, with the git actions. Follows set_repo()."""

    diff_tool = ""  # command of the settings
    strip = None  # the TaskStrip of the window, which shows the git commands that run
    font_size = 12  # pixels, of everything but the diff and commit messages
    zoomed = Signal(str, int)  # Ctrl + mouse wheel: the setting of the size, and +1 or -1

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.Widget)  # a pane of the app, not a window
        self.repo = None
        self.shown_state = None  # checkout_state() of what the log currently shows
        self.shown_refs = None  # branches and tags, which checkout_state() does not cover
        self.watcher = Background(self)  # polls
        self.loader, self.reader, self.differ = Latest(self), Latest(self), Latest(self)  # log, file list, diff
        self.writer = Background(self)  # one change at a time: the pane is off meanwhile
        self.writing = False
        self.holds = 0  # git commands running, during which the git buttons are off
        self.wanted = None  # selection() to make once the log is read, instead of the present one
        self.wanted_file = None  # (area, path) to select once the file list is read
        self.wanted_row = None  # scroll position of the diff to keep once it is read
        self.commit = None  # dict from parse_log, or None for local changes
        self.drafts = {}  # repo -> message of a commit that was not made

        self.stashes = QTreeWidget()
        self.stashes.setHeaderLabel("Stashes")
        self.stashes.setRootIsDecorated(False)
        self.stashes.setContextMenuPolicy(Qt.CustomContextMenu)
        self.stashes.customContextMenuRequested.connect(self.stash_menu)
        self.log = QTreeWidget()
        self.log.setHeaderLabels(["Graph", "Message", "Author", "Date"])
        self.log.setItemDelegateForColumn(0, GraphDelegate(self.log))
        self.log.setItemDelegateForColumn(1, RefsDelegate(self.log))
        self.log.header().setStretchLastSection(False)
        # not QHeaderView.Stretch, whose right edge can't be dragged: fit_message() fills the width instead
        self.fitting = False
        self.log.header().sectionResized.connect(self.on_column_resized)
        self.log.setColumnWidth(2, 140)
        self.log.setRootIsDecorated(False)
        self.log.setUniformRowHeights(True)
        self.details = QTextBrowser()
        self.files = QTreeWidget()
        self.files.setHeaderLabels(["", "Name", "Path"])
        self.files.setRootIsDecorated(False)
        self.files.setUniformRowHeights(True)
        self.files.header().setStretchLastSection(True)
        self.files.setColumnWidth(0, 36)
        self.files.setColumnWidth(1, 220)
        self.files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.files.setContextMenuPolicy(Qt.CustomContextMenu)
        self.files.customContextMenuRequested.connect(self.files_menu)
        self.diff = DiffView()

        files_box = QWidget()
        files_lay = QVBoxLayout(files_box)
        files_lay.setContentsMargins(0, 0, 0, 0)
        buttons = QHBoxLayout()
        self.index_buttons = []
        style = self.style()
        for title, run, area, icon, fallback in (("Stage", stage, "unstaged", "list-add", QStyle.SP_ArrowDown),
                                                  ("Unstage", unstage, "staged", "list-remove", QStyle.SP_ArrowUp)):
            button = QPushButton(QIcon.fromTheme(icon, style.standardIcon(fallback)), title,
                                 toolTip=f"{title} the selected files")
            button.clicked.connect(lambda _=False, run=run, area=area: self.change_index(run, self.selected(area)))
            buttons.addWidget(button)
            self.index_buttons.append((button, area))
        self.discard_button = QPushButton(QIcon.fromTheme("edit-undo", style.standardIcon(QStyle.SP_DialogDiscardButton)),
                                          "Discard…", toolTip="Throw away the changes of the selected files",
                                          clicked=self.discard_selected)
        buttons.addWidget(self.discard_button)
        self.stash_button = QPushButton(QIcon.fromTheme("document-save-as", style.standardIcon(QStyle.SP_DriveHDIcon)),
                                        "Stash", toolTip="Stash the changes of the selected files, staged and not",
                                        clicked=self.stash_selected)
        buttons.addWidget(self.stash_button)
        buttons.addStretch()
        files_lay.addLayout(buttons)
        files_lay.addWidget(self.files)

        column = QSplitter(Qt.Vertical)
        for widget in (self.details, self.log, files_box, self.diff, self.stashes):
            column.addWidget(widget)
        column.setSizes([60, 260, 240, 390, 80])
        self.setCentralWidget(column)

        # no shortcuts: the keys belong to the terminals
        style = self.style()
        self.pull_action = QAction(QIcon.fromTheme("go-bottom", arrow_icon(down=True)),
                                   "&Pull", self, triggered=self.pull,
                                   toolTip="Pull the selected repository (git pull --ff-only)")
        self.commit_action = QAction(QIcon.fromTheme("document-save", style.standardIcon(QStyle.SP_DialogApplyButton)),
                                     "&Commit…", self, triggered=self.commit_staged,
                                     toolTip="Commit the staged changes")
        self.rebase_action = QAction(QIcon.fromTheme("object-rotate-right", style.standardIcon(QStyle.SP_BrowserReload)),
                                     "Re&base…", self, triggered=self.rebase,
                                     toolTip="Rebase the checked-out branch onto another one")
        self.push_action = QAction(QIcon.fromTheme("go-top", arrow_icon(down=False)),
                                   "P&ush", self, triggered=self.push,
                                   toolTip="Push the checked-out branch")
        self.git_actions = [self.pull_action, self.commit_action, self.rebase_action, self.push_action]
        toolbar = self.addToolBar("Actions")  # repository actions; add more here
        toolbar.setMovable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        toolbar.addActions(self.git_actions)

        self.log.currentItemChanged.connect(self.on_commit)
        self.stashes.currentItemChanged.connect(self.on_commit)
        self.log.itemDoubleClicked.connect(lambda item: self.edit_message(item.data(0, Qt.UserRole)))
        self.log.setContextMenuPolicy(Qt.CustomContextMenu)
        self.log.customContextMenuRequested.connect(self.log_menu)
        self.files.currentItemChanged.connect(self.on_file)
        self.files.itemSelectionChanged.connect(self.update_index_buttons)
        self.update_index_buttons()
        self.apply_font()
        self.files.itemDoubleClicked.connect(self.open_in_difftool)
        QTimer(self, interval=POLL_MS, timeout=self.poll).start()
        # every widget: a list or a text view would take the wheel for itself
        for widget in (self, *self.findChildren(QWidget)):
            widget.installEventFilter(self)

    def fit_message(self):
        """Give the Message column the width the other columns leave."""
        self.fitting = True
        others = sum(self.log.columnWidth(column) for column in (0, 2, 3))
        self.log.setColumnWidth(1, max(MIN_MESSAGE_W, self.log.viewport().width() - others))
        self.fitting = False

    def on_column_resized(self, column, old, new):
        if self.fitting:
            return
        if column == 1:  # its right edge was dragged: Author gives or takes the difference
            self.fitting = True
            self.log.setColumnWidth(2, max(self.log.header().minimumSectionSize(), self.log.columnWidth(2) - new + old))
        self.fit_message()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize and obj is self.log.viewport():
            self.fit_message()
        if event.type() == QEvent.Wheel and event.modifiers() & Qt.ControlModifier:
            turn = event.angleDelta().y()
            if turn:
                diff = obj is self.diff or self.diff.isAncestorOf(obj)
                self.zoomed.emit("diff_font_size" if diff else "git_font_size", 1 if turn > 0 else -1)
            return True
        return super().eventFilter(obj, event)

    def apply_font(self):
        font = QFont(self.font())
        font.setPixelSize(self.font_size)
        self.setFont(font)
        self.log.resizeColumnToContents(3)  # the date

    def restyle(self):
        """Take on the current theme."""
        self.pull_action.setIcon(QIcon.fromTheme("go-bottom", arrow_icon(down=True)))
        self.push_action.setIcon(QIcon.fromTheme("go-top", arrow_icon(down=False)))
        if self.repo:  # the rows and the diff hold their colors
            self.wanted_row = self.diff.left.verticalScrollBar().value()
            self.load_log()

    def set_repo(self, path):
        """Show the checkout at path, or nothing if it is None."""
        if path != self.repo:
            self.repo = path
            self.shown_state = self.shown_refs = None
            self.wanted = self.wanted_file = self.wanted_row = None
            # at once: what another checkout showed must not be there to act on while this one is read
            for tree in (self.log, self.stashes, self.files):
                tree.blockSignals(True)
                tree.clear()
                tree.blockSignals(False)
            self.details.setPlainText("Loading…" if path else "Not a git checkout")
            self.diff.clear()
            self.update_index_buttons()
            self.statusBar().clearMessage()  # what the other checkout's git said
            if path:
                self.load_log()
        self.centralWidget().setEnabled(bool(path) and not self.writing)

    def hold(self, step):
        """Turn the git buttons off (1) or take that back (-1)."""
        self.holds += step
        for action in self.git_actions:
            action.setEnabled(not self.holds)

    def task(self, work, then):
        """Run work, which changes or checks the repository, without blocking the window; the pane is off meanwhile.
        then(result, error) afterwards."""
        def job():
            try:
                return work(), None
            except Exception as e:  # or the pane would stay off
                return None, e

        def done(answer):
            self.writing = False
            self.hold(-1)
            self.centralWidget().setEnabled(bool(self.repo))
            then(*answer)

        self.writing = True
        self.hold(1)
        self.centralWidget().setEnabled(False)
        self.writer.run(job, done)

    def run_git(self, title, repo, args, then=None, stdin=None):
        """Run git in repo without blocking the window; the git buttons are off meanwhile. then(code, output) takes
        over reporting the result; by default a failure opens a warning."""
        proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("GIT_TERMINAL_PROMPT", "0")  # fail instead of waiting for a password nobody can type
        env.insert("GIT_EDITOR", "true")
        env.insert("LC_ALL", "C.UTF-8")  # push() reads git's messages
        proc.setProcessEnvironment(env)
        proc.setProcessChannelMode(QProcess.MergedChannels)

        def done(code, _status):
            self.hold(-1)
            if self.strip:
                self.strip.stop(task, not code)
            out = bytes(proc.readAll()).decode("utf-8", errors="replace").strip()
            proc.deleteLater()
            if self.repo == repo:
                self.load_log()
            if not code:
                self.statusBar().showMessage(f"{os.path.basename(repo)}: {out.splitlines()[-1] if out else 'done'}")
            if then:
                then(code, out)
            elif code:
                QMessageBox.warning(self, title, f"git {args[0]} failed in {repo}:\n{out}")

        proc.finished.connect(done)
        proc.errorOccurred.connect(lambda _: done(1, None) if proc.state() == QProcess.NotRunning else None)
        self.hold(1)
        self.statusBar().clearMessage()  # what the last command said
        task = self.strip and self.strip.start(title, os.path.basename(repo))
        proc.start("git", ["-C", repo, *args])
        if stdin is not None:
            proc.write(stdin.encode())
        proc.closeWriteChannel()

    def pull(self):
        if self.repo:
            self.run_git("Pull", self.repo, ["pull", "--ff-only"])

    def commit_staged(self):
        repo = self.repo
        if not repo:
            return
        def anything():
            status = git_run(repo, "status", "--porcelain=v1", "-z")
            return split_status(parse_name_status(status, porcelain=True))[0] or in_progress(repo, "MERGE_HEAD")

        def checked(found, error):
            if error:
                QMessageBox.warning(self, "Commit", str(error))
            elif repo == self.repo:  # not if the pane moved to another checkout meanwhile
                self.ask_commit(repo, found)

        self.task(anything, checked)

    def ask_commit(self, repo, staged):
        if not staged:
            QMessageBox.information(self, "Commit", "Nothing is staged. Stage the files to commit first.")
            return
        dialog = MessageDialog(self, self.drafts.get(repo, ""), title="Commit", accept=QDialogButtonBox.Ok)
        dialog.add_generate_button(repo)
        accepted = dialog.exec() == QDialog.Accepted
        message = self.drafts[repo] = dialog.message()
        if not accepted or not message:
            return

        def then(code, out):
            if code:
                QMessageBox.warning(self, "Commit", f"git commit failed in {repo}:\n{out}")
            else:
                self.drafts.pop(repo, None)

        self.run_git("Commit", repo, ["commit", "-F", "-"], then, stdin=message)

    def rebase(self):
        repo = self.repo
        if not repo:
            return
        if rebasing(repo):
            self.offer_abort(repo, "A rebase is already in progress.")
            return
        refs = rebase_targets(repo)
        if not refs:
            QMessageBox.information(self, "Rebase", "There is no other branch to rebase onto.")
            return
        names = [r.removeprefix("refs/heads/").removeprefix("refs/remotes/") for r in refs]
        name, ok = QInputDialog.getItem(self, "Rebase", "Rebase the checked-out branch onto:", names, 0, False)
        if not ok:
            return
        ref = refs[names.index(name)]

        def rebased(code, out):
            if not code:
                return
            if rebasing(repo):
                self.offer_abort(repo, f"The rebase stopped:\n{out}")
            else:
                QMessageBox.warning(self, "Rebase", f"git rebase failed in {repo}:\n{out}")

        def start():
            self.run_git("Rebase", repo, ["rebase", ref], rebased)

        def fetched(code, out):
            if code:
                QMessageBox.warning(self, "Rebase", f"git fetch failed in {repo}:\n{out}")
            else:
                start()

        if ref.startswith("refs/remotes/"):  # rebase onto what the remote has now
            self.run_git("Fetch", repo, ["fetch", ref.split("/")[2]], fetched)
        else:
            start()

    def offer_abort(self, repo, text):
        question = f"{text}\n\nAbort the rebase? Choose No to resolve it in a terminal."
        if QMessageBox.question(self, "Rebase", question) == QMessageBox.Yes:
            self.run_git("Abort rebase", repo, ["rebase", "--abort"])

    def push(self):
        repo = self.repo
        if not repo:
            return
        args = push_args(repo)

        def then(code, out):
            if not code:
                return
            branch = git(repo, "symbolic-ref", "-q", "HEAD").strip()
            default = (default_remote_branch(repo) or "").removeprefix("refs/remotes/origin/")
            if "(non-fast-forward)" not in out:
                QMessageBox.warning(self, "Push", f"git push failed in {repo}:\n{out}")
                return
            shared = (f"{default} is the default branch: everyone who works from it gets the rewritten history."
                      "\n\n" if branch == f"refs/heads/{default}" else "")
            box = QMessageBox(QMessageBox.Warning, "Push",
                              "The remote branch has commits that yours does not, as after a rebase or an edited "
                              f"message.\n\n{shared}Force push to replace them?\n\n{out}", QMessageBox.Cancel, self)
            confirm = box.addButton("Force Push", QMessageBox.DestructiveRole)
            box.setDefaultButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() is confirm:
                # git still refuses if the remote has commits this branch never had
                self.run_git("Force push", repo, [args[0], "--force-with-lease", "--force-if-includes", *args[1:]])

        self.run_git("Push", repo, args, then)

    def poll(self):
        repo, shown = self.repo, (self.shown_state, self.shown_refs)
        if not repo or self.window().isMinimized():  # nobody sees it; restoring the window polls at once
            return
        # a reload asked for during another replaces it: a git slower than the poll would then never be shown
        if self.writing or self.loader.busy:
            return

        def check(state):
            # not if the pane moved to another checkout or was reloaded meanwhile: the answer is about the old view
            if repo == self.repo and shown == (self.shown_state, self.shown_refs) and state != shown:
                self.load_log()

        self.watcher.run(lambda: log_state(repo), check)

    def load_log(self, select=None):
        """Read the log again and show it, keeping the selection unless select, a selection(), says otherwise."""
        repo = self.repo
        if not repo:
            return
        self.wanted = select or self.wanted

        def read():
            state = log_state(repo)
            # The checked-out branch plus the remote branch it tracks, if any.
            upstream = git(repo, "rev-parse", "--symbolic-full-name", "@{upstream}").split()
            log = git(repo, "log", "--date-order", "--decorate=full", f"-n{LOG_LIMIT}", LOG_DATE,
                      "--format=" + LOG_FORMAT, "HEAD", *upstream)
            return state, parse_log(log), stashes(repo)

        def show(found):
            if repo == self.repo:
                self.show_log(*found)

        self.loader.run(read, show)

    def show_log(self, state, commits, stashed):
        keep, self.wanted = self.wanted or self.selection(), None
        # quietly: the files and the diff stay until those of the new selection are read, so they do not flicker
        for tree in (self.log, self.stashes):
            tree.blockSignals(True)
            tree.clear()
        self.shown_state, self.shown_refs = state
        status = parse_name_status(self.shown_state[0], porcelain=True)
        if status:
            item = QTreeWidgetItem(["", f"● Local changes ({len(status)} files)", "", ""])
            item.setData(0, Qt.UserRole, None)
            font = item.font(1)
            font.setBold(True)
            item.setFont(1, font)
            self.log.addTopLevelItem(item)
        rows = graph_rows(commits)
        for c, row in zip(commits, rows):
            item = QTreeWidgetItem(["", c["subject"], c["author"], c["date"]])
            item.setData(0, Qt.UserRole, c)
            item.setData(1, REFS_ROLE, parse_refs(c["refs"]))
            item.setData(0, GRAPH_ROLE, row)
            self.log.addTopLevelItem(item)
        lanes = max((max(max(s) for s in top + bottom) + 1 for _, top, bottom in rows if top + bottom), default=1)
        self.log.setColumnWidth(0, min(lanes, 30) * LANE_W + 6)
        self.log.resizeColumnToContents(3)
        for i, c in enumerate(stashed):
            item = QTreeWidgetItem([c["subject"]])
            item.setData(0, Qt.UserRole, c)
            item.setToolTip(0, f"stash@{{{i}}}  {c['date']}\n{c['subject']}")
            self.stashes.addTopLevelItem(item)
        for tree in (self.log, self.stashes):
            tree.blockSignals(False)
        if not self.restore_selection(keep):
            self.files.clear()
            self.details.clear()
            self.diff.clear()
            self.update_index_buttons()

    def selection(self):
        """(sha, or None for local changes; (area, path) of the current file or None), or None when no commit or
        stash is selected."""
        item, file = self.log.currentItem() or self.stashes.currentItem(), self.files.currentItem()
        if not item:
            return None
        commit = item.data(0, Qt.UserRole)
        data = file.data(0, Qt.UserRole) if file else None
        return commit["sha"] if commit else None, (data[3], data[1]) if data else self.wanted_file

    def restore_selection(self, keep):
        """Select the kept commit or stash and file again; fall back to the top row and first file. False if there is
        nothing to select."""
        items = [tree.topLevelItem(i) for tree in (self.log, self.stashes) for i in range(tree.topLevelItemCount())]
        if not items:
            return False
        shas = [(c["sha"] if c else None) for c in (it.data(0, Qt.UserRole) for it in items)]
        item = items[shas.index(keep[0])] if keep and keep[0] in shas else items[0]
        item.treeWidget().setCurrentItem(item)
        self.wanted_file = keep and keep[1]  # after on_commit(), which forgets it
        return True

    def log_menu(self, pos):
        item = self.log.itemAt(pos)
        commit = item and item.data(0, Qt.UserRole)
        if not commit:
            return
        reason = edit_check(self.repo, commit["sha"])
        menu = QMenu(self)
        action = menu.addAction("Edit Message…" if reason is None else f"Edit Message… ({reason})")
        action.setEnabled(reason is None)
        action.triggered.connect(lambda: self.edit_message(commit))
        menu.exec(self.log.viewport().mapToGlobal(pos))

    def stash_menu(self, pos):
        item = self.stashes.itemAt(pos)
        if not item:
            return
        sha, title = item.data(0, Qt.UserRole)["sha"], item.text(0)
        menu = QMenu(self)
        menu.addAction("Apply").triggered.connect(lambda: self.change_index(stash_apply, sha))
        menu.addAction("Drop…").triggered.connect(lambda: self.drop_stash(sha, title))
        menu.exec(self.stashes.viewport().mapToGlobal(pos))

    def drop_stash(self, sha, title):
        if QMessageBox.question(self, "Drop Stash", f"Drop this stash? Its changes will be lost.\n\n{title}") \
                == QMessageBox.Yes:
            self.change_index(stash_drop, sha)

    def edit_message(self, commit):
        """commit: a parse_log() dict, not the log item: the auto-refresh may replace items while a menu or the
        dialog is open."""
        if not commit:
            return
        sha = commit["sha"]
        reason = edit_check(self.repo, sha)
        if reason:
            QMessageBox.information(self, "Edit Message", f"The message of {sha[:10]} can't be edited: {reason}.")
            return
        upstream = git(self.repo, "rev-parse", "--abbrev-ref", "@{upstream}").strip()
        warning = (f"This commit is already pushed to {upstream}. After saving, the branch has to be force-pushed."
                   if upstream and is_ancestor(self.repo, sha, "@{upstream}") else "")
        old = commit_message(self.repo, sha)
        dialog = MessageDialog(self, old, warning)
        if dialog.exec() != QDialog.Accepted or dialog.message() in ("", old):
            return
        repo, message, kept = self.repo, dialog.message(), self.selection()

        def reworded(new_sha, error):
            if error:
                QMessageBox.warning(self, "Edit Message", f"Could not change the message:\n{error}")
                return
            if repo == self.repo:
                self.load_log(select=(new_sha, kept and kept[1]))
            self.statusBar().showMessage(f"Reworded {sha[:10]} → {new_sha[:10]}")

        self.task(lambda: reword(repo, sha, message), reworded)

    def on_commit(self, item):
        self.wanted_file = None
        if not item:
            self.files.clear()
            self.diff.clear()
            return
        (self.stashes if item.treeWidget() is self.log else self.log).setCurrentItem(None)  # one selection in all
        commit = self.commit = item.data(0, Qt.UserRole)
        repo = self.repo
        self.update_index_buttons()  # the files still listed are those of the selection before

        def read():
            if commit is None:
                status = git(repo, "--no-optional-locks", "status", "--porcelain=v1", "-z", "-uall")
                staged, unstaged = split_status(parse_name_status(status, porcelain=True))
                return f"Uncommitted changes\n{repo}", [(f"Staged ({len(staged)})", "staged", staged),
                                                        (f"Not staged ({len(unstaged)})", "unstaged", unstaged)]
            sha = commit["sha"]
            text = git(repo, "show", "-s", "--date=format:%Y-%m-%d %H:%M",
                       "--format=Commit %H%nAuthor: %an <%ae>%nDate:   %ad%nRefs:   %D%n%n%B", sha)
            names = git(repo, "diff-tree", "-r", "-M", "--name-status", "-z", "--no-commit-id", commit["parent"], sha)
            return text, [(None, None, parse_name_status(names))]

        def show(found):
            if repo == self.repo and commit is self.commit:  # not if something else was selected meanwhile
                self.show_files(*found)

        self.reader.run(read, show)

    def show_files(self, details, sections):
        """sections: [(title or None, area, files)]"""
        wanted, self.wanted_file = self.wanted_file, None
        self.details.setPlainText(details)
        self.files.clear()
        self.diff.clear()
        for title, area, files in sections:
            if files:
                if title:
                    self.add_section(title)
                self.add_files(files, area)
        items = [self.files.topLevelItem(i) for i in range(self.files.topLevelItemCount())]
        items = [(it, data) for it in items if (data := it.data(0, Qt.UserRole))]
        if items:
            same = (it for it, data in items if wanted and (data[3], data[1]) == wanted)
            self.files.setCurrentItem(next(same, items[0][0]))
        self.update_index_buttons()

    def add_section(self, title):
        it = QTreeWidgetItem([title])
        it.setFlags(Qt.NoItemFlags)
        for col in range(3):
            font = it.font(col)
            font.setBold(True)
            it.setFont(col, font)
            it.setForeground(col, QColor(theme.current.text))
            it.setBackground(col, QColor(theme.current.raised))
        self.files.addTopLevelItem(it)
        it.setFirstColumnSpanned(True)

    def add_files(self, files, area):
        """area: "staged" / "unstaged" for local changes, None for a commit's files."""
        for status, path, old in files:
            folder, name = os.path.split(path)
            it = QTreeWidgetItem([status, name, f"{folder}  ← {old}" if old else folder])
            it.setData(0, Qt.UserRole, (status, path, old, area))
            for col in range(3):
                it.setForeground(col, QColor(getattr(theme.current, STATUS_COLORS.get(status, "text"))))
                if status == "U":
                    font = it.font(col)
                    font.setBold(True)
                    it.setFont(col, font)
            self.files.addTopLevelItem(it)

    def files_menu(self, pos):
        if self.commit is not None or not self.files.itemAt(pos):
            return
        menu = QMenu(self)
        for title, run, area in (("Stage", stage, "unstaged"), ("Unstage", unstage, "staged")):
            files = self.selected(area)
            action = menu.addAction(title)
            action.setEnabled(bool(files))
            action.triggered.connect(lambda _=False, run=run, files=files: self.change_index(run, files))
        menu.addSeparator()
        for title, run in (("Discard…", self.discard_selected), ("Stash", self.stash_selected)):
            action = menu.addAction(title)
            action.setEnabled(bool(self.selected("staged") or self.selected("unstaged")))
            action.triggered.connect(run)
        menu.exec(self.files.viewport().mapToGlobal(pos))

    def selected(self, area):
        """(status, path, old) of the selected files in the "staged" / "unstaged" section."""
        data = [it.data(0, Qt.UserRole) for it in self.files.selectedItems()]
        return [d[:3] for d in data if d and d[3] == area]

    def update_index_buttons(self):
        for button, area in self.index_buttons:
            button.setEnabled(self.commit is None and bool(self.selected(area)))
        for button in (self.discard_button, self.stash_button):
            button.setEnabled(self.commit is None and bool(self.selected("staged") or self.selected("unstaged")))

    def discard_selected(self):
        staged, unstaged = self.selected("staged"), self.selected("unstaged")
        paths = sorted({path for _, path, _ in staged + unstaged})
        if not paths:
            return
        listing = "\n".join(paths[:15]) + (f"\n… and {len(paths) - 15} more" if len(paths) > 15 else "")
        note = "\n\nStaged files go back to HEAD, including any not staged edits in them." if staged else ""
        if any(status == "??" for status, _, _ in unstaged):
            note += "\n\nUntracked files are deleted."
        box = QMessageBox(QMessageBox.Warning, "Discard Changes",
                          f"Discard the changes in {len(paths)} file(s)? This cannot be undone.\n\n{listing}{note}",
                          QMessageBox.Cancel, self)
        confirm = box.addButton("Discard", QMessageBox.DestructiveRole)
        box.setDefaultButton(QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() is confirm:
            self.change_index(lambda repo, _: discard(repo, staged, unstaged), None)

    def stash_selected(self):
        files = self.selected("staged") + self.selected("unstaged")
        if files:
            self.change_index(stash_push, files)

    def change_index(self, run, what):
        repo = self.repo

        def done(_result, error):
            if error:
                QMessageBox.warning(self, "Git", str(error))
            if repo == self.repo:
                self.load_log()

        self.task(lambda: run(repo, what), done)

    def open_in_difftool(self, item, column=0):
        if not item.data(0, Qt.UserRole):
            return
        status, path, old, area = item.data(0, Qt.UserRole)
        tool = diff_tool(self.repo, self.diff_tool)
        if not tool:
            what = f"Cannot run the diff tool: {self.diff_tool}" if self.diff_tool else "No diff tool found."
            install = {"win32": "winget install Meld.Meld", "darwin": "brew install --cask meld"}.get(
                sys.platform, "sudo apt install meld (or your package manager)")
            QMessageBox.warning(self, "Diff Tool", f"{what}\n\nInstall Meld with:\n{install}\n\n"
                                                   "Or choose another tool in Settings, or set git's diff.tool.")
            return
        argv = difftool_command(tool, self.commit, area, status, path, old)
        proc = QProcess()
        proc.setProgram(argv[0])
        proc.setArguments(argv[1:])
        proc.setWorkingDirectory(self.repo)
        # Meld is single-instance over D-Bus: one crash leaves an orphaned diff worker holding its bus name, and every
        # later meld hangs on it. Without a session bus each diff runs in its own process.
        env = QProcessEnvironment.systemEnvironment()
        env.insert("DBUS_SESSION_BUS_ADDRESS", "disabled:")
        proc.setProcessEnvironment(env)
        if not proc.startDetached():
            self.statusBar().showMessage(f"Could not start {argv[0]}")

    def on_file(self, item):
        if not item or not item.data(0, Qt.UserRole):
            return
        data = item.data(0, Qt.UserRole)
        status, path, old, area = data
        paths = ["--", old, path] if old else ["--", path]
        full = "--unified=1000000"
        repo = self.repo
        if status == "??":
            args = ["diff", "--no-index", full, "--", "/dev/null", path]
        else:
            args = ["diff", "-M", full, *diff_revs(self.commit, area), *paths]

        def show(text):
            current = self.files.currentItem()
            if repo != self.repo or not current or current.data(0, Qt.UserRole) != data:
                return
            self.diff.show_diff(f"{old} → {path}" if old else path, text)
            if self.wanted_row is not None:
                self.diff.left.verticalScrollBar().setValue(self.wanted_row)
                self.wanted_row = None

        self.differ.run(lambda: git(repo, *args), show)
