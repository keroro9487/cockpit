import os
import subprocess
import sys

import pytest

from worktree_cockpit.git import ops as git_ops
from worktree_cockpit.git.ops import (EMPTY_TREE, ai_input, change_marks, checkout_state, commit_message, diff_tool, difftool_command,
                     discard, edit_check, graph_rows, main_checkout, parse_log, parse_name_status, parse_refs,
                     push_args, rebase_targets, rebasing, reword, side_by_side, split_status, stage, stash_apply,
                     stash_drop, stash_push, stashes, unstage)

DIFF = """diff --git a/f.txt b/f.txt
index 1..2 100644
--- a/f.txt
+++ b/f.txt
@@ -1,5 +1,5 @@
 a
-b
-c
+B
 d
-e
+e
+f
\\ No newline at end of file
@@ -20,1 +20,2 @@
 x
+y
"""


def test_side_by_side_pairs_changes_and_pads_missing_lines():
    assert side_by_side(DIFF) == [
        (1, "a", 1, "a", "same"),
        (2, "b", 2, "B", "chg"),
        (3, "c", None, None, "del"),
        (4, "d", 3, "d", "same"),
        (5, "e", 4, "e", "chg"),
        (None, None, 5, "f", "add"),
        (None, "⋯", None, "⋯", "gap"),
        (20, "x", 20, "x", "same"),
        (None, None, 21, "y", "add"),
    ]


def test_change_marks_groups_consecutive_rows_of_one_kind():
    kinds = ["same", "chg", "chg", "add", "same", "gap", "del", "del", "same", "del"]
    assert change_marks([(None, None, None, None, k) for k in kinds]) == [
        (1, 2, "chg"), (3, 1, "add"), (6, 2, "del"), (9, 1, "del")]


def test_side_by_side_new_file():
    assert side_by_side("--- /dev/null\n+++ b/n\n@@ -0,0 +1,2 @@\n+1\n+2\n") == [
        (None, None, 1, "1", "add"), (None, None, 2, "2", "add")]


def test_parse_name_status_diff_tree_with_rename():
    assert parse_name_status("M\0a.cpp\0R087\0old.h\0new.h\0") == [("M", "a.cpp", None), ("R", "new.h", "old.h")]


def test_parse_name_status_porcelain():
    text = " M a.cpp\0R  new.h\0old.h\0?? n.txt\0"
    assert parse_name_status(text, porcelain=True) == [(" M", "a.cpp", None), ("R ", "new.h", "old.h"),
                                                       ("??", "n.txt", None)]


def test_parse_log_root_commit_uses_empty_tree():
    text = "abc\x1f\x1fme\x1f2026-12-09 10:00\x1fHEAD -> main\x1finit\x1e\n"
    assert parse_log(text) == [{"sha": "abc", "parent": EMPTY_TREE, "parents": [], "author": "me", "date": "2026-12-09 10:00",
                                "refs": "HEAD -> main", "subject": "init"}]


def test_main_checkout_resolves_repo_worktree_and_subfolder(tmp_path):
    repo, wt = tmp_path / "repo", tmp_path / "wt"
    run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)
    repo.mkdir()
    run("init", "-q")
    (repo / "sub").mkdir()
    run("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "c")
    run("worktree", "add", "-q", str(wt))
    assert main_checkout(str(repo)) == repo.as_posix()  # git writes forward slashes
    assert main_checkout(str(wt)) == repo.as_posix()  # git writes forward slashes
    assert main_checkout(str(repo / "sub")) == repo.as_posix()  # git writes forward slashes
    assert main_checkout(str(tmp_path)) is None


def commits(*specs):
    return [{"sha": sha, "parents": parents.split()} for sha, parents in specs]


def test_graph_branch_forks_off_shared_parent():
    # A (main) and C (branch) both have parent B; C's lane ends where it joins B.
    assert graph_rows(commits(("A", "B"), ("C", "B"), ("B", "D"), ("D", ""))) == [
        (0, [], [(0, 0)]),
        (1, [(0, 0)], [(0, 0), (1, 1)]),
        (0, [(0, 0), (1, 0)], [(0, 0)]),
        (0, [(0, 0)], []),
    ]


def test_graph_merge_opens_lane_for_second_parent():
    assert graph_rows(commits(("M", "A X"), ("A", "R"), ("X", "R"), ("R", ""))) == [
        (0, [], [(0, 0), (0, 1)]),
        (0, [(0, 0), (1, 1)], [(0, 0), (1, 1)]),
        (1, [(0, 0), (1, 1)], [(0, 0), (1, 1)]),
        (0, [(0, 0), (1, 0)], []),
    ]


def test_checkout_state_changes_on_new_file_edit_and_commit(tmp_path):
    run = lambda *a: subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t",
                                     "-c", "commit.gpgsign=false", *a], check=True, capture_output=True)
    run("init", "-q")
    run("commit", "-q", "--allow-empty", "-m", "c")
    states = [checkout_state(str(tmp_path))]
    assert checkout_state(str(tmp_path)) == states[-1]
    (tmp_path / "f.txt").write_text("1")  # new file
    states.append(checkout_state(str(tmp_path)))
    (tmp_path / "f.txt").write_text("12")  # edit of an already changed file: same status line
    states.append(checkout_state(str(tmp_path)))
    run("add", "f.txt")
    run("commit", "-q", "-m", "f")  # clean again, but HEAD moved
    states.append(checkout_state(str(tmp_path)))
    assert len(set(states)) == len(states)


def test_difftool_command():
    commit = {"sha": "abc", "parent": "def"}
    found = ("--tool=meld", None)
    tool = ["git", "difftool", "-y", "--tool=meld", "-M"]
    assert difftool_command(found, None, "unstaged", "M", "a.cpp", None) == tool + ["--", "a.cpp"]
    assert difftool_command(found, None, "staged", "M", "a.cpp", None) == tool + ["--cached", "--", "a.cpp"]
    assert difftool_command(found, commit, None, "R", "new.h", "old.h") == tool + ["def", "abc", "--", "old.h", "new.h"]
    assert difftool_command(found, None, "unstaged", "??", "n.txt", None) == [
        "git", "difftool", "-y", "--tool=meld", "--no-index", "--", "/dev/null", "n.txt"]
    program = ("--extcmd=viewer", ["viewer"])
    assert difftool_command(program, None, "unstaged", "??", "n.txt", None) == ["viewer", "n.txt"]


def test_split_status_lists_a_file_with_both_kinds_of_change_twice():
    entries = [("MM", "both", None), ("AM", "added", None), ("R ", "new", "old"), (" D", "gone", None),
               ("??", "untracked", None), ("UU", "conflict", None)]
    assert split_status(entries) == (
        [("M", "both", None), ("A", "added", None), ("R", "new", "old")],
        [("M", "both", None), ("M", "added", None), ("D", "gone", None), ("??", "untracked", None),
         ("U", "conflict", None)])


def make_repo(path):
    """Repo with commits c1 <- c2 <- c3 on main; returns a git(*args) -> stdout helper."""
    def g(*a):
        return subprocess.run(["git", "-C", str(path), *a], check=True, capture_output=True, text=True).stdout
    path.mkdir(exist_ok=True)
    g("init", "-q", "-b", "main")
    g("config", "user.name", "t")
    g("config", "user.email", "t@t")
    g("config", "commit.gpgsign", "false")
    for i in (1, 2, 3):
        (path / f"f{i}").write_text(str(i))
        g("add", ".")
        g("-c", "user.name=Author", "-c", "user.email=a@a", "commit", "-q", "-m", f"c{i}", "-m", f"body {i}",
          "--date", f"2026-01-0{i}T10:00:00+0100")
    return g


def test_reword_changes_one_message_keeps_rest_and_working_tree(tmp_path):
    g = make_repo(tmp_path)
    trees_before = g("log", "--format=%T %an %ae %ad", "--date=raw").splitlines()
    (tmp_path / "f1").write_text("dirty")
    (tmp_path / "staged").write_text("s")
    g("add", "staged")
    status_before = g("status", "--porcelain")
    new_sha = reword(str(tmp_path), g("rev-parse", "HEAD~1").strip(), "new subject\n\nnew body\n")
    assert g("rev-parse", "HEAD~1").strip() == new_sha
    assert g("log", "--format=%B%x00").split("\x00\n") == ["c3\n\nbody 3\n", "new subject\n\nnew body\n",
                                                          "c1\n\nbody 1\n", ""]
    assert g("log", "--format=%T %an %ae %ad", "--date=raw").splitlines() == trees_before
    assert g("status", "--porcelain") == status_before
    assert "cockpit: reword" in g("reflog", "-1", "main")


def test_reword_keeps_second_parent_of_a_later_merge(tmp_path):
    g = make_repo(tmp_path)
    g("checkout", "-q", "-b", "side", "HEAD~1")
    (tmp_path / "side").write_text("s")
    g("add", ".")
    g("commit", "-q", "-m", "side")
    side = g("rev-parse", "HEAD").strip()
    g("checkout", "-q", "main")
    g("merge", "-q", "--no-ff", "-m", "merge", "side")
    reword(str(tmp_path), g("rev-parse", "HEAD~1").strip(), "c3 reworded\n")  # c3 is not in side's history
    assert g("log", "--format=%s", "--first-parent").splitlines() == ["merge", "c3 reworded", "c2", "c1"]
    assert g("rev-parse", "HEAD^2").strip() == side


def test_commit_message_is_exact(tmp_path):
    g = make_repo(tmp_path)
    assert commit_message(str(tmp_path), g("rev-parse", "HEAD").strip()) == "c3\n\nbody 3\n"


def test_edit_check_refuses_merged_and_foreign_commits(tmp_path):
    g = make_repo(tmp_path)
    repo = str(tmp_path)
    c1, c2 = g("rev-parse", "HEAD~2").strip(), g("rev-parse", "HEAD~1").strip()
    assert edit_check(repo, c1) is None  # no remote: nothing is merged
    g("update-ref", "refs/remotes/origin/main", c1)
    assert "origin/main" in edit_check(repo, c1)
    assert edit_check(repo, c2) is None
    g("checkout", "-q", "-b", "other", c1)
    assert "not on the checked-out branch" in edit_check(repo, c2)


def test_parse_refs_classifies_full_ref_names():
    text = "HEAD -> refs/heads/feat, refs/remotes/origin/feat, tag: refs/tags/0.89.1, refs/heads/main"
    assert parse_refs(text) == [("head", "HEAD → feat"), ("remote", "origin/feat"), ("tag", "0.89.1"),
                                ("local", "main")]
    assert parse_refs("HEAD, refs/remotes/origin/HEAD") == [("head", "HEAD"), ("remote", "origin/HEAD")]
    assert parse_refs("") == []


def test_stage_and_unstage(tmp_path):
    g = make_repo(tmp_path)
    repo = str(tmp_path)
    status = lambda: parse_name_status(g("status", "--porcelain=v1", "-z", "-uall"), porcelain=True)
    (tmp_path / "f1").write_text("changed")
    (tmp_path / "new").write_text("n")
    g("mv", "f2", "f2_moved")
    staged, unstaged = split_status(status())
    assert staged == [("R", "f2_moved", "f2")]
    assert unstaged == [("M", "f1", None), ("??", "new", None)]
    stage(repo, unstaged)
    assert status() == [("M ", "f1", None), ("R ", "f2_moved", "f2"), ("A ", "new", None)]
    unstage(repo, split_status(status())[0])
    assert status() == [(" M", "f1", None), (" D", "f2", None), ("??", "f2_moved", None), ("??", "new", None)]


def test_discard(tmp_path):
    g = make_repo(tmp_path)
    for name in ("a", "b", "c"):
        (tmp_path / name).write_text("old\n")
    g("add", "a", "b", "c")
    g("commit", "-qm", "files")
    (tmp_path / "a").write_text("staged\n")
    g("add", "a")
    (tmp_path / "a").write_text("unstaged\n")
    (tmp_path / "b").write_text("new\n")
    g("add", "b")
    g("mv", "c", "c2")
    (tmp_path / "added").write_text("x")
    g("add", "added")
    (tmp_path / "[ab]").write_text("untracked")

    def split():
        return split_status(parse_name_status(g("status", "--porcelain", "-z"), porcelain=True))

    # not staged only: the file goes back to what is staged; a glob-like name removes only itself
    discard(str(tmp_path), [], split()[1])
    assert (tmp_path / "a").read_text() == "staged\n"
    assert not (tmp_path / "[ab]").exists() and (tmp_path / "b").read_text() == "new\n"
    # staged: back to HEAD, for edits, renames and new files
    (tmp_path / "a").write_text("unstaged\n")
    discard(str(tmp_path), *split())
    assert g("status", "--porcelain") == ""
    assert (tmp_path / "a").read_text() == "old\n" and (tmp_path / "c").exists()
    assert not (tmp_path / "c2").exists() and not (tmp_path / "added").exists()


@pytest.mark.parametrize("picked", [["edited"], ["moved"], ["removed"], ["deleted"], ["added"], ["[ab]"],
                                    ["edited", "moved", "removed", "deleted", "added", "[ab]"]])
def test_stash_push_takes_only_the_picked_files(tmp_path, picked):
    g = make_repo(tmp_path)
    repo = str(tmp_path)
    for name in ("edited", "old", "removed", "deleted", "a"):
        (tmp_path / name).write_text(name)
    g("add", "edited", "old", "removed", "deleted", "a")
    g("commit", "-qm", "files")
    (tmp_path / "edited").write_text("staged")
    g("add", "edited")
    (tmp_path / "edited").write_text("unstaged")
    g("mv", "old", "moved")
    g("rm", "-q", "removed")
    (tmp_path / "deleted").unlink()
    (tmp_path / "added").write_text("x")
    g("add", "added")
    (tmp_path / "[ab]").write_text("untracked")
    (tmp_path / "a").write_text("matches the glob [ab]")

    def split():
        return split_status(parse_name_status(g("status", "--porcelain=v1", "-z", "-uall"), porcelain=True))

    staged, unstaged = split()
    stash_push(repo, [f for f in staged + unstaged if f[1] in picked])
    left = {f[1] for part in split() for f in part}
    assert left == {"edited", "moved", "removed", "deleted", "added", "[ab]", "a"} - set(picked)
    assert len(stashes(repo)) == 1
    stash_apply(repo, stashes(repo)[0]["sha"])  # everything comes back
    assert {f[1] for part in split() for f in part} >= {"edited", "moved", "removed", "deleted", "added", "[ab]"}
    assert not any((tmp_path / name).exists() for name in ("old", "removed", "deleted"))
    assert (tmp_path / "edited").read_text() == "unstaged" and (tmp_path / "moved").read_text() == "old"


def test_stashes_list_apply_and_drop(tmp_path):
    g = make_repo(tmp_path)
    repo = str(tmp_path)
    head = g("rev-parse", "HEAD").strip()
    before = checkout_state(repo)
    assert stashes(repo) == []
    for name in ("one", "two"):
        (tmp_path / "f1").write_text(name)
        g("stash", "push", "-q", "-m", name)
    assert checkout_state(repo) != before
    one, two = g("rev-parse", "stash@{1}").strip(), g("rev-parse", "stash@{0}").strip()
    found = stashes(repo)
    assert [(c["sha"], c["parent"], c["subject"]) for c in found] == [(two, head, "On main: two"),
                                                                      (one, head, "On main: one")]
    stash_apply(repo, one)  # the older one, by id
    assert (tmp_path / "f1").read_text() == "one"
    assert len(stashes(repo)) == 2  # apply keeps the stash
    stash_drop(repo, one)
    assert [c["sha"] for c in stashes(repo)] == [two]
    try:
        stash_drop(repo, one)
        assert False, "dropping a stash that is gone must fail"
    except RuntimeError:
        pass
    assert [c["sha"] for c in stashes(repo)] == [two]


def test_push_args_and_rebase_targets(tmp_path):
    g = make_repo(tmp_path)
    repo = str(tmp_path)
    g("update-ref", "refs/remotes/origin/main", "HEAD")
    g("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    g("branch", "a-side")
    g("checkout", "-q", "-b", "feat")
    assert rebase_targets(repo) == ["refs/remotes/origin/main", "refs/heads/a-side", "refs/heads/main"]
    assert push_args(repo) == ["push", "-u", "origin", "HEAD"]
    g("config", "branch.feat.merge", "refs/heads/main")  # new branch still tracking origin/main
    assert push_args(repo) == ["push", "-u", "origin", "HEAD"]
    g("config", "branch.feat.merge", "refs/heads/feat")
    assert push_args(repo) == ["push"]
    assert not rebasing(repo)


def test_ai_input_has_the_staged_diff_only(tmp_path):
    g = make_repo(tmp_path)
    (tmp_path / "f1").write_text("staged change")
    g("add", "f1")
    (tmp_path / "f2").write_text("not staged change")
    text = ai_input(str(tmp_path))
    assert "c3\nc2\nc1" in text and "+staged change" in text
    assert "not staged change" not in text


def test_diff_tool_is_the_setting_then_git_then_meld(monkeypatch, tmp_path):
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setattr(git_ops, "find_meld", lambda: None)
    repo, python = str(tmp_path), sys.executable.replace("\\", "/")

    assert diff_tool(repo, "") is None
    assert diff_tool(repo, "no-such-program") is None
    assert diff_tool(repo, '"unbalanced') is None
    monkeypatch.setattr(git_ops, "find_meld", lambda: python)
    assert diff_tool(repo, "")[0] == f'--extcmd="{python}"'
    subprocess.run(["git", "-C", repo, "config", "diff.tool", "kdiff3"], check=True)
    assert diff_tool(repo, "") == ("--tool=kdiff3", None)
    option, argv = diff_tool(repo, f'"{python}" -I')
    assert option == f'--extcmd="{python}" -I' and argv[1:] == ["-I"]


@pytest.mark.skipif(sys.platform != "win32", reason="the handle is a Windows one")
def test_git_runs_when_the_app_has_an_invalid_stdin_handle(tmp_path):
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetStdHandle.restype = wintypes.HANDLE
    kernel32.SetStdHandle.argtypes = [wintypes.DWORD, wintypes.HANDLE]
    stdin = kernel32.GetStdHandle(-10)
    kernel32.SetStdHandle(-10, 0x7FFFFFF0)  # no handle of this process
    try:
        git_ops.git_run(str(tmp_path), "init", "-q")
        assert git_ops.git(str(tmp_path), "rev-parse", "--is-inside-work-tree").strip() == "true"
    finally:
        kernel32.SetStdHandle(-10, stdin)
