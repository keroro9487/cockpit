#!/usr/bin/env python3
"""Lightweight git history viewer: repos + worktrees, log, commit details, changed files, side-by-side diff."""
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile

from PySide6.QtCore import QProcess, QProcessEnvironment, QRect, QSettings, Qt, QTimer
from PySide6.QtGui import (QAction, QBrush, QColor, QFont, QFontMetrics, QIcon, QKeySequence, QPainter, QPalette, QPen,
                           QTextBlockFormat, QTextCursor)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
                               QSplitter, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTextBrowser, QToolButton, QTreeWidget,
                               QTreeWidgetItem,
                               QVBoxLayout, QWidget)

LOG_LIMIT = 500
POLL_MS = 2000
DIFF_TOOL = "meld"
AI_TOOL = "claude"
# No tools, hooks or settings: the diff is untrusted input
AI_ARGS = ["-p", "--model", "haiku", "--safe-mode", "--tools", "", "--no-session-persistence", "--system-prompt",
           "Write a git commit message for the staged diff on stdin: a subject line of at most 72 characters, then, "
           "only if the change needs explaining, a blank line and a short body wrapped at 72 characters. Follow the "
           "style of the recent commit subjects. Reply with the message only, without quotes or code fences."]
AI_DIFF_LIMIT = 100_000  # characters
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
COLORS = {"del": "#ffd7d7", "add": "#d7f5d7", "pad": "#ececec", "gap": "#dde6f0"}
MARK_COLORS = {"del": "#d9534f", "add": "#3fa34d", "chg": "#e0a030"}
LANE_W = 14
LANE_COLORS = ["#c0392b", "#2471a3", "#229954", "#d68910", "#7d3c98", "#17a589", "#ba4a00", "#2e4053"]
LOG_FORMAT = "%H%x1f%P%x1f%an%x1f%ad%x1f%D%x1f%s%x1e"
LOG_DATE = "--date=format:%Y-%m-%d %H:%M"
GRAPH_ROLE = Qt.UserRole + 1
REFS_ROLE = Qt.UserRole + 2
REF_STYLES = {  # kind: background, border, text, bold
    "head": ("#c0392b", "#922b21", "#ffffff", True),
    "local": ("#d5f5e3", "#27ae60", "#145a32", False),
    "remote": ("#d6eaf8", "#2e86c1", "#1b4f72", False),
    "tag": ("#fcf3cf", "#b7950b", "#7d6608", False),
}
STATUS_COLORS = {"M": "#b9770e", "T": "#b9770e", "A": "#1e8449", "D": "#c0392b", "R": "#7d3c98", "C": "#7d3c98",
                 "??": "#808b96", "U": "#c0392b"}


def git(repo, *args):
    """Run git in repo and return stdout; '' on failure (git diff --no-index exits 1 on difference)."""
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    if r.returncode not in (0, 1):
        return ""
    return r.stdout.decode("utf-8", errors="replace")


def git_run(repo, *args, stdin=None, env=None):
    """Run git and return stdout; raise RuntimeError with git's message on failure."""
    r = subprocess.run(["git", "-C", repo, *args], input=stdin, capture_output=True, env={**os.environ, **(env or {})})
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).decode("utf-8", errors="replace").strip() or f"git {args[0]} failed")
    return r.stdout.decode("utf-8", errors="replace")


def is_ancestor(repo, commit, of):
    return subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", commit, of],
                          capture_output=True).returncode == 0


# ---------------------------------------------------------------- data

def main_checkout(path):
    """Main checkout of the repo that path is in (path may be a worktree or a subfolder); None if not in one."""
    first = git(path, "worktree", "list", "--porcelain").partition("\n")[0]
    return first[len("worktree "):] if first.startswith("worktree ") else None


def find_checkouts(folder, depth=3):
    """Checkouts (repos or worktrees) at or under folder, at most depth levels down; never looks inside one."""
    if os.path.exists(os.path.join(folder, ".git")):
        return [folder]
    if depth == 0:
        return []
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name)
    except OSError:
        return []
    return [c for e in entries if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")
            for c in find_checkouts(e.path, depth - 1)]


def repos_under(folder):
    """The repo folder is in, or else every repo found under it (worktrees mapped to their main checkout)."""
    repo = main_checkout(folder)
    if repo:
        return [repo]
    return sorted({main_checkout(c) for c in find_checkouts(folder)} - {None})


def worktrees(repo):
    result, path, label = [], None, None
    for line in git(repo, "worktree", "list", "--porcelain").splitlines() + [""]:
        if line.startswith("worktree "):
            path = line[len("worktree "):]
            label = os.path.basename(path)
        elif line.startswith("branch "):
            label = line[len("branch "):].removeprefix("refs/heads/")
        elif line == "detached":
            label += " (detached)"
        elif not line and path:
            if os.path.isdir(path):
                result.append((path, label))
            path = None
    return result


def parse_log(text):
    commits = []
    for rec in text.split("\x1e"):
        rec = rec.strip("\n")
        if rec:
            sha, parents, author, date, refs, subject = rec.split("\x1f", 5)
            commits.append({"sha": sha, "parent": parents.split()[0] if parents else EMPTY_TREE,
                            "parents": parents.split(),
                            "author": author, "date": date, "refs": refs, "subject": subject})
    return commits


def parse_refs(decoration):
    """Split a `git log --decorate=full` %D into [(kind, label)], kind in head/local/remote/tag."""
    refs = []
    for ref in filter(None, decoration.split(", ")):
        if ref == "HEAD":
            refs.append(("head", "HEAD"))
        elif ref.startswith("HEAD -> "):
            refs.append(("head", "HEAD → " + ref[len("HEAD -> "):].removeprefix("refs/heads/")))
        elif ref.startswith("tag: "):
            refs.append(("tag", ref[len("tag: "):].removeprefix("refs/tags/")))
        elif ref.startswith("refs/remotes/"):
            refs.append(("remote", ref.removeprefix("refs/remotes/")))
        else:
            refs.append(("local", ref.removeprefix("refs/heads/")))
    return refs


def graph_rows(commits):
    """Lay out commits (newest first, each with sha and parents) in lanes. Per commit: (lane, top, bottom), where
    top segments run from (lane, row top) to (lane, row middle) and bottom ones from the middle to the row bottom,
    each as (from_lane, to_lane)."""
    lanes, rows = [], []
    for c in commits:
        sha = c["sha"]
        col = lanes.index(sha) if sha in lanes else _free_lane(lanes)
        top = [(j, col if v == sha else j) for j, v in enumerate(lanes) if v is not None]
        lanes = [None if v == sha else v for v in lanes]
        bottom = [(j, j) for j, v in enumerate(lanes) if v is not None]
        for k, parent in enumerate(c["parents"]):
            if k == 0:
                to = col
            elif parent in lanes:
                to = lanes.index(parent)
            else:
                to = _free_lane(lanes)
            lanes[to] = parent
            bottom.append((col, to))
        while lanes and lanes[-1] is None:
            lanes.pop()
        rows.append((col, top, sorted(bottom)))
    return rows


def _free_lane(lanes):
    if None not in lanes:
        lanes.append(None)
    return lanes.index(None)


def parse_name_status(text, porcelain=False):
    """Parse NUL-separated `git diff-tree --name-status -z` or `git status --porcelain -z` into
    [(status, path, old_path)]."""
    parts = text.split("\0")
    files, i = [], 0
    while i < len(parts):
        if not parts[i]:
            i += 1
            continue
        if porcelain:  # status is git's two-letter XY: index, then working tree
            status, path = parts[i][:2], parts[i][3:]
            i += 1
            old = None
            if "R" in status or "C" in status:
                old, i = parts[i], i + 1
        else:
            status, i = parts[i], i + 1
            old = None
            if status[0] in "RC":
                old, i = parts[i], i + 1
            path, i = parts[i], i + 1
            status = status[0]
        files.append((status, path, old))
    return files


def checkout_state(repo):
    """Changes whenever the log view of repo would: the working tree status, the size and mtime of each changed
    file (so a further edit of an already modified file counts), HEAD, its upstream and the newest stash."""
    status = git(repo, "status", "--porcelain=v1", "-z", "-uall")
    stats = []
    for _, path, _ in parse_name_status(status, porcelain=True):
        try:
            st = os.stat(os.path.join(repo, path))
            stats.append((st.st_mtime_ns, st.st_size))
        except OSError:
            stats.append(None)
    return (status, tuple(stats), git(repo, "rev-parse", "HEAD"), git(repo, "rev-parse", "@{upstream}"),
            git(repo, "rev-parse", "-q", "--verify", "refs/stash"))


def default_remote_branch(repo):
    """origin's default branch (origin/HEAD, else origin/main or origin/master) as a full ref, or None."""
    ref = git(repo, "symbolic-ref", "-q", "refs/remotes/origin/HEAD").strip()
    if ref:
        return ref
    for ref in ("refs/remotes/origin/main", "refs/remotes/origin/master"):
        if git(repo, "rev-parse", "-q", "--verify", ref).strip():
            return ref
    return None


def edit_check(repo, sha):
    """None if the message of commit sha may be edited, else the reason it may not."""
    if not is_ancestor(repo, sha, "HEAD"):
        return "it is not on the checked-out branch"
    base = default_remote_branch(repo)
    if base and is_ancestor(repo, sha, base):
        return f"it is already merged into {base.removeprefix('refs/remotes/')}"
    return None


def commit_message(repo, sha):
    return git_run(repo, "cat-file", "commit", sha).partition("\n\n")[2]


def reword(repo, sha, message):
    """Give commit sha a new message and return its new id. The commits after it on HEAD's branch are recreated
    with the same trees, authors and author dates, then the branch (or a detached HEAD) moves to them in one
    update-ref. The index and working tree are not touched: every tree stays the same."""
    head = git_run(repo, "rev-parse", "HEAD").strip()
    ref = git(repo, "symbolic-ref", "-q", "HEAD").strip() or "HEAD"
    sign = ["-S"] if git(repo, "config", "--bool", "commit.gpgsign").strip() == "true" else []
    chain = [git_run(repo, "rev-list", "--parents", "-n1", sha).split()]
    chain += [line.split() for line in git_run(repo, "rev-list", "--reverse", "--topo-order", "--ancestry-path",
                                               "--parents", f"{sha}..HEAD").splitlines()]
    new = {}
    for commit, *parents in chain:
        headers, _, old_message = git_run(repo, "cat-file", "commit", commit).partition("\n\n")
        tree = re.search(r"^tree (\S+)$", headers, re.M).group(1)
        name, email, date = re.search(r"^author (.*) <(.*)> (\S+ \S+)$", headers, re.M).groups()
        parent_args = [arg for p in parents for arg in ("-p", new.get(p, p))]
        new[commit] = git_run(repo, "commit-tree", tree, *parent_args, *sign, "-F", "-",
                              stdin=(message if commit == sha else old_message).encode(),
                              env={"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email,
                                   "GIT_AUTHOR_DATE": date}).strip()
    git_run(repo, "update-ref", "-m", f"git_ui: reword {sha[:10]}", ref, new[head], head)
    return new[sha]


def split_status(entries):
    """Split porcelain (XY, path, old) entries like `git status` does into staged and not staged lists of
    (status, path, old). A file with both kinds of change is in both; conflicts count as not staged."""
    staged, unstaged = [], []
    for xy, path, old in entries:
        if "U" in xy or xy in ("AA", "DD"):
            unstaged.append(("U", path, None))
        elif xy == "??":
            unstaged.append(("??", path, None))
        else:
            if xy[0] != " ":
                staged.append((xy[0], path, old))
            if xy[1] != " ":
                unstaged.append((xy[1], path, None))
    return staged, unstaged


def stage(repo, files):
    """git add the (status, path, old) entries of the not staged list."""
    git_run(repo, "add", "--", *[path for _, path, _ in files])


def unstage(repo, files):
    """Take the (status, path, old) entries of the staged list out of the index; a newly added file becomes
    untracked again. For a staged rename both paths are restored."""
    git_run(repo, "restore", "--staged", "--", *[p for _, path, old in files for p in (path, old) if p])


def discard(repo, staged, unstaged):
    """Throw away the changes of the (status, path, old) entries. A not staged file goes back to what is staged, or is
    deleted if untracked. A staged file goes back to HEAD, losing its not staged edits too."""
    restore = [p for _, path, old in staged for p in (path, old) if p]
    untracked = [path for status, path, _ in unstaged if status == "??" and path not in restore]
    edited = [path for status, path, _ in unstaged if status != "??" and path not in restore]
    # --literal-pathspecs: a file named like a glob must not take other files with it
    if edited:
        git_run(repo, "--literal-pathspecs", "restore", "--", *edited)
    if restore:
        git_run(repo, "--literal-pathspecs", "restore", "--source=HEAD", "--staged", "--worktree", "--", *restore)
    if untracked:
        git_run(repo, "--literal-pathspecs", "clean", "-f", "-d", "-q", "--", *untracked)


def stashes(repo):
    """The stashes of repo, newest first, as parse_log() dicts: "parent" is the commit the stash was made on. The
    one at index i is stash@{i}."""
    return parse_log(git(repo, "stash", "list", LOG_DATE, "--format=" + LOG_FORMAT))


def stash_apply(repo, sha):
    git_run(repo, "stash", "apply", sha)  # not -q: a conflict is only reported on stdout


def stash_drop(repo, sha):
    """Drop the stash that is commit sha. Looked up by id: the stash@{i} numbers shift as stashes come and go."""
    shas = [c["sha"] for c in stashes(repo)]
    if sha not in shas:
        raise RuntimeError("That stash no longer exists.")
    git_run(repo, "stash", "drop", "-q", f"stash@{{{shas.index(sha)}}}")


def in_progress(repo, marker):
    """True if the git dir of repo has marker, e.g. MERGE_HEAD or rebase-merge."""
    return os.path.exists(os.path.join(repo, git(repo, "rev-parse", "--git-path", marker).strip()))


def rebasing(repo):
    return in_progress(repo, "rebase-merge") or in_progress(repo, "rebase-apply")


def push_args(repo):
    """Arguments for pushing the checked-out branch. Without an upstream of its own name (none, or a new branch
    still tracking origin/main) it goes to origin under its own name, which becomes its upstream."""
    branch = git(repo, "symbolic-ref", "-q", "--short", "HEAD").strip()
    merge = git(repo, "config", f"branch.{branch}.merge").strip() if branch else ""
    return ["push"] if merge == f"refs/heads/{branch}" else ["push", "-u", "origin", "HEAD"]


def rebase_targets(repo):
    """Branches the checked-out branch can be rebased onto, as full refs, origin's default branch first."""
    head = git(repo, "symbolic-ref", "-q", "HEAD").strip()
    refs = [r for r in git(repo, "for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes").splitlines()
            if r != head and not r.endswith("/HEAD")]
    default = default_remote_branch(repo)
    return sorted(refs, key=lambda r: r != default)


def ai_input(repo):
    """What AI_TOOL gets to write a commit message from."""
    staged = ["diff", "--cached", "--no-ext-diff", "--no-textconv"]
    diff = git(repo, *staged)
    if len(diff) > AI_DIFF_LIMIT:
        diff = diff[:AI_DIFF_LIMIT] + "\n[diff cut off]"
    return (f"Recent commit subjects:\n{git(repo, 'log', '-n10', '--format=%s')}\n"
            f"Files:\n{git(repo, *staged, '--stat')}\nDiff:\n{diff}")


def diff_revs(commit, area):
    """git diff arguments for one file list: a commit vs its parent, or for local changes HEAD vs index
    (area "staged") or index vs working tree (area "unstaged")."""
    if commit is not None:
        return [commit["parent"], commit["sha"]]
    return ["--cached"] if area == "staged" else []


def difftool_command(commit, area, status, path, old):
    """argv that opens one file's change in DIFF_TOOL. git difftool skips untracked files, so those open in the
    tool directly."""
    if status == "??":
        return [DIFF_TOOL, path]
    return ["git", "difftool", "-y", f"--tool={DIFF_TOOL}", "-M", *diff_revs(commit, area), "--",
            *([old] if old else []), path]


def side_by_side(diff_text):
    """Turn a unified diff into rows (left_no, left_text, right_no, right_text, kind),
    kind in same/chg/del/add/gap. Missing side is None."""
    rows, dels, adds = [], [], []
    ln = rn = 0
    in_hunk = False

    def flush():
        for k in range(max(len(dels), len(adds))):
            l = dels[k] if k < len(dels) else (None, None)
            r = adds[k] if k < len(adds) else (None, None)
            kind = "chg" if l[0] is not None and r[0] is not None else ("del" if l[0] is not None else "add")
            rows.append((l[0], l[1], r[0], r[1], kind))
        dels.clear()
        adds.clear()

    for line in diff_text.split("\n"):
        if line.startswith("@@"):
            flush()
            old, new = line.split(" ")[1:3]
            ln, rn = int(old[1:].split(",")[0]), int(new[1:].split(",")[0])
            if rows:
                rows.append((None, "⋯", None, "⋯", "gap"))
            in_hunk = True
        elif not in_hunk or line.startswith("\\"):
            continue
        elif line.startswith("-"):
            dels.append((ln, line[1:]))
            ln += 1
        elif line.startswith("+"):
            adds.append((rn, line[1:]))
            rn += 1
        elif line.startswith(" "):
            flush()
            rows.append((ln, line[1:], rn, line[1:], "same"))
            ln += 1
            rn += 1
    flush()
    return rows


def change_marks(rows):
    """Runs of consecutive changed rows of one kind, as (first_row, row_count, kind)."""
    marks = []
    for i, row in enumerate(rows):
        kind = row[4]
        if kind not in MARK_COLORS:
            continue
        if marks and marks[-1][2] == kind and marks[-1][0] + marks[-1][1] == i:
            marks[-1] = (marks[-1][0], marks[-1][1] + 1, kind)
        else:
            marks.append((i, 1, kind))
    return marks


# ---------------------------------------------------------------- widgets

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
        painter.fillRect(self.rect(), QColor(COLORS["pad"]))
        for start, count, kind in self.marks:
            top = start * self.height() // self.total
            painter.fillRect(1, top, self.width() - 2, max(2, count * self.height() // self.total),
                             QColor(MARK_COLORS[kind]))

    def mousePressEvent(self, event):
        if self.total:
            row = int(event.position().y() * self.total / self.height())
            self.scrollbar.setValue(row - self.scrollbar.pageStep() // 2)

    mouseMoveEvent = mousePressEvent


class DiffView(QWidget):
    def __init__(self):
        super().__init__()
        self.header = QLabel()
        self.header.setTextInteractionFlags(Qt.TextSelectableByMouse)
        font = QFont("Monospace")
        font.setStyleHint(QFont.TypeWriter)
        self.left, self.right = QPlainTextEdit(), QPlainTextEdit()
        for ed in (self.left, self.right):
            ed.setReadOnly(True)
            ed.setLineWrapMode(QPlainTextEdit.NoWrap)
            ed.setFont(font)
            ed.setTabStopDistance(4 * ed.fontMetrics().horizontalAdvance(" "))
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
        self._fill(self.left, [(r[0], r[1], COLORS.get(left.get(r[4]))) for r in rows])
        self._fill(self.right, [(r[2], r[3], COLORS.get(right.get(r[4]))) for r in rows])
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
        painter.setPen(QPen(QColor("#222"), 1))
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
            background, border, color, bold = REF_STYLES[kind]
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
        self.editor.setFont(QFont("Monospace"))
        buttons = QDialogButtonBox(accept | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        if warning:
            label = QLabel(warning)
            label.setWordWrap(True)
            label.setStyleSheet("color: #a04000;")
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


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("git_ui", "gitui")
        self.repo = None
        self.shown_state = None  # checkout_state() of what the log currently shows
        self.commit = None  # dict from parse_log, or None for local changes
        self.drafts = {}  # repo -> message of a commit that was not made
        self.resize(1600, 1000)

        self.repos = QTreeWidget()
        self.repos.setHeaderLabels(["Repositories", ""])
        self.repos.header().setStretchLastSection(False)
        self.repos.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.repos.header().setSectionResizeMode(1, QHeaderView.Fixed)
        self.repos.setColumnWidth(1, 28)
        self.repo_filter = QLineEdit(placeholderText="Filter repositories", clearButtonEnabled=True)
        self.repo_filter.textChanged.connect(self.filter_repos)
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
        self.log.header().setSectionResizeMode(1, QHeaderView.Stretch)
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

        right_top = QSplitter(Qt.Vertical)
        right_top.addWidget(self.details)
        files_box = QWidget()
        files_lay = QVBoxLayout(files_box)
        files_lay.setContentsMargins(0, 0, 0, 0)
        buttons = QHBoxLayout()
        self.index_buttons = []
        style = self.style()
        for title, run, area, theme, fallback in (("Stage", stage, "unstaged", "list-add", QStyle.SP_ArrowDown),
                                                  ("Unstage", unstage, "staged", "list-remove", QStyle.SP_ArrowUp)):
            button = QPushButton(QIcon.fromTheme(theme, style.standardIcon(fallback)), title,
                                 toolTip=f"{title} the selected files")
            button.clicked.connect(lambda _=False, run=run, area=area: self.change_index(run, self.selected(area)))
            buttons.addWidget(button)
            self.index_buttons.append((button, area))
        self.discard_button = QPushButton(QIcon.fromTheme("edit-undo", style.standardIcon(QStyle.SP_DialogDiscardButton)),
                                          "Discard…", toolTip="Throw away the changes of the selected files",
                                          clicked=self.discard_selected)
        buttons.addWidget(self.discard_button)
        buttons.addStretch()
        files_lay.addLayout(buttons)
        files_lay.addWidget(self.files)
        right_top.addWidget(files_box)
        top = QSplitter(Qt.Horizontal)
        top.addWidget(self.log)
        top.addWidget(right_top)
        top.setSizes([900, 500])
        center = QSplitter(Qt.Vertical)
        center.addWidget(top)
        center.addWidget(self.diff)
        center.setSizes([450, 550])
        main = QSplitter(Qt.Horizontal)
        left = QWidget()
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        filter_row = QHBoxLayout()
        filter_row.addWidget(self.repo_filter)
        left_lay.addLayout(filter_row)
        left_split = QSplitter(Qt.Vertical)
        left_split.addWidget(self.repos)
        left_split.addWidget(self.stashes)
        left_split.setSizes([700, 300])
        left_lay.addWidget(left_split)
        main.addWidget(left)
        main.addWidget(center)
        main.setSizes([300, 1300])
        self.setCentralWidget(main)

        style = self.style()
        refresh = QAction(QIcon.fromTheme("view-refresh", style.standardIcon(QStyle.SP_BrowserReload)),
                          "&Reload Repositories", self, shortcut=QKeySequence.Refresh, triggered=self.refresh,
                          toolTip="Reload repositories and worktrees (F5)", iconText="Reload")
        self.pull_action = QAction(QIcon.fromTheme("go-bottom", style.standardIcon(QStyle.SP_ArrowDown)),
                                   "&Pull", self, shortcut="Ctrl+Shift+L", triggered=self.pull,
                                   toolTip="Pull the selected repository (git pull --ff-only) (Ctrl+Shift+L)")
        self.commit_action = QAction(QIcon.fromTheme("document-save", style.standardIcon(QStyle.SP_DialogApplyButton)),
                                     "&Commit…", self, shortcut="Ctrl+Return", triggered=self.commit_staged,
                                     toolTip="Commit the staged changes (Ctrl+Enter)")
        self.rebase_action = QAction(QIcon.fromTheme("object-rotate-right", style.standardIcon(QStyle.SP_BrowserReload)),
                                     "Re&base…", self, shortcut="Ctrl+Shift+R", triggered=self.rebase,
                                     toolTip="Rebase the checked-out branch onto another one (Ctrl+Shift+R)")
        self.push_action = QAction(QIcon.fromTheme("go-top", style.standardIcon(QStyle.SP_ArrowUp)),
                                   "P&ush", self, shortcut="Ctrl+Shift+P", triggered=self.push,
                                   toolTip="Push the checked-out branch (Ctrl+Shift+P)")
        self.git_actions = [self.pull_action, self.commit_action, self.rebase_action, self.push_action]
        menu = self.menuBar().addMenu("&Repository")
        menu.addAction(QAction("&Add Folder…", self, shortcut=QKeySequence.Open, triggered=self.add_folder))
        menu.addAction(refresh)
        menu.addActions(self.git_actions)
        toolbar = self.addToolBar("Actions")  # repository actions; add more here
        toolbar.setMovable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        toolbar.addAction(refresh)
        toolbar.addActions(self.git_actions)

        self.repos.currentItemChanged.connect(self.on_repo)
        self.log.currentItemChanged.connect(self.on_commit)
        self.stashes.currentItemChanged.connect(self.on_commit)
        self.log.itemDoubleClicked.connect(lambda item: self.edit_message(item.data(0, Qt.UserRole)))
        self.log.setContextMenuPolicy(Qt.CustomContextMenu)
        self.log.customContextMenuRequested.connect(self.log_menu)
        self.files.currentItemChanged.connect(self.on_file)
        self.files.itemSelectionChanged.connect(self.update_index_buttons)
        self.update_index_buttons()
        self.files.itemDoubleClicked.connect(self.open_in_difftool)
        self.load_repos()
        self.restore_repo()
        QTimer(self, interval=POLL_MS, timeout=self.poll).start()

    def restore_repo(self):
        """Select the repository or worktree that was selected last time, if it is still listed."""
        last = self.settings.value("last_repo", "")
        for item in self.repos.findItems("*", Qt.MatchWildcard | Qt.MatchRecursive):
            if item.data(0, Qt.UserRole) == last:
                if item.parent():
                    item.parent().setExpanded(True)
                self.repos.setCurrentItem(item)

    def load_repos(self):
        expanded = {self.repos.topLevelItem(i).data(0, Qt.UserRole) for i in range(self.repos.topLevelItemCount())
                    if self.repos.topLevelItem(i).isExpanded()}
        self.repos.blockSignals(True)
        self.repos.clear()
        for main_path in self.settings.value("repos", [], list):
            wts = worktrees(main_path)
            branch = wts[0][1] if wts else ""
            item = QTreeWidgetItem([f"{os.path.basename(main_path)}  ({branch})"])
            item.setData(0, Qt.UserRole, main_path)
            item.setToolTip(0, main_path)
            self.repos.addTopLevelItem(item)
            for path, label in wts[1:]:
                child = QTreeWidgetItem([label])
                child.setData(0, Qt.UserRole, path)
                child.setToolTip(0, path)
                item.addChild(child)
                remove = QToolButton(icon=QIcon.fromTheme("edit-delete", self.style().standardIcon(QStyle.SP_TrashIcon)),
                                     toolTip=f"Remove worktree {label}", autoRaise=True)
                remove.clicked.connect(lambda _=False, m=main_path, p=path, l=label: self.remove_worktree(m, p, l))
                self.repos.setItemWidget(child, 1, remove)
            item.setExpanded(main_path in expanded)
        current = [it for it in self.repos.findItems("*", Qt.MatchWildcard | Qt.MatchRecursive)
                   if it.data(0, Qt.UserRole) == self.repo]
        if current:
            self.repos.setCurrentItem(current[0])
        self.repos.blockSignals(False)
        self.filter_repos()
        self.statusBar().showMessage(f"{self.repos.topLevelItemCount()} repositories")

    def remove_worktree(self, main_path, path, label):
        dirty = git(path, "status", "--porcelain").strip()
        note = "\n\nIt has uncommitted changes, which will be lost." if dirty else ""
        box = QMessageBox(QMessageBox.Warning, "Remove Worktree", f"Remove worktree '{label}'?\n\n{path}\n\n"
                          f"The folder is deleted. The branch is kept.{note}", QMessageBox.Cancel, self)
        confirm = box.addButton("Force Remove" if dirty else "Remove", QMessageBox.DestructiveRole)
        box.setDefaultButton(QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() is not confirm:
            return
        try:
            git_run(main_path, "worktree", "remove", *(["--force"] if dirty else []), path)
        except RuntimeError as e:
            QMessageBox.warning(self, "Remove Worktree", f"Could not remove the worktree:\n{e}")
            return
        if self.repo == path:
            self.repo = None
            self.log.clear()
        # The click came from a button that load_repos() deletes, so reload once its handler has returned.
        QTimer.singleShot(0, self.refresh)
        self.statusBar().showMessage(f"Removed worktree {label}")

    def filter_repos(self):
        text = self.repo_filter.text().lower()
        for i in range(self.repos.topLevelItemCount()):
            item = self.repos.topLevelItem(i)
            item_match = text in item.text(0).lower()
            child_match = False
            for j in range(item.childCount()):
                child = item.child(j)
                match = item_match or text in child.text(0).lower()
                child.setHidden(not match)
                child_match |= match and not item_match
            item.setHidden(not (item_match or child_match))
            if text and child_match:
                item.setExpanded(True)

    def add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Add Repository Folder", os.path.expanduser("~"))
        if not folder:
            return
        found = repos_under(folder)
        if not found:
            QMessageBox.warning(self, "Add Folder", f"No git repositories found in {folder}.")
            return
        repos = self.settings.value("repos", [], list)
        new = [r for r in found if r not in repos]
        if new:
            self.settings.setValue("repos", sorted(repos + new, key=os.path.basename))
            self.load_repos()
        self.statusBar().showMessage(f"Added {len(new)} of {len(found)} repositories found in {folder}")

    def refresh(self):
        self.load_repos()
        if self.repo:
            self.load_log(keep_selection=True)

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
            for action in self.git_actions:
                action.setEnabled(True)
            out = bytes(proc.readAll()).decode("utf-8", errors="replace").strip()
            proc.deleteLater()
            if self.repo == repo:
                self.load_log(keep_selection=True)
            if not code:
                self.statusBar().showMessage(f"{os.path.basename(repo)}: {out.splitlines()[-1] if out else 'done'}")
            if then:
                then(code, out)
            elif code:
                QMessageBox.warning(self, title, f"git {args[0]} failed in {repo}:\n{out}")

        proc.finished.connect(done)
        proc.errorOccurred.connect(lambda _: done(1, None) if proc.state() == QProcess.NotRunning else None)
        for action in self.git_actions:
            action.setEnabled(False)
        self.statusBar().showMessage(f"{title}: {repo} …")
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
        staged, _ = split_status(parse_name_status(git(repo, "status", "--porcelain=v1", "-z"), porcelain=True))
        if not staged and not in_progress(repo, "MERGE_HEAD"):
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
            if "(non-fast-forward)" not in out or branch == f"refs/heads/{default}":
                QMessageBox.warning(self, "Push", f"git push failed in {repo}:\n{out}")
                return
            box = QMessageBox(QMessageBox.Warning, "Push",
                              "The remote branch has commits that yours does not, as after a rebase or an edited "
                              f"message.\n\nForce push to replace them?\n\n{out}", QMessageBox.Cancel, self)
            confirm = box.addButton("Force Push", QMessageBox.DestructiveRole)
            box.setDefaultButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() is confirm:
                # git still refuses if the remote has commits this branch never had
                self.run_git("Force push", repo, [args[0], "--force-with-lease", "--force-if-includes", *args[1:]])

        self.run_git("Push", repo, args, then)

    def poll(self):
        if self.repo and checkout_state(self.repo) != self.shown_state:
            self.load_log(keep_selection=True)

    def on_repo(self, item):
        if item:
            self.repo = item.data(0, Qt.UserRole)
            self.settings.setValue("last_repo", self.repo)
            self.setWindowTitle(f"{item.text(0)} — {self.repo}")
            self.load_log()

    def load_log(self, keep_selection=False, select=None):
        keep = select or (self.selection() if keep_selection else None)
        self.log.clear()
        self.stashes.clear()
        self.files.clear()
        self.details.clear()
        self.diff.clear()
        self.shown_state = checkout_state(self.repo)
        status = parse_name_status(self.shown_state[0], porcelain=True)
        if status:
            item = QTreeWidgetItem(["", f"● Local changes ({len(status)} files)", "", ""])
            item.setData(0, Qt.UserRole, None)
            font = item.font(1)
            font.setBold(True)
            item.setFont(1, font)
            self.log.addTopLevelItem(item)
        # The checked-out branch plus the remote branch it tracks, if any.
        upstream = git(self.repo, "rev-parse", "--symbolic-full-name", "@{upstream}").split()
        log = git(self.repo, "log", "--date-order", "--decorate=full", f"-n{LOG_LIMIT}", LOG_DATE,
                  "--format=" + LOG_FORMAT, "HEAD", *upstream)
        commits = parse_log(log)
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
        for i, c in enumerate(stashes(self.repo)):
            item = QTreeWidgetItem([c["subject"]])
            item.setData(0, Qt.UserRole, c)
            item.setToolTip(0, f"stash@{{{i}}}  {c['date']}\n{c['subject']}")
            self.stashes.addTopLevelItem(item)
        self.restore_selection(keep)
        self.statusBar().showMessage(self.repo)

    def selection(self):
        """(sha, or None for local changes; (area, path) of the current file or None), or None when no commit or
        stash is selected."""
        item, file = self.log.currentItem() or self.stashes.currentItem(), self.files.currentItem()
        if not item:
            return None
        commit = item.data(0, Qt.UserRole)
        data = file.data(0, Qt.UserRole) if file else None
        return commit["sha"] if commit else None, (data[3], data[1]) if data else None

    def restore_selection(self, keep):
        """Select the kept commit or stash and file again; fall back to the top row and first file."""
        items = [tree.topLevelItem(i) for tree in (self.log, self.stashes) for i in range(tree.topLevelItemCount())]
        if not items:
            return
        shas = [(c["sha"] if c else None) for c in (it.data(0, Qt.UserRole) for it in items)]
        item = items[shas.index(keep[0])] if keep and keep[0] in shas else items[0]
        item.treeWidget().setCurrentItem(item)
        if keep and keep[1]:
            for i in range(self.files.topLevelItemCount()):
                data = self.files.topLevelItem(i).data(0, Qt.UserRole)
                if data and (data[3], data[1]) == keep[1]:
                    self.files.setCurrentItem(self.files.topLevelItem(i))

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
        file = self.files.currentItem()
        try:
            new_sha = reword(self.repo, sha, dialog.message())
        except RuntimeError as e:
            QMessageBox.warning(self, "Edit Message", f"Could not change the message:\n{e}")
            return
        self.load_log(select=(new_sha, file.data(Qt.UserRole)[1] if file else None))
        self.statusBar().showMessage(f"Reworded {sha[:10]} → {new_sha[:10]}")

    def on_commit(self, item):
        self.files.clear()
        self.diff.clear()
        if not item:
            return
        (self.stashes if item.treeWidget() is self.log else self.log).setCurrentItem(None)  # one selection in all
        self.commit = item.data(0, Qt.UserRole)
        if self.commit is None:
            self.details.setPlainText(f"Uncommitted changes\n{self.repo}")
            staged, unstaged = split_status(parse_name_status(
                git(self.repo, "status", "--porcelain=v1", "-z", "-uall"), porcelain=True))
            for title, area, files in (("Staged", "staged", staged), ("Not staged", "unstaged", unstaged)):
                if files:
                    self.add_section(f"{title} ({len(files)})")
                    self.add_files(files, area)
        else:
            sha = self.commit["sha"]
            self.details.setPlainText(git(self.repo, "show", "-s", "--date=format:%Y-%m-%d %H:%M",
                                          "--format=Commit %H%nAuthor: %an <%ae>%nDate:   %ad%nRefs:   %D%n%n%B",
                                          sha))
            self.add_files(parse_name_status(git(self.repo, "diff-tree", "-r", "-M", "--name-status", "-z",
                                                 "--no-commit-id", self.commit["parent"], sha)), None)
        first = next((i for i in range(self.files.topLevelItemCount())
                      if self.files.topLevelItem(i).data(0, Qt.UserRole)), None)
        if first is not None:
            self.files.setCurrentItem(self.files.topLevelItem(first))
        self.update_index_buttons()

    def add_section(self, title):
        it = QTreeWidgetItem([title])
        it.setFlags(Qt.NoItemFlags)
        for col in range(3):
            font = it.font(col)
            font.setBold(True)
            it.setFont(col, font)
            it.setForeground(col, QColor("#333"))
            it.setBackground(col, QColor("#e4e8ee"))
        self.files.addTopLevelItem(it)
        it.setFirstColumnSpanned(True)

    def add_files(self, files, area):
        """area: "staged" / "unstaged" for local changes, None for a commit's files."""
        for status, path, old in files:
            folder, name = os.path.split(path)
            it = QTreeWidgetItem([status, name, f"{folder}  ← {old}" if old else folder])
            it.setData(0, Qt.UserRole, (status, path, old, area))
            for col in range(3):
                it.setForeground(col, QColor(STATUS_COLORS.get(status, "#000")))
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
        action = menu.addAction("Discard…")
        action.setEnabled(bool(self.selected("staged") or self.selected("unstaged")))
        action.triggered.connect(self.discard_selected)
        menu.exec(self.files.viewport().mapToGlobal(pos))

    def selected(self, area):
        """(status, path, old) of the selected files in the "staged" / "unstaged" section."""
        data = [it.data(0, Qt.UserRole) for it in self.files.selectedItems()]
        return [d[:3] for d in data if d and d[3] == area]

    def update_index_buttons(self):
        for button, area in self.index_buttons:
            button.setEnabled(self.commit is None and bool(self.selected(area)))
        self.discard_button.setEnabled(self.commit is None
                                       and bool(self.selected("staged") or self.selected("unstaged")))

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

    def change_index(self, run, what):
        try:
            run(self.repo, what)
        except RuntimeError as e:
            QMessageBox.warning(self, "Git", str(e))
        self.load_log(keep_selection=True)

    def open_in_difftool(self, item, column=0):
        if not item.data(0, Qt.UserRole):
            return
        status, path, old, area = item.data(0, Qt.UserRole)
        argv = difftool_command(self.commit, area, status, path, old)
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
        status, path, old, area = item.data(0, Qt.UserRole)
        paths = ["--", old, path] if old else ["--", path]
        full = "--unified=1000000"
        if status == "??":
            text = git(self.repo, "diff", "--no-index", full, "--", "/dev/null", path)
        else:
            text = git(self.repo, "diff", "-M", full, *diff_revs(self.commit, area), *paths)
        self.diff.show_diff(f"{old} → {path}" if old else path, text)


def main():
    app = QApplication(sys.argv)
    # Ctrl+C in the terminal quits. Python only sees the signal when it runs, so wake it up regularly.
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    QTimer(app, interval=200, timeout=lambda: None).start()
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
