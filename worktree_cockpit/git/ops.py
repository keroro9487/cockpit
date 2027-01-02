"""The git side of the git pane: run git and parse what it says. No Qt in here.

From git_ui, MIT license, see LICENSE."""
import os
import re
import shlex
import shutil
import subprocess
import sys
import time

AI_DIFF_LIMIT = 100_000  # characters
CHANGED = ("del", "add", "chg")  # the kinds of side_by_side() rows that differ
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
LOG_FORMAT = "%H%x1f%P%x1f%an%x1f%ad%x1f%D%x1f%s%x1e"
LOG_DATE = "--date=format:%Y-%m-%d %H:%M"
# without it each git would open a console window of its own, as the app has none
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # 0 outside Windows
# Every command below names its stdin: one that is inherited is copied from the app's, and on Windows that handle
# can be invalid under pythonw, which fails the call with "OSError: [WinError 6]"


def git(repo, *args):
    """Run git in repo and return stdout; '' on failure (git diff --no-index exits 1 on difference)."""
    r = subprocess.run(["git", "-C", repo, *args], stdin=subprocess.DEVNULL, capture_output=True, creationflags=NO_WINDOW)
    if r.returncode not in (0, 1):
        return ""
    return r.stdout.decode("utf-8", errors="replace")


def git_run(repo, *args, stdin=None, env=None):
    """Run git and return stdout; raise RuntimeError with git's message on failure."""
    feed = {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}
    r = subprocess.run(["git", "-C", repo, *args], **feed, capture_output=True, env={**os.environ, **(env or {})},
                       creationflags=NO_WINDOW)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).decode("utf-8", errors="replace").strip() or f"git {args[0]} failed")
    return r.stdout.decode("utf-8", errors="replace")


def is_ancestor(repo, commit, of):
    return subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", commit, of],
                          stdin=subprocess.DEVNULL, capture_output=True, creationflags=NO_WINDOW).returncode == 0


# ---------------------------------------------------------------- data

def main_checkout(path):
    """Main checkout of the repo that path is in (path may be a worktree or a subfolder); None if not in one."""
    first = git(path, "worktree", "list", "--porcelain").partition("\n")[0]
    return first[len("worktree "):] if first.startswith("worktree ") else None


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


def unfinished(repos):
    """Work that is only on this machine, in the worktrees and local branches of repos, as
    [(repo, path, branch, changed files, unpushed commits)]; path is None for a branch that no worktree has."""
    result = []
    for repo in repos:
        remote = bool(git(repo, "remote").strip())  # without one, every commit would count as unpushed

        def unpushed(path, ref):
            return int(git(path, "rev-list", "--count", ref, "--not", "--remotes", "--").strip() or 0) if remote else 0

        checked_out = set()
        for path, branch in worktrees(repo):
            checked_out.add(branch)
            status = git(path, "--no-optional-locks", "status", "--porcelain=v1", "-z", "-uall")
            row = (repo, path, branch, len(parse_name_status(status, porcelain=True)), unpushed(path, "HEAD"))
            if row[3] or row[4]:
                result.append(row)
        heads = git(repo, "for-each-ref", "--format=%(refname:short)%09%(upstream:track)", "refs/heads")
        for line in heads.splitlines():
            branch, _, track = line.partition("\t")
            # "[gone]": the remote branch was deleted, as after a merged pull request
            if branch not in checked_out and track != "[gone]" and (count := unpushed(repo, f"refs/heads/{branch}")):
                result.append((repo, None, branch, 0, count))
    return result


def unneeded(path):
    """Why a session in that folder looks done with, as (reason, sure), None while it has work only on this machine.
    Not sure: nothing would be lost, but the work may go on."""
    if not os.path.isdir(path):
        return "the folder is gone", True
    try:
        if git_run(path, "--no-optional-locks", "status", "--porcelain", "-uall"):
            return None
    except RuntimeError:
        return "not a git checkout", False
    branch = git(path, "symbolic-ref", "-q", "--short", "HEAD").strip()
    upstream, _, track = git(path, "for-each-ref", "--format=%(upstream:short)%09%(upstream:track)",
                             f"refs/heads/{branch}").strip().partition("\t")
    # before the count: a squash merge leaves commits that are on no remote
    if branch and track == "[gone]":
        return "the remote branch was deleted", True
    if git(path, "remote").strip() and int(git(path, "rev-list", "--count", "HEAD", "--not", "--remotes").strip() or 0):
        return None
    default = git(path, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD").strip()
    # only a branch that was pushed: a new one with no commits yet is in the default branch too
    if upstream and default and upstream != default and is_ancestor(path, "HEAD", default):
        return f"merged into {default}", True
    return "nothing uncommitted or unpushed", False


def linked_worktree(path):
    """Whether path is the top folder of a worktree that is not the main checkout, so one that may be deleted."""
    if not os.path.isdir(path):
        return False
    top, main = git(path, "rev-parse", "--show-toplevel").strip(), main_checkout(path)
    return bool(top and main) and os.path.samefile(top, path) and not os.path.samefile(main, path)


def wait_unused(path):
    """Wait for the programs just stopped to let go of the folder. Windows would delete only a part of one in use."""
    aside = path.rstrip("/\\") + ".removing"
    for _ in range(25):
        try:
            os.rename(path, aside)
        except OSError:
            time.sleep(0.2)
            continue
        os.rename(aside, path)
        return
    raise RuntimeError("another program is using the folder")


def rebase_onto(path, onto):
    """Rebase what path has checked out onto that commit. False, and path as it was, if it stops at a conflict."""
    try:
        git_run(path, "rebase", onto)
    except RuntimeError:
        if not rebasing(path):
            raise
        git_run(path, "rebase", "--abort")
        return False
    return True


def delete_merged(path):
    """Delete a linked worktree and its branch, once the main checkout has taken the branch in: that it was not pushed
    does not matter then. RuntimeError if git finds changes in the folder or commits that are not merged."""
    main, branch = main_checkout(path), git(path, "symbolic-ref", "-q", "--short", "HEAD").strip()
    wait_unused(path)
    git_run(main, "worktree", "remove", path)
    git_run(main, "branch", "-d", branch)


def delete_worktree(path, merged_head=None):
    """Delete a linked worktree, and its local branch if no commit would be lost with it; merged_head is the last commit
    of a merged pull request of the branch. Returns why the branch was kept, else None; raises RuntimeError when the
    worktree stays."""
    if not linked_worktree(path):
        raise RuntimeError("not a worktree of its own")
    if not unneeded(path) or git_run(path, "status", "--porcelain", "-uall"):
        raise RuntimeError("it has work that is only on this machine")
    main = main_checkout(path)
    branch = git(path, "symbolic-ref", "-q", "--short", "HEAD").strip()
    head = git_run(path, "rev-parse", "HEAD").strip()
    # also asked here: unneeded() does not count the commits of a branch whose remote one was deleted
    pushed = head == merged_head or not int(git_run(path, "rev-list", "--count", "HEAD", "--not", "--remotes").strip())
    if not branch and not pushed:
        raise RuntimeError("its commits are on no branch and no remote")
    default = default_remote_branch(path)
    wait_unused(path)
    git_run(main, "worktree", "remove", path)  # no --force: git refuses when something changed in the meantime
    if not branch:
        return None
    if default and default.endswith(f"/{branch}"):
        return f"branch {branch} kept: it is the default branch"
    if not pushed:
        return f"branch {branch} kept: it has commits that are on no remote"
    try:
        git_run(main, "branch", "-D", branch)  # -D: a squash merge leaves it unmerged as far as git can tell
    except RuntimeError as e:
        return f"branch {branch} kept: {e}"
    return None


def work_at_stake(path):
    """(commits, files) that discard_worktree() would lose: commits that no remote and no other branch has, and files
    that are not committed."""
    branch = git(path, "symbolic-ref", "-q", "--short", "HEAD").strip()
    others = [f"--exclude={branch}"] if branch else []  # for --branches: its own does not keep them
    commits = int(git_run(path, "rev-list", "--count", "HEAD", "--not", "--remotes", *others, "--branches").strip())
    return commits, len(git_run(path, "--no-optional-locks", "status", "--porcelain", "-uall").splitlines())


def discard_worktree(path):
    """Delete a linked worktree and its local branch with all the work in them, which cannot be undone. Returns why the
    branch was kept, else None; raises RuntimeError when the worktree stays."""
    if not linked_worktree(path):
        raise RuntimeError("not a worktree of its own")
    main = main_checkout(path)
    branch = git(path, "symbolic-ref", "-q", "--short", "HEAD").strip()
    default = default_remote_branch(path)
    wait_unused(path)
    git_run(main, "worktree", "remove", "--force", path)
    if not branch:
        return None
    if default and default.endswith(f"/{branch}"):
        return f"branch {branch} kept: it is the default branch"
    try:
        git_run(main, "branch", "-D", branch)
    except RuntimeError as e:
        return f"branch {branch} kept: {e}"
    return None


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
    # no optional locks: it runs in the background, where holding index.lock would make a Stage or Commit fail
    status = git(repo, "--no-optional-locks", "status", "--porcelain=v1", "-z", "-uall")
    stats = []
    for _, path, _ in parse_name_status(status, porcelain=True):
        try:
            st = os.stat(os.path.join(repo, path))
            stats.append((st.st_mtime_ns, st.st_size))
        except OSError:
            stats.append(None)
    return (status, tuple(stats), git(repo, "rev-parse", "HEAD"), git(repo, "rev-parse", "@{upstream}"),
            git(repo, "rev-parse", "-q", "--verify", "refs/stash"))


def log_state(repo):
    """checkout_state() and the branches and tags, which it does not cover."""
    return checkout_state(repo), git(repo, "for-each-ref")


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
    git_run(repo, "update-ref", "-m", f"cockpit: reword {sha[:10]}", ref, new[head], head)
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


def stash_push(repo, files):
    """Stash the changes, staged and not, of the files in the (status, path, old) entries, untracked ones too."""
    paths = dict.fromkeys(p for _, path, old in files for p in (path, old) if p)
    # stash rejects a path that is not in the index (a staged delete, the old name of a rename): unstage those first
    indexed = set(git_run(repo, "--literal-pathspecs", "ls-files", "-z", "--", *paths).split("\0"))
    gone = [p for p in paths if p not in indexed]
    if gone:
        git_run(repo, "--literal-pathspecs", "reset", "-q", "--", *gone)
    git_run(repo, "--literal-pathspecs", "stash", "push", "-q", "-u", "--", *paths)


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


def find_meld():
    """Path of an installed Meld, or None. Its Windows installer does not put it on PATH."""
    found = shutil.which("meld")
    if found or sys.platform != "win32":
        return found
    local = os.environ.get("LOCALAPPDATA")
    folders = (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
               local and os.path.join(local, "Programs"))
    paths = (os.path.join(folder, "Meld", "Meld.exe") for folder in folders if folder)
    return next((path for path in paths if os.path.isfile(path)), None)


def diff_tool(repo, command):
    """The diff tool to use: command from the settings, else git's diff.tool, else Meld. Returns (git difftool option,
    argv of the program or None if only git knows it), or None if there is no tool to run."""
    if not command:
        name = git(repo, "config", "diff.tool").strip()
        if name:
            return f"--tool={name}", None
        meld = find_meld()
        if not meld:
            return None
        command = '"' + meld.replace("\\", "/") + '"'
    try:
        argv = shlex.split(command)  # git runs it through a shell too
    except ValueError:
        return None
    program = argv and shutil.which(argv[0])
    return (f"--extcmd={command}", [program, *argv[1:]]) if program else None


def difftool_command(tool, commit, area, status, path, old):
    """argv that opens one file's change in the tool diff_tool() found. git difftool skips untracked files, so those
    open in the program directly."""
    option, argv = tool
    if status == "??":
        return [*argv, path] if argv else ["git", "difftool", "-y", option, "--no-index", "--", "/dev/null", path]
    return ["git", "difftool", "-y", option, "-M", *diff_revs(commit, area), "--",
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
        if kind not in CHANGED:
            continue
        if marks and marks[-1][2] == kind and marks[-1][0] + marks[-1][1] == i:
            marks[-1] = (marks[-1][0], marks[-1][1] + 1, kind)
        else:
            marks.append((i, 1, kind))
    return marks
