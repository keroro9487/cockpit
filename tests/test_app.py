import glob
import os
import re
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QAction, QDragMoveEvent, QDropEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QStyleOptionViewItem

from worktree_cockpit import crash, rename, routines, sessions, watch
from worktree_cockpit import window as main_window
from worktree_cockpit.cli import new as cli_new
from worktree_cockpit.cli import todo as cli_todo
from worktree_cockpit.git import pane as git_pane
from worktree_cockpit.terminal.console import Console
from worktree_cockpit.widgets import theme
from worktree_cockpit.widgets import todo as todo_panel
from worktree_cockpit.widgets.routines import TAG_ROLE, WHEN_ROLE, TagDelegate, WatchPanel, fill, table


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Keep the tests away from the real settings, requests and repository list."""

    class Ini(QSettings):  # QSettings.setPath() cannot move the Windows registry
        def __init__(self, organization, application):
            super().__init__(str(tmp_path / f"{organization}.{application}.ini"), QSettings.IniFormat)

    monkeypatch.setattr(main_window, "QSettings", Ini)
    monkeypatch.setattr(cli_new, "STATE", str(tmp_path / "state"))
    monkeypatch.setattr(cli_new, "REQUESTS", str(tmp_path / "state/requests"))
    monkeypatch.setattr(cli_new, "NOTES", str(tmp_path / "repos.md"))


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("entry, text", [
    ({"status": "waiting", "waitingFor": "input needed"}, "needs you: input needed"),
    ({"status": "busy"}, "working"),
    ({"status": "idle"}, "idle"),
    ({"status": "shell"}, "idle, shell running"),
    ({}, "starting"),
])
def test_status_label(entry, text):
    assert main_window.status_label(entry)[0] == text


def test_only_shell_running(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    (tmp_path / "sessions").mkdir()
    (tmp_path / "sessions/1.json").write_text('{"status": "shell"}')
    (tmp_path / "sessions/2.json").write_text('{"status": "busy"}')
    assert [sessions.only_shell_running(pid) for pid in (1, 2, 3)] == [True, False, False]


def test_git_panel_follows_repo_and_takes_no_shortcuts(app, tmp_path):
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    (tmp_path / "new.txt").write_text("x\n")
    panel = main_window.GitPanel()
    assert all(a.shortcut().isEmpty() for a in panel.findChildren(QAction))
    panel.set_repo(str(tmp_path))
    assert panel.log.topLevelItemCount() == 0  # set_repo() returned before git answered
    wait_for(app, lambda: panel.diff.header.text() == "new.txt")
    assert "Local changes" in panel.log.topLevelItem(0).text(1)
    panel.set_repo(None)
    assert panel.log.topLevelItemCount() == 0 and panel.files.topLevelItemCount() == 0


def wait_for(app, done):
    deadline = time.monotonic() + 30
    while not done() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert done()


def test_git_panel_poll_picks_up_a_change_in_the_background(app, tmp_path):
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    panel = main_window.GitPanel()
    panel.set_repo(str(tmp_path))
    wait_for(app, lambda: panel.shown_state)
    (tmp_path / "new.txt").write_text("x\n")
    panel.poll()
    assert panel.log.topLevelItemCount() == 0  # poll() returned before git answered
    wait_for(app, lambda: panel.log.topLevelItemCount() == 1)
    panel.set_repo(None)


def test_git_panel_does_not_poll_while_minimized(app, tmp_path):
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    panel = main_window.GitPanel()
    panel.set_repo(str(tmp_path))
    wait_for(app, lambda: panel.shown_state)
    (tmp_path / "new.txt").write_text("x\n")
    asked = []
    panel.watcher.run = lambda work, then: asked.append(work)
    panel.showMinimized()
    panel.poll()
    assert not asked
    panel.showNormal()
    panel.poll()
    assert asked
    panel.close()
    panel.set_repo(None)


def test_git_panel_stages_in_the_background_and_keeps_the_file(app, tmp_path):
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text("x\n")
    panel = main_window.GitPanel()
    panel.set_repo(str(tmp_path))
    wait_for(app, lambda: panel.diff.header.text() == "a.txt")
    panel.files.setCurrentItem(panel.files.topLevelItem(2))  # b.txt, under the section title
    wait_for(app, lambda: panel.diff.header.text() == "b.txt")
    panel.change_index(git_pane.stage, panel.selected("unstaged"))
    assert not panel.centralWidget().isEnabled() and not panel.commit_action.isEnabled()
    wait_for(app, lambda: panel.files.currentItem() and panel.files.currentItem().data(0, main_window.Qt.UserRole)[0] == "A")
    assert panel.files.currentItem().text(1) == "b.txt"
    assert panel.centralWidget().isEnabled() and panel.commit_action.isEnabled()
    panel.set_repo(None)


def test_header_follows_a_branch_switch_in_the_background(app, monkeypatch, tmp_path):
    repo = str(tmp_path / "fresh")
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    window = main_window.Cockpit()
    window.sessions = {repo: {"id": "1", "name": "A"}}
    window.current = repo
    window.follow(repo)
    assert window.header.text() == "fresh:main"
    subprocess.run(["git", "-C", repo, "symbolic-ref", "HEAD", "refs/heads/other"], check=True)
    window.refresh()
    wait_for(app, lambda: window.header.text() == "fresh:other")


def test_a_late_background_answer_does_not_undo_a_newer_one(app, monkeypatch, tmp_path):
    repo = str(tmp_path / "fresh")
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    window = main_window.Cockpit()
    window.sessions = {repo: {"id": "1", "name": "A"}}
    window.current = repo
    late = []
    monkeypatch.setattr(window.follower, "run", lambda work, then: late.append((then, work())))
    window.follow(repo, later=True)  # asked while on main, answered below
    subprocess.run(["git", "-C", repo, "symbolic-ref", "HEAD", "refs/heads/other"], check=True)
    window.follow(repo)
    then, found = late[0]
    then(found)
    assert window.header.text() == "fresh:other"


def test_header_warns_while_claude_is_in_another_checkout(app, monkeypatch, tmp_path):
    home, other = str(tmp_path / "home"), str(tmp_path / "other")
    for repo in (home, other):
        subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    os.mkdir(os.path.join(home, "sub"))
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    window = main_window.Cockpit()
    window.sessions = {home: {"id": "1", "name": "A"}}
    window.current = home
    for cwd, text in ((os.path.join(home, "sub"), "home:main"), (other, "home:main   \u26a0 now in other:main"),
                      (home, "home:main")):
        monkeypatch.setattr(window, "live", lambda path, cwd=cwd: {"cwd": cwd})
        window.follow(home)
        assert window.header.text() == text


def test_uncaught_errors_are_logged_and_told_only_at_startup(monkeypatch):
    told = []
    monkeypatch.setattr(crash, "tell", told.append)
    for started in (False, True):
        monkeypatch.setattr(crash, "started", started)
        try:
            raise ValueError(f"started={started}")
        except ValueError:
            crash.on_error(*sys.exc_info())
    with open(crash.log_path(), encoding="utf-8") as f:
        log = f.read()
    assert "ValueError: started=False" in log and "ValueError: started=True" in log
    assert len(told) == 1 and "started=False" in told[0]


def test_sessions_are_kept_and_nothing_runs_until_picked(app, monkeypatch, tmp_path):
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    first = main_window.Cockpit()
    first.sessions = {"/tmp/b": {"id": "2", "name": "B"}, "/tmp/a": {"id": "1", "name": "A"}}
    first.save()
    first.settings.sync()
    window = main_window.Cockpit()
    assert [window.list.item(i).text() for i in range(window.list.count())] == [
        "Ask\nside chat · closed", "B\nb · closed", "A\na · closed"]
    assert window.current is None and not window.terminals
    window.remove("/tmp/b")
    assert list(window.sessions) == ["/tmp/a"] and window.list.count() == 2


def test_sessions_of_tasks_have_their_own_section(app, monkeypatch):
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    window = main_window.Cockpit()
    texts = lambda: [window.list.item(i).text().partition("\n")[0] for i in range(window.list.count())]
    window.sessions = {"/tmp/t": {"id": "1", "name": "T", "task": 1}, "/tmp/a": {"id": "2", "name": "A"}}
    window.refresh()
    window.sessions["/tmp/b"] = {"id": "3", "name": "B"}
    window.refresh()
    assert texts() == ["Ask", "A", "B", "DELEGATED", "T"]
    shown = []
    monkeypatch.setattr(window, "select", shown.append)
    window.current = "/tmp/b"
    window.list.setCurrentRow(2)
    window.step_session(1)
    assert shown == ["/tmp/t"]  # not the title
    window.current = None
    window.remove("/tmp/t")
    window.refresh()
    assert texts() == ["Ask", "A", "B"]


def test_resume_only_a_conversation_that_exists(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # what Windows reads
    assert main_window.claude_argv("x", "n")[1] == "--session-id"
    (tmp_path / ".claude/projects/p").mkdir(parents=True)
    (tmp_path / ".claude/projects/p/x.jsonl").write_text("")
    argv = main_window.claude_argv("x", "n", "hi")
    assert argv[:6] == ["claude", "--resume", "x", "--name", "n", "--append-system-prompt"]
    assert f"{sessions.script_command('cli/new.py')} --list" in argv[6] and "{" not in argv[6]
    assert argv[7:] == ["--", "hi"]


def test_repo_without_commits_runs_in_its_own_folder(app, monkeypatch, tmp_path):
    repo = str(tmp_path / "fresh")
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(main_window.Cockpit, "select", lambda self, path, prompt="": None)

    window = main_window.Cockpit()
    window.open_new_session()
    window.form.select_repo(repo)
    window.start_from_form()
    assert window.sessions[repo]["name"] == "fresh:main" and not window.new_dialog.isVisible()


def test_a_session_name_follows_the_checked_out_branch(tmp_path):
    repo = str(tmp_path / "fresh")
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    subprocess.run(["git", "-C", repo, "symbolic-ref", "HEAD", "refs/heads/feat/x"], check=True)
    assert sessions.current_name("fresh:main", repo) == "fresh:feat/x"
    for own in ("fresh:fix the login", "other:main", "my session"):  # named by the user
        assert sessions.current_name(own, repo) == own


def test_an_existing_session_is_offered_instead_of_a_new_one(app, monkeypatch, tmp_path):
    repo = str(tmp_path / "fresh")
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(main_window.Cockpit, "select", lambda self, path, prompt="": None)
    window = main_window.Cockpit()
    window.form.select_repo(repo)
    assert window.new_button.text() == "New Session"
    window.start_from_form()
    assert window.new_button.text() == "Go to Session"
    window.form.branch.setCurrentText("other")
    assert window.new_button.text() == "New Session"

    window.new_session(repo, "", "fix it")
    assert window.statusBar().currentMessage().endswith("not sent: fix it")

    window.form.branch.setCurrentText("")
    window.remove(next(iter(window.sessions)))
    assert window.new_button.text() == "New Session"


@pytest.mark.parametrize("seconds, text", [(59, ""), (240, " · 4m"), (3900, " · 1h 5m")])
def test_age_label(seconds, text):
    assert main_window.age_label(seconds) == text


@pytest.fixture
def two(app, monkeypatch, tmp_path):
    """A window with two sessions whose Claude status the test sets."""
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    status = {"/tmp/a": "busy", "/tmp/b": "busy"}
    monkeypatch.setattr(main_window.Cockpit, "live", lambda self, path: {"status": status.get(path)})
    window = main_window.Cockpit()
    window.sessions = {path: {"id": path, "name": path} for path in status}
    window.refresh()
    return window, status


def test_flash_when_a_session_needs_you_or_finishes(two, monkeypatch):
    window, status = two
    flashes = []
    monkeypatch.setattr(main_window.QApplication, "alert", lambda *a: flashes.append(1))
    for state, total in (("waiting", 1), ("waiting", 1), ("busy", 1), ("idle", 2)):
        status["/tmp/a"] = state
        window.refresh()
        assert len(flashes) == total


def test_commands_are_sent_only_to_an_idle_claude(two, monkeypatch):
    window, status = two
    sent = []
    pty = SimpleNamespace(input=sent.append, exited=False)
    window.terminals["/tmp/a"] = terminal = main_window.QWidget()
    terminal.pty = pty
    window.tabs_of("/tmp/a").addTab(terminal, "Claude")
    window.current = "/tmp/a"
    monkeypatch.setattr(main_window.QTimer, "singleShot", lambda ms, context, run: run())
    compact, clear = window.command_buttons

    for state in ("busy", "waiting"):
        status["/tmp/a"] = state
        window.refresh()
        assert not clear.isEnabled() and not window.commit_button.isEnabled()
        window.send_command("/clear")
    assert not sent

    status["/tmp/a"] = "idle"
    window.refresh()
    compact.click()
    clear.click()
    assert sent == ["\x15/compact", "\r", "\x15/clear", "\r"]

    assert window.git.findChild(main_window.QToolBar).actions()[0] is window.commit_button


@pytest.mark.parametrize("model", ["", "haiku"])
def test_ai_commit_leaves_the_chat_alone(two, monkeypatch, model):
    window, status = two
    sent, started, shown = [], [], []
    def run(title, cwd, argv, then, about=""):
        task = window.tasks_strip.start(title, about)
        started.append((cwd, argv, lambda code, out: (window.tasks_strip.stop(task, not code), then(code, out))))
        return task

    monkeypatch.setattr(window, "run", run)
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda parent, title, text: shown.append(text))
    window.terminals["/tmp/a"] = chat = main_window.QWidget()
    chat.pty = SimpleNamespace(input=sent.append, exited=False)
    window.tabs_of("/tmp/a").addTab(chat, "Claude")
    window.current = "/tmp/a"
    status["/tmp/a"] = "idle"
    window.refresh()
    window.settings.setValue("commit_model", model)
    monkeypatch.setattr(main_window, "has_transcript", lambda session_id: True)

    window.commit_button.trigger()
    window.refresh()
    assert not window.commit_button.isEnabled()  # until it is done
    assert window.commit_button.text() == "Committing… 0:00" and "AI Commit" in window.tasks_strip.text()
    window.statusBar().showMessage("something else")  # does not replace the task
    assert not window.tasks_strip.isHidden()
    (cwd, argv, then), = started
    assert cwd == "/tmp/a" and argv[:3] == ["claude", "-p", main_window.COMMIT_PROMPT]
    assert (argv[argv.index("--model") + 1] if "--model" in argv else "") == model and "--fork-session" in argv
    assert not sent and window.tabs_of("/tmp/a").count() == 1

    then(0, "Committed abc123")
    assert shown == ["Committed abc123"] and window.commit_button.isEnabled()
    assert window.commit_button.text() == "AI Commit" and window.tasks_strip.isHidden()


def test_git_commands_show_in_the_status_strip(two, monkeypatch, tmp_path):
    window, _ = two
    warned = []
    monkeypatch.setattr(git_pane.QMessageBox, "warning", lambda parent, title, text: warned.append(title))

    window.git.run_git("Push", str(tmp_path), ["push"])  # not a repository: fails
    assert "Push" in window.tasks_strip.text() and not window.tasks_strip.isHidden()
    wait_for(QApplication.instance(), lambda: warned)
    assert window.tasks_strip.isHidden()


def test_a_failed_search_leaves_nothing_in_the_status_strip(two, monkeypatch):
    window, _ = two
    warned = []
    monkeypatch.setattr(main_window.QMessageBox, "warning", lambda parent, title, text: warned.append(text))
    monkeypatch.setattr(window.finder, "run", lambda work, then: then(work()))

    window.look(window.finder, "Looking", lambda: 1 / 0, lambda result: None)
    assert warned == ["division by zero"] and window.tasks_strip.isHidden()


def test_keys_move_between_sessions(two):
    window, status = two
    window.select("/tmp/a")
    window.step_session(-1)
    assert window.current == main_window.ASK
    window.step_session(-1)
    assert window.current == "/tmp/b"
    window.next_waiting()
    assert window.current == "/tmp/b"
    status["/tmp/a"] = "waiting"
    window.next_waiting()
    assert window.current == "/tmp/a"


def test_suggested_session_starts_once_without_asking(app, monkeypatch, tmp_path, capsys):
    repo = str(tmp_path / "work/fresh")
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    started = []
    monkeypatch.setattr(main_window.Cockpit, "select", lambda self, path, prompt="": started.append((path, prompt)))
    main_window.QSettings("worktree_cockpit", "cockpit").setValue("repos", [repo])
    window = main_window.Cockpit()

    cli_new.main(["--list"])
    assert repo in capsys.readouterr().out
    cli_new.main(["--repo", "fresh", "--prompt", "fix\n  it"])

    window.take_request()
    window.take_request()
    assert started == [(repo, "fix it")]


@pytest.mark.parametrize("args", [["--repo", "nowhere"], ["--repo", ".", "--branch", "a b"]])
def test_bad_suggestion_is_refused(args):
    with pytest.raises(SystemExit) as refused:
        cli_new.main(args)
    assert refused.value.code
    assert not glob.glob(cli_new.REQUESTS + "/*")


@pytest.mark.parametrize("answer, closes", [("No", False), ("Yes", True)])
def test_close_asks_while_claude_is_not_finished(two, monkeypatch, answer, closes):
    window, _ = two
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a: getattr(main_window.QMessageBox, answer))
    assert window.close() is closes


@pytest.mark.parametrize("answer, restarts", [("Yes", True), ("No", False)])
def test_restart_starts_the_app_again_unless_quitting_is_refused(two, monkeypatch, answer, restarts):
    window, _ = two
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a: getattr(main_window.QMessageBox, answer))
    started = []
    monkeypatch.setattr(main_window.QProcess, "startDetached", lambda *a: started.append(a))
    window.restart()
    package = os.path.dirname(main_window.__file__)
    assert started == ([(sys.executable, [package, *sys.argv[1:]])] if restarts else [])


def test_side_chat_starts_on_click_and_is_resumed(app, monkeypatch, tmp_path):
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(main_window, "ASK_DIR", str(tmp_path / "ask"))
    started = []

    class Fake(main_window.QWidget):
        def __init__(self, cwd, argv):
            super().__init__()
            started.append((cwd, argv[2]))
            self.pty = type("P", (), {"exited": False, "pid": 7, "alt_key": type("S", (), {"connect": print}),
                                     "zoomed": type("S", (), {"connect": print})})

        def dispose(self):
            self.deleteLater()

    monkeypatch.setattr(main_window, "Terminal", Fake)
    window = main_window.Cockpit()
    assert not started
    window.list.setCurrentRow(0)
    window.list.itemClicked.emit(window.list.item(0))
    assert started == [(str(tmp_path / "ask"), window.ask_id)]
    assert window.git.isHidden() and window.header.text() == "Ask" and not window.commit_button.isEnabled()
    window.others = [{"pid": 7, "status": "busy"}]
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a: main_window.QMessageBox.No)
    assert not window.close()
    window.terminals[main_window.ASK].pty.exited = True
    window.list.itemClicked.emit(window.list.item(0))
    assert len(started) == 2
    window.show_session(None)
    assert not window.git.isHidden()
    window.settings.sync()
    assert main_window.Cockpit().ask_id == window.ask_id


def test_todo_list_is_shared_by_app_and_claude(app, capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # in no repository, as the panel is
    panel = main_window.TodoPanel()
    panel.entry.setText("  write   tests ")
    panel.add()
    cli_todo.main(["add", "review PR"])
    panel.load()
    assert [panel.list.item(i).text() for i in range(panel.list.count())] == ["", "write tests", "review PR"]

    panel.list.item(2).setText("review the PR")
    panel.toggle_done(panel.list.item(1))
    capsys.readouterr()
    cli_todo.main(["list"])
    assert capsys.readouterr().out == "Backlog:\n  2 [ ] review the PR\nDone:\n  1 [x] write tests\n"
    assert panel.list.item(3).font().strikeOut()

    panel.toggle_star(panel.list.item(1))
    assert panel.list.item(1).data(main_window.Qt.BackgroundRole) == main_window.QColor(main_window.theme.current.star_bg)
    assert panel.list.item(1).text() == "review the PR"  # the star is only drawn
    capsys.readouterr()
    cli_todo.main(["list"])
    assert "  2 [ ] ★ review the PR\n" in capsys.readouterr().out
    cli_todo.main(["unstar", "2"])
    panel.load()
    assert panel.list.item(1).data(main_window.Qt.BackgroundRole) is None
    cli_todo.main(["star", "2"])

    assert [panel.list.item(i).data(main_window.Qt.UserRole) for i in range(4)] == [None, 2, None, 1]  # done ones below
    panel.delete(panel.list.item(2))  # the separator is not a task
    assert panel.list.count() == 4

    panel.delete(panel.list.item(3))
    cli_todo.main(["done", "2"])
    panel.load()
    assert panel.list.count() == 2 and panel.list.item(1).data(todo_panel.DONE_ROLE)
    with pytest.raises(SystemExit):
        cli_todo.main(["rm", "1"])


def test_todo_list_per_repository(app, capsys, monkeypatch, tmp_path):
    main, worktree = str(tmp_path / "main"), str(tmp_path / "worktree")
    subprocess.run(["git", "init", "-q", main], check=True)
    subprocess.run(["git", "-C", main, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty",
                    "-m", "a"], check=True)
    subprocess.run(["git", "-C", main, "worktree", "add", "-q", "-b", "side", worktree], check=True)
    cli_todo.add("elsewhere", "")
    monkeypatch.chdir(worktree)
    cli_todo.main(["add", "here"])
    assert capsys.readouterr().out == "Backlog:\n  2 [ ] here\n"
    with pytest.raises(SystemExit):
        cli_todo.main(["rm", "1"])  # another list's task

    panel = main_window.TodoPanel()
    panel.list.setCurrentRow(0)
    panel.set_repo(cli_todo.repo_of(main))
    assert [panel.list.item(i).text() for i in range(panel.list.count())] == ["", "here", "", ""]  # Backlog, To do, In Progress
    assert panel.list.currentItem() is None


def test_todo_drag_and_star_click(app):
    for text in ("a", "b", "c"):
        cli_todo.add(text, "")
    panel = main_window.TodoPanel()
    texts = lambda: [panel.list.item(i).text() for i in range(1, panel.list.count())]  # below the separator
    panel.list.drop_at(panel.list.item(3), 0)
    assert texts() == ["c", "a", "b"]
    panel.list.drop_at(panel.list.item(1), 4)
    assert texts() == ["a", "b", "c"]

    panel.resize(300, 300)
    panel.show()
    delegate, index = panel.list.itemDelegate(), panel.list.indexFromItem(panel.list.item(2))
    option = QStyleOptionViewItem()
    panel.list.initViewItemOption(option)  # as the view fills it: a hand-made one puts the star elsewhere
    option.widget, option.rect = panel.list, panel.list.visualItemRect(panel.list.item(2))
    pos = delegate.star_rect(option, index).center()
    for starred in (True, False):
        QTest.mouseClick(panel.list.viewport(), main_window.Qt.LeftButton, pos=pos)
        assert cli_todo.load()[1].get("star") is starred


def test_todo_cards_have_buttons_to_give_and_review(app, monkeypatch):
    for text in ("new", "reviewed", "busy", "untracked", "finished"):
        cli_todo.add(text, "one")
    first, reviewed, busy, untracked, finished = [t["id"] for t in cli_todo.tasks("one")]
    cli_todo.update(reviewed, state="review", session="there", report="all done")
    cli_todo.update(busy, state="working")
    cli_todo.update(untracked, session="somewhere")
    cli_todo.update(finished, done=True)
    panel = todo_panel.TodoPanel()
    panel.set_repo("one")
    panel.resize(300, 500)
    panel.show()
    accepted, shown, abandoned = [], [], []
    panel.accept.connect(accepted.append)
    panel.abandon.connect(abandoned.append)
    panel.go.connect(shown.append)

    def row(number):
        return next(panel.list.item(i) for i in range(panel.list.count())
                    if panel.list.item(i).data(main_window.Qt.UserRole) == number)

    assert {n: row(n).data(todo_panel.ACTION_ROLE) for n in (first, reviewed, busy, untracked, finished)} == {
        first: ["Move to To do"], reviewed: ["Review", "Abandon"], busy: ["Stop", "Abandon"], untracked: [],
        finished: []}

    def click(number, label):
        option = QStyleOptionViewItem()
        panel.list.initViewItemOption(option)
        option.widget, option.rect = panel.list, panel.list.visualItemRect(row(number))
        button = panel.list.itemDelegate().button_rects(option, panel.list.indexFromItem(row(number)))[label]
        assert option.rect.contains(button)
        QTest.mouseClick(panel.list.viewport(), main_window.Qt.LeftButton, pos=button.center())
        app.processEvents()

    click(reviewed, "Abandon")
    click(busy, "Abandon")
    assert abandoned == [reviewed, busy] and shown == []
    click(reviewed, "Review")
    assert shown == ["there"] and accepted == []
    next(b for b in panel.report.buttons() if b.text() == "Accept").click()  # it is in the report instead
    assert accepted == [reviewed]
    click(first, "Move to To do")
    assert cli_todo.tasks("one")[0]["state"] == "queued"
    click(first, "Back to Backlog")
    assert cli_todo.tasks("one")[0]["state"] == ""
    is_done = lambda: next(t for t in cli_todo.tasks("one") if t["id"] == untracked)["done"]
    panel.activateWindow()  # the report box took the focus, and Space works only on the focused list
    panel.list.setFocus()
    app.processEvents()
    panel.list.setCurrentItem(row(untracked))
    QTest.keyClick(panel.list, main_window.Qt.Key_Space)
    assert is_done()

    class Menu(QMenu):
        def exec(self, pos):
            actions = {a.text(): a for a in self.actions()}
            assert "Mark done" not in actions and "Move to To do" not in actions
            actions["Undo"].trigger()

    monkeypatch.setattr(todo_panel, "QMenu", Menu)
    panel.menu(panel.list.visualItemRect(row(untracked)).center())
    assert not is_done()
    assert panel.list.state() != todo_panel.QAbstractItemView.EditingState


def test_todo_card_buttons_never_cover_the_text(app):
    cli_todo.add("todo task 的按紐有時會 overlapp 而且不好按到，尤其是 review，我們應該要重新設計 UI " * 2, "one")
    cli_todo.update(cli_todo.tasks("one")[0]["id"], state="review")
    panel = todo_panel.TodoPanel()
    panel.set_repo("one")
    panel.show()
    item, delegate = panel.list.item(1), panel.list.itemDelegate()  # below its separator
    for width in (420, 240, 180, 420):  # only the width changes, and the card's height must follow
        panel.resize(width, 500)
        app.processEvents()
        option = QStyleOptionViewItem()
        panel.list.initViewItemOption(option)
        option.widget, option.rect = panel.list, panel.list.visualItemRect(item)
        card = delegate.placed(option, panel.list.indexFromItem(item))
        review = card.buttons["Review"]
        for rect in (review, card.label):
            assert option.rect.contains(rect) and not rect.intersects(card.text_rect)
        assert not card.label.intersects(review)
        assert option.rect.height() == delegate.sizeHint(option, panel.list.indexFromItem(item)).height()


def test_todo_tasks_a_session_is_on_have_their_own_section(app):
    for text in ("a", "b", "c", "d", "e"):
        cli_todo.add(text, "one")
    cli_todo.update(2, state="working")
    cli_todo.update(3, state="queued")
    cli_todo.update(4, state="review")
    cli_todo.update(5, done=True)
    panel = main_window.TodoPanel()
    panel.set_repo("one")

    def rows():
        items = [panel.list.item(i) for i in range(panel.list.count())]
        return [item.data(todo_panel.SECTION_ROLE) if item.data(main_window.Qt.UserRole) is None else item.text()
                for item in items]

    assert rows() == ["Backlog", "a", "To do", "c", "In Progress", "b", "d", "Done", "e"]
    panel.list.drop_at(panel.list.item(6), 1)  # d, dragged up to a: it stays in progress, before b
    assert rows() == ["Backlog", "a", "To do", "c", "In Progress", "d", "b", "Done", "e"]
    panel.list.drop_at(panel.list.item(1), 3)  # a, from the backlog to before c: the first to be picked up
    assert rows() == ["Backlog", "To do", "a", "c", "In Progress", "d", "b", "Done", "e"]
    assert next(t for t in cli_todo.load() if t["id"] == 1)["state"] == "queued"
    panel.list.drop_at(panel.list.item(3), 0)  # c, onto the separator of the empty backlog
    assert rows() == ["Backlog", "c", "To do", "a", "In Progress", "d", "b", "Done", "e"]
    panel.list.drop_at(panel.list.item(3), 2)  # to the end of the backlog
    assert rows() == ["Backlog", "c", "a", "To do", "In Progress", "d", "b", "Done", "e"]
    panel.list.drop_at(panel.list.item(1), 4)  # to the empty To do
    assert rows() == ["Backlog", "a", "To do", "c", "In Progress", "d", "b", "Done", "e"]
    cli_todo.update(1, session="untracked")
    panel.load()
    panel.list.drop_at(panel.list.item(1), 3)  # a drag must not drop the session it still has
    assert rows()[1] == "a" and next(t for t in cli_todo.load() if t["id"] == 1)["session"] == "untracked"


def test_todo_dragging_to_in_progress_starts_a_task(app):
    for text in ("a", "b", "c"):
        cli_todo.add(text, "one")
    cli_todo.update(2, state="queued")
    cli_todo.update(3, session="untracked")
    panel = todo_panel.TodoPanel()
    panel.set_repo("one")
    panel.resize(300, 600)
    panel.show()
    started = []
    panel.start_now.connect(lambda: started.append(True))
    task = lambda number: next(t for t in cli_todo.load() if t["id"] == number)

    def find(role, value):
        return next(panel.list.item(i) for i in range(panel.list.count()) if panel.list.item(i).data(role) == value)

    def drag(number):  # onto the upper half of the In Progress separator, which is there with nothing in it
        panel.list.setCurrentItem(find(main_window.Qt.UserRole, number))
        rect = panel.list.visualItemRect(find(todo_panel.SECTION_ROLE, "In Progress"))
        event = QDropEvent(QPointF(rect.center().x(), rect.top() + 1), main_window.Qt.MoveAction, QMimeData(),
                           main_window.Qt.LeftButton, main_window.Qt.NoModifier)
        panel.list.dropEvent(event)
        app.processEvents()

    for number in (1, 2):  # from the backlog, and from To do
        drag(number)
        assert task(number)["state"] == "queued" and task(number)["now"]
    assert len(started) == 2
    drag(3)  # a drag must not drop the session it still has
    assert task(3)["session"] == "untracked" and not task(3).get("state") and len(started) == 2


def drop_on(target, source, row):
    """Drop the current task of source on that row of target, as a drag with the mouse ends."""
    rect = target.visualItemRect(target.item(row)) if row < target.count() else None
    pos = QPointF(rect.center()) if rect else QPointF(20, target.viewport().height() - 5)

    class Drop(QDropEvent):
        def source(self):
            return source

    mime = QMimeData()  # the event does not keep it alive
    target.dropEvent(Drop(pos, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier))


def test_board_has_a_column_for_each_section_to_drag_between(app):
    for text in ("a", "b", "c", "d"):
        cli_todo.add(text, "one")
    cli_todo.update(3, state="review", session="there")
    cli_todo.update(4, done=True)
    board = todo_panel.TodoPanel([(section,) for section in todo_panel.SECTIONS])
    board.set_repo("one")
    board.resize(1200, 600)
    board.show()
    app.processEvents()
    started = []
    board.start_now.connect(lambda: started.append(True))
    backlog, todo, progress, done = board.lists

    def texts():
        return [[widget.item(i).text() for i in range(1, widget.count())] for widget in board.lists]  # below the title

    assert texts() == [["a", "b"], [], ["c"], ["d"]]

    mime = QMimeData()  # the event does not keep it alive

    def takes(source):
        class Move(QDragMoveEvent):
            def source(self):
                return source

        event = Move(QPoint(20, 300), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
        todo.dragMoveEvent(event)
        return event.isAccepted()

    other = todo_panel.TodoPanel()
    assert takes(backlog) and not takes(other.list)  # the other list may be another repository's
    backlog.setCurrentItem(backlog.item(2))
    drop_on(todo, backlog, 9)  # the empty space of an empty column
    assert texts() == [["a"], ["b"], ["c"], ["d"]]
    todo.setCurrentItem(todo.item(1))
    drop_on(backlog, todo, 0)  # on the title: to the top
    assert texts() == [["b", "a"], [], ["c"], ["d"]]
    progress.setCurrentItem(progress.item(1))
    for column in (backlog, todo, done):  # its state keeps it where it is
        drop_on(column, progress, 9)
    assert texts() == [["b", "a"], [], ["c"], ["d"]]
    backlog.setCurrentItem(backlog.item(2))
    drop_on(progress, backlog, 9)
    app.processEvents()
    assert started and next(t for t in cli_todo.load() if t["id"] == 1)["now"]


def test_board_takes_the_place_of_the_session_until_one_is_picked(app, monkeypatch, tmp_path):
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(main_window.Cockpit, "repo_key", lambda self, path: "one")
    cli_todo.add("later", "one")
    cli_todo.add("now", "one")
    cli_todo.update(2, state="ask", session="gone")
    window = main_window.Cockpit()
    window.sessions["gone"] = {"id": "x", "name": "one:x"}  # its folder is not there, so no Claude is started
    window.refresh()
    window.show()
    window.select("gone")
    low = window.todos.list
    assert [low.item(i).text() for i in range(low.count())] == ["", "", "now"]  # To do and In Progress only
    assert window.todos.switch_button.text() == "Open board · 1 in backlog"
    assert not window.on_board()

    window.todos.switch_button.click()
    assert window.on_board() and window.board.isVisible() and window.board_action.isChecked()
    window.board.switch_button.click()
    assert not window.on_board() and not window.board_action.isChecked()
    window.board_action.trigger()
    assert window.on_board()

    window.board.finish(1)  # a change on the one shows on the other at once
    assert window.todos.switch_button.text() == "Open board"
    window.todos.entry.setText("new")
    window.todos.add()
    assert window.board.lists[0].item(1).text() == "new"

    window.board.open_task(2)  # Answer: to its session
    assert not window.on_board() and window.current == "gone"
    for panel, column in ((window.board, 2), (window.todos, 0)):  # so does a click on the text of its card
        window.show_board(panel is window.board)
        window.show_session(None)
        panel.set_repo("one")
        app.processEvents()
        widget = panel.lists[column]
        item = next(widget.item(i) for i in range(widget.count()) if widget.item(i).text() == "now")
        pos = widget.visualItemRect(item).topLeft() + QPoint(60, 14)
        QTest.mouseClick(widget.viewport(), main_window.Qt.LeftButton, pos=pos)
        app.processEvents()
        assert not window.on_board() and window.current == "gone"
    QTest.mouseDClick(widget.viewport(), main_window.Qt.LeftButton, pos=pos)  # beside the session it still edits
    app.processEvents()
    assert widget.state() == widget.State.EditingState
    widget.closePersistentEditor(item)
    widget.setCurrentItem(None)
    window.show_board(True)
    window.remove("gone")  # as Abandon does: the board stays, with its list
    assert window.on_board() and window.board.repo == "one" and window.current is None
    window.close()


def test_a_task_started_in_the_background_leaves_the_board_open(app, monkeypatch, tmp_path):
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(main_window.Cockpit, "repo_key", lambda self, path: "two")
    shown = []
    monkeypatch.setattr(main_window.Cockpit, "show_session", lambda self, path, prompt="": shown.append(path))
    cli_todo.add("fix", "two")
    window = main_window.Cockpit()
    window.board.set_repo("one")
    window.show_board(True)
    window.start_claude("two", "fix", str(tmp_path), "fix", 1, background=True)
    assert shown and window.on_board() and window.board.repo == "one"
    window.start_claude("two", "fix", str(tmp_path), "fix", 1)  # asked for by the user
    assert not window.on_board()


def test_font_setting_is_kept_on_ok_and_restored_on_cancel(app, monkeypatch, tmp_path):
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(main_window.Terminal, "font_choice", main_window.Terminal.font_choice)
    monkeypatch.setattr(main_window.DiffView, "font_choice", main_window.DiffView.font_choice)
    monkeypatch.setattr(main_window.GitPanel, "font_size", main_window.GitPanel.font_size)
    main_window.theme.apply(app)  # its style sheet changes how a font reaches the widgets of a pane
    window = main_window.Cockpit()
    for answer, size in ((main_window.QDialog.Accepted, 20), (main_window.QDialog.Rejected, 30)):
        def fill(dialog, size=size, answer=answer):
            dialog.size.setValue(size)
            dialog.diff_size.setValue(size - 8)
            dialog.git_size.setValue(size - 6)
            return answer

        monkeypatch.setattr(main_window.SettingsDialog, "exec", fill)
        window.edit_settings()
    assert main_window.Terminal.font_choice[1] == 20
    assert int(window.settings.value("font_size")) == 20
    assert window.git.diff.left.font().pixelSize() == 12
    assert int(window.settings.value("diff_font_size")) == 12
    for widget in (window.git.log, window.git.log.header(), window.git.files, window.git.details):
        assert widget.font().pixelSize() == 14
    assert int(window.settings.value("git_font_size")) == 14


def test_terminal_image_is_kept_on_ok_and_restored_on_cancel(app, monkeypatch, tmp_path):
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(main_window.Terminal, "picture_choice", main_window.Terminal.picture_choice)
    window = main_window.Cockpit()
    for answer, name, opacity in ((main_window.QDialog.Accepted, "a.png", 35),
                                  (main_window.QDialog.Rejected, "b.png", 60)):
        def fill(dialog, name=name, opacity=opacity, answer=answer):
            dialog.image.line.setText(str(tmp_path / name))
            dialog.opacity.setValue(opacity)
            return answer

        monkeypatch.setattr(main_window.SettingsDialog, "exec", fill)
        window.edit_settings()
    assert main_window.Terminal.picture_choice == (str(tmp_path / "a.png"), 35)
    assert window.settings.value("terminal_image") == str(tmp_path / "a.png")
    assert int(window.settings.value("terminal_image_opacity")) == 35


def test_image_opacity_is_enabled_only_with_an_image(app):
    for image in ("", "a.png"):
        dialog = main_window.SettingsDialog(None, "monospace", 14, 14, 14, None, "", {}, main_window.theme.NAMES[0], print,
                                            picture=(image, 20))
        assert dialog.opacity.isEnabled() == bool(image)
        dialog.image.line.setText("b.png")
        assert dialog.opacity.isEnabled()
        dialog.image.line.clear()
        assert not dialog.opacity.isEnabled()


def test_ctrl_wheel_changes_the_font_of_the_pane_under_the_mouse(app, monkeypatch):
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(main_window.Terminal, "font_choice", ("Consolas", 16))
    monkeypatch.setattr(main_window.DiffView, "font_choice", main_window.DiffView.font_choice)
    monkeypatch.setattr(main_window.GitPanel, "font_size", main_window.GitPanel.font_size)
    main_window.theme.apply(app)
    window = main_window.Cockpit()
    git, diff = main_window.GitPanel.font_size, main_window.DiffView.font_choice[1]

    def wheel(widget, turn, keys=main_window.Qt.ControlModifier):
        point = QPointF(5, 5)
        app.sendEvent(widget, QWheelEvent(point, point, QPoint(), QPoint(0, turn), main_window.Qt.NoButton, keys,
                                          main_window.Qt.NoScrollPhase, False))

    wheel(window.git.log.viewport(), 120)
    wheel(window.git.log.viewport(), 120, main_window.Qt.NoModifier)  # scrolls only
    assert window.git.log.font().pixelSize() == git + 1
    assert int(window.settings.value("git_font_size")) == git + 1

    wheel(window.git.diff.right.viewport(), -120)
    assert window.git.diff.right.font().pixelSize() == diff - 1
    assert int(window.settings.value("diff_font_size")) == diff - 1
    assert main_window.GitPanel.font_size == git + 1

    window.zoom_font("font_size", 100)  # what a terminal reports, held within the range of the settings
    assert main_window.Terminal.font_choice[1] == 40
    assert int(window.settings.value("diff_font_size")) == diff - 1


@pytest.mark.parametrize("seen, pushed", [(True, True), (False, False)])
def test_push_offers_force_on_default_branch(app, monkeypatch, tmp_path, seen, pushed):
    """A rewritten main can be forced over origin's, unless origin has commits this branch never had."""
    def g(repo, *args):
        return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    origin, work, other = tmp_path / "origin.git", tmp_path / "work", tmp_path / "other"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    g(work, "remote", "add", "origin", str(origin))
    g(work, "commit", "-q", "--allow-empty", "-m", "first")
    g(work, "push", "-q", "-u", "origin", "main")
    if not seen:
        subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True)
        g(other, "commit", "-q", "--allow-empty", "-m", "theirs")
        g(other, "push", "-q")
        g(work, "fetch", "-q")
    g(work, "commit", "-q", "--amend", "--allow-empty", "-m", "rewritten")
    remote = g(origin, "rev-parse", "main")

    asked, warned = [], []

    def click_force(box):
        asked.append(box.text())
        next(b for b in box.buttons() if b.text() == "Force Push").click()

    monkeypatch.setattr(git_pane.QMessageBox, "exec", click_force)
    monkeypatch.setattr(git_pane.QMessageBox, "warning", lambda parent, title, text: warned.append(text))
    panel = main_window.GitPanel()
    panel.set_repo(str(work))
    panel.push()
    deadline = time.monotonic() + 30
    while not (warned or g(origin, "rev-parse", "main") != remote) and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.05)
    panel.set_repo(None)

    assert len(asked) == 1 and "default branch" in asked[0]
    assert (g(origin, "rev-parse", "main") == g(work, "rev-parse", "main")) is pushed
    assert bool(warned) is not pushed


def test_worktree_folder_is_asked_for_once(app, monkeypatch, tmp_path):
    repo, folder = str(tmp_path / "proj"), str(tmp_path / "trees")
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    window = main_window.Cockpit()
    asked, created = [], []
    answers = iter(["", folder])
    monkeypatch.setattr(main_window.QFileDialog, "getExistingDirectory", lambda *a: asked.append(1) or next(answers))
    monkeypatch.setattr(window, "run", lambda title, cwd, argv, then: created.append(argv))

    window.new_session(repo, "one")  # cancelled
    assert not created
    window.new_session(repo, "two")
    window.new_session(repo, "three")
    assert len(asked) == 2
    assert [argv[-1] for argv in created] == [main_window.os.path.join(folder, "proj", b) for b in ("two", "three")]


def test_theme_is_previewed_kept_on_ok_and_restored_on_cancel(app, monkeypatch):
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    window = main_window.Cockpit()
    theme = main_window.theme
    for answer, name, after in ((main_window.QDialog.Accepted, "Nord", "Nord"),
                                (main_window.QDialog.Rejected, "Dracula", "Nord")):
        def fill(dialog, name=name, answer=answer):
            dialog.theme.setCurrentText(name)
            assert theme.current == theme.from_base16(theme.SCHEMES[name])  # at once
            return answer

        monkeypatch.setattr(main_window.SettingsDialog, "exec", fill)
        window.edit_settings()
        assert theme.current == theme.from_base16(theme.SCHEMES[after])
        assert window.settings.value("theme") == after
    theme.apply(app)  # for the tests that follow


def test_last_session_is_reopened(app, monkeypatch, tmp_path):
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    settings = main_window.QSettings("worktree_cockpit", "cockpit")
    path = str(tmp_path)
    settings.setValue("sessions", main_window.json.dumps({path: {"id": "1", "name": "a"}}))
    settings.sync()
    opened = []
    monkeypatch.setattr(main_window.Cockpit, "select", lambda self, path, prompt="": opened.append(path))
    main_window.Cockpit().reopen()
    assert opened == []  # nothing was shown yet
    settings.setValue("last", path)
    settings.sync()
    main_window.Cockpit().reopen()
    assert opened == [path]


@pytest.mark.parametrize("name", main_window.theme.NAMES)
def test_every_theme_has_all_the_colors(app, monkeypatch, name):
    monkeypatch.setattr(main_window.theme, "current", main_window.theme.current)  # restored afterwards
    main_window.theme.use(name)
    assert vars(main_window.theme.current).keys() == vars(main_window.theme.COCKPIT_DARK).keys()


def test_path_settings_are_kept_and_applied(app, monkeypatch, tmp_path):
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    window = main_window.Cockpit()

    def fill(dialog):
        dialog.paths["diff_tool"].line.setText(" code --wait --diff ")
        return main_window.QDialog.Accepted

    monkeypatch.setattr(main_window.SettingsDialog, "exec", fill)
    window.edit_settings()
    assert window.git.diff_tool == "code --wait --diff"
    assert main_window.Cockpit().git.diff_tool == "code --wait --diff"


def test_settings_saved_under_the_old_name_are_carried_over_once(app):
    old = main_window.QSettings("claude_cockpit", "cockpit")
    old.setValue("sessions", '{"a": 1}')
    old.sync()
    main_window.carry_over_settings()
    new = main_window.QSettings("worktree_cockpit", "cockpit")
    assert new.value("sessions") == '{"a": 1}'
    new.setValue("sessions", "{}")
    new.sync()
    main_window.carry_over_settings()
    assert main_window.QSettings("worktree_cockpit", "cockpit").value("sessions") == "{}"


def test_folders_saved_under_the_old_name_are_moved(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    old = tmp_path / ".local/state/claude_cockpit"
    old.mkdir(parents=True)
    (old / "todos.json").write_text("[]")
    assert cli_new.folder("~/.local/state").endswith("claude_cockpit")  # an app not restarted yet still uses it
    rename.move()
    assert cli_new.folder("~/.local/state").endswith("worktree_cockpit")
    assert (tmp_path / ".local/state/worktree_cockpit/todos.json").read_text() == "[]" and not old.exists()


def test_a_preview_and_the_scripts_of_its_sessions_keep_their_own_state(tmp_path):
    daily = tmp_path / ".local/state/claude_cockpit"  # one under the old name is not taken over either
    daily.mkdir(parents=True)
    (daily / "todos.json").write_text("[]")
    repo = str(tmp_path / "repo")
    subprocess.run(["git", "init", "-q", repo], check=True)
    env = {**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "WORKTREE_COCKPIT_PREVIEW": "1",
           "PYTHONPATH": os.path.dirname(sessions.HERE)}

    def run(*args):
        return subprocess.run([sys.executable, *args], env=env, cwd=repo, check=True, capture_output=True,
                              encoding="utf-8").stdout

    run(os.path.join(sessions.HERE, "cli/todo.py"), "add", "try it")
    run(os.path.join(sessions.HERE, "cli/new.py"), "--repo", repo, "--prompt", "hi")
    state = tmp_path / ".local/state/worktree_cockpit_preview"
    assert "try it" in (state / "todos.json").read_text() and len(list((state / "requests").iterdir())) == 1
    title, settings, folder = run("-c", """if 1:
        import sys
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from worktree_cockpit import rename, window
        rename.move()
        names = []
        window.QSettings = lambda *given: names.append(given[0]) or QSettings("settings.ini", QSettings.IniFormat)
        window.Cockpit.poll = lambda self: None
        app = QApplication([])
        window.carry_over_settings()
        sys.stdout.reconfigure(encoding="utf-8")
        print(window.Cockpit().windowTitle(), *set(names), window.ASK_DIR, sep="\\n", flush=True)
        import os
        os._exit(0)
    """).splitlines()
    assert "PREVIEW" in title and settings == "worktree_cockpit_preview" and settings in folder
    assert [p.name for p in daily.parent.iterdir() if p != state] == ["claude_cockpit"]
    assert (daily / "todos.json").read_text() == "[]"


def test_unfinished_work_without_a_session_is_listed_and_shown(app, monkeypatch, tmp_path):
    def git(path, *args):
        subprocess.run(["git", "-C", path, "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                       capture_output=True)

    origin, repo, other = (str(tmp_path / name) for name in ("origin", "repo", "other"))
    subprocess.run(["git", "init", "-q", "--bare", origin], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    git(repo, "commit", "--allow-empty", "-m", "first")
    git(repo, "remote", "add", "origin", origin)
    git(repo, "push", "-q", "-u", "origin", "main")
    assert main_window.unfinished([repo]) == []
    git(repo, "branch", "merged")
    git(repo, "worktree", "add", "-q", "-b", "left", other)
    git(other, "commit", "--allow-empty", "-m", "on left")
    (tmp_path / "other" / "new.txt").write_text("x\n")
    git(repo, "branch", "parked", "left")
    rows = main_window.unfinished([repo])
    assert [row[2:] for row in rows] == [("left", 1, 1), ("parked", 0, 1)] and rows[1][1] is None

    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    window = main_window.Cockpit()
    window.form.add_repo(repo)
    window.go_to(repo, None, "parked", 0, 1, None)  # no worktree: the form opens to make one
    assert window.new_dialog.isVisible() and window.form.branch.currentText() == "parked"
    window.new_dialog.reject()
    window.go_to(*rows[0], None)
    assert os.path.samefile(window.git.repo, other) and window.current is None and not window.terminals
    assert "left" in window.header.text()
    window.sessions = {os.path.realpath(other): {"id": "1", "name": "A"}}

    dialog = main_window.UnfinishedDialog(window, [(*row, window.session_at(row[1])) for row in rows])
    assert dialog.choice()[2] == "parked"  # without a session first


def test_remove_finished_keeps_sessions_with_work(app, monkeypatch, tmp_path):
    def git(path, *args):
        subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                       capture_output=True)

    clean, dirty, gone = (str(tmp_path / name) for name in ("clean", "dirty", "gone"))
    for path in (clean, dirty):
        os.mkdir(path)
        git(path, "init")
        git(path, "commit", "--allow-empty", "-m", "a")
    (tmp_path / "dirty" / "new").write_text("x")
    assert main_window.unneeded(clean) == ("nothing uncommitted or unpushed", False)
    assert main_window.unneeded(dirty) is None
    assert main_window.unneeded(gone) == ("the folder is gone", True)

    window = main_window.Cockpit()
    window.sessions = {path: {"id": path, "name": os.path.basename(path)} for path in (clean, dirty, gone)}
    window.watch_off = {window.repo_key(path): [] for path in window.sessions}  # off unless turned on
    window.refresh()
    assert window.remove_button.isHidden()

    done = watch.event("merged", "merged", "Done with: merged")
    window.events = {dirty: [done], gone: [done]}  # dirty was given work after the watcher looked
    window.refresh()
    assert window.remove_button.text() == "Remove 2 finished sessions"

    reply = [main_window.QDialog.Rejected]
    monkeypatch.setattr(main_window.RemoveDialog, "exec", lambda dialog: reply[0])
    window.remove_button.click()
    assert list(window.sessions) == [clean, dirty, gone]
    reply[0] = main_window.QDialog.Accepted
    choice = main_window.RemoveDialog.choice

    def untick_all(dialog):
        dialog.tree.topLevelItem(0).setCheckState(0, main_window.Qt.Unchecked)
        return choice(dialog)

    monkeypatch.setattr(main_window.RemoveDialog, "choice", untick_all)
    window.remove_button.click()
    assert list(window.sessions) == [clean, dirty, gone]  # the only one offered was unticked
    monkeypatch.setattr(main_window.RemoveDialog, "choice", choice)
    window.remove_button.click()
    assert list(window.sessions) == [clean, dirty]


def commit(path, *args):
    subprocess.run(["git", "-C", path, "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                   capture_output=True)


@pytest.fixture
def pushed(tmp_path):
    """A worktree on a pushed branch of its own, and the main checkout; origin's default branch is main."""
    origin, repo, side = (str(tmp_path / name) for name in ("origin", "repo", "side"))
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    (tmp_path / "repo" / "f").write_text("a\n")
    commit(repo, "add", "f")
    commit(repo, "commit", "-m", "first")
    commit(repo, "remote", "add", "origin", origin)
    commit(repo, "push", "-q", "-u", "origin", "main")
    commit(repo, "worktree", "add", "-q", "-b", "side", side)
    (tmp_path / "side" / "f").write_text("side\n")
    commit(side, "commit", "-am", "on side")
    commit(side, "push", "-q", "-u", "origin", "side")
    return repo, side


def test_delete_worktree_keeps_what_would_be_lost(pushed, tmp_path):
    repo, side = pushed
    (tmp_path / "side" / "f").write_text("dirty")
    with pytest.raises(RuntimeError):
        main_window.delete_worktree(side)
    with pytest.raises(RuntimeError):
        main_window.delete_worktree(repo)  # the main checkout
    commit(side, "commit", "-am", "not pushed")
    commit(repo, "push", "-q", "origin", "--delete", "side")  # done with, but its commits are on no remote
    assert "kept" in main_window.delete_worktree(side)
    assert not os.path.exists(side) and subprocess.run(["git", "-C", repo, "branch", "--format=%(refname:short)"], capture_output=True,
                                                          text=True).stdout.split() == ["main", "side"]


def test_remove_with_delete_takes_worktree_and_branch(app, pushed, monkeypatch):
    repo, side = pushed
    monkeypatch.setattr(watch, "pull_request", lambda path: {})
    window = main_window.Cockpit()
    window.sessions = {side: {"id": "1", "name": "A"}}
    window.refresh()

    def tick(dialog):
        dialog.delete_box.setChecked(True)
        return main_window.QDialog.Accepted

    monkeypatch.setattr(main_window.RemoveDialog, "exec", tick)
    window.ask_remove([side])
    wait_for(app, lambda: not window.deleter.busy)
    assert not window.sessions and not os.path.exists(side)
    assert "side" not in subprocess.run(["git", "-C", repo, "branch"], capture_output=True, text=True).stdout


def test_watch_tells_behind_conflict_and_deleted(pushed, monkeypatch, tmp_path):
    repo, side = pushed
    monkeypatch.setattr(watch, "pull_request", lambda path: {})
    assert watch.check(side) == ([], set()) and watch.check(repo) == ([], set())

    (tmp_path / "repo" / "other").write_text("x")
    commit(repo, "add", "other")
    commit(repo, "commit", "-m", "other")
    commit(repo, "push", "-q")
    (found,), _ = watch.check(side)
    assert watch.short(found) == "behind" and found["text"] == "1 commit behind origin/main"

    (tmp_path / "repo" / "f").write_text("main\n")
    commit(repo, "commit", "-am", "same line")
    commit(repo, "push", "-q")
    (found,), _ = watch.check(side)
    assert watch.short(found) == "conflict" and "conflicts" in found["prompt"]
    assert watch.check(side, off=["behind"]) == ([], set())

    commit(repo, "push", "-q", "origin", "--delete", "side")
    watch.fetch(side)
    (found,), _ = watch.check(side)
    assert found["kind"] == "merged" and found["prompt"] is None


def test_watch_compares_with_the_branch_a_fork_works_on(pushed, monkeypatch, tmp_path):
    repo, side = pushed
    monkeypatch.setattr(watch, "pull_request", lambda path: {})
    commit(repo, "switch", "-q", "-c", "custom")
    (tmp_path / "repo" / "g").write_text("x")
    commit(repo, "add", "g")
    commit(repo, "commit", "-m", "on custom")
    commit(repo, "push", "-q", "-u", "origin", "custom")
    work = str(tmp_path / "work")
    commit(repo, "worktree", "add", "-q", "--no-track", "-b", "work", work)
    (tmp_path / "work" / "h").write_text("x")
    commit(work, "add", "h")
    commit(work, "commit", "-m", "work")
    (tmp_path / "repo" / "g").write_text("y")
    commit(repo, "commit", "-am", "more")
    commit(repo, "push", "-q")
    (found,), _ = watch.check(work)
    assert found["text"] == "1 commit behind origin/custom"

    commit(work, "push", "-q", "-u", "origin", "work")
    commit(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")
    commit(repo, "push", "-q")
    (found,), _ = watch.check(work)
    assert found["text"] == "Done with: merged into origin/custom"


def test_watch_reads_the_pull_request(pushed, monkeypatch):
    _, side = pushed
    pr = {"number": 7, "state": "OPEN", "url": "https://github.com/o/r/pull/7", "author": {"login": "me"},
          "headRefOid": "abc", "reviews": [], "comments": [{"author": {"login": "me"}, "createdAt": "2026-01-02"}],
          "statusCheckRollup": [{"name": "test", "conclusion": "FAILURE"}, {"context": "lint", "state": "SUCCESS"}]}
    inline = []
    monkeypatch.setattr(watch, "pull_request", lambda path: pr)
    monkeypatch.setattr(watch, "inline_comments", lambda path, url: inline)
    (found,), _ = watch.check(side)  # the author's own comment is not news
    assert found["key"] == "ci:abc" and found["text"] == "CI failed on #7: test"

    inline.append({"user": {"login": "them"}, "created_at": "2026-01-03"})
    events, _ = watch.check(side)
    assert [e["key"] for e in events] == ["ci:abc", "review:2026-01-03"]

    monkeypatch.setattr(watch, "pull_request", lambda path: None)  # no gh, or no network
    assert watch.check(side) == ([], {"ci", "review"})


def test_an_event_is_marked_handed_to_claude_and_dismissed(two, monkeypatch):
    window, status = two
    window.watch_off = {window.repo_key(path): [] for path in window.sessions}  # off unless turned on
    sent = []
    monkeypatch.setattr(window, "send_command", sent.append)
    status["/tmp/a"] = "busy"
    window.current = "/tmp/a"
    found = watch.event("ci", "abc", "CI failed on #7", "fix it")
    window.on_watched({"/tmp/a": ([found], set())})
    button, = [b for b, _ in window.event_bar.buttons]
    assert window.list.item(1).text().endswith("CI failed") and not button.isEnabled()

    window.on_watched({"/tmp/a": ([], {"ci"})})  # could not be looked at: it stays
    status["/tmp/a"] = "idle"
    window.refresh()
    button.click()
    assert sent == ["fix it"] and not window.event_bar.buttons and "CI failed" not in window.list.item(1).text()

    window.on_watched({"/tmp/a": ([found], set())})  # the same failure stays dismissed
    assert not window.event_bar.buttons
    newer = watch.event("ci", "def", "CI failed on #7", "fix it")
    window.on_watched({"/tmp/a": ([newer], set())})
    assert len(window.event_bar.buttons) == 1
    window.set_watched("/tmp/a", "ci", False)
    assert not window.event_bar.buttons


@pytest.fixture
def runnable(app, monkeypatch, tmp_path):
    """A window on a repository with a worktree, a session in each; and the commands its terminals were given."""
    started, disposed = [], []

    class Fake(main_window.QWidget):
        def __init__(self, cwd, argv):
            super().__init__()
            signal = SimpleNamespace(connect=lambda slot: None)
            self.pty = SimpleNamespace(alt_key=signal, zoomed=signal, ended=signal, exited=False, pid=0,
                                       show=lambda text: None, stop=self.stop)
            if argv[0] != "claude":
                started.append((cwd, argv[-1]))

        def stop(self, tree=False):
            assert tree  # what the command started has to stop too
            self.pty.exited = True

        def dispose(self, tree=False):
            if tree:
                disposed.append(self)

    monkeypatch.setattr(main_window, "Terminal", Fake)
    Fake.font_choice = main_window.DEFAULT_FONT, 16
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    main, tree = (os.path.realpath(tmp_path / name) for name in ("repo", "tree"))
    subprocess.run(["git", "init", "-q", "-b", "main", main], check=True)
    subprocess.run(["git", "-C", main, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty",
                    "-m", "x"], check=True)
    subprocess.run(["git", "-C", main, "worktree", "add", "-q", "-b", "b", tree], check=True)
    window = main_window.Cockpit()
    window.sessions = {main: {"id": "1", "name": "repo:main"}, tree: {"id": "2", "name": "repo:b"}}
    window.watch_off = {window.repo_key(path): [] for path in window.sessions}  # off unless turned on
    window.refresh()
    return SimpleNamespace(window=window, main=main, tree=tree, started=started, disposed=disposed)


def answer(monkeypatch, *edits):
    """Edit the commands dialog like this, once each time: a command line, rows of (name, command), or None to cancel.
    Returns the rows it showed."""
    left, shown = list(edits), []

    class Dialog(main_window.RunCommandsDialog):
        def exec(self):
            shown.append(self.commands())
            rows = left.pop(0)
            if rows is None:
                return main_window.QDialog.Rejected
            self.table.setRowCount(0)
            for row in [("app", rows)] if isinstance(rows, str) else rows:
                self.add(*row)
            return main_window.QDialog.Accepted

    monkeypatch.setattr(main_window, "RunCommandsDialog", Dialog)
    return shown


def titles(tabs):
    return [tabs.tabText(i) for i in range(tabs.count())]


def test_a_session_runs_the_commands_of_its_repository_until_it_has_its_own(runnable, monkeypatch):
    window = runnable.window
    assert not window.run_button.isEnabled()
    shown = answer(monkeypatch, None, "serve", "changed")
    window.select(runnable.main)
    window.run_button.click()  # cancelled
    assert not runnable.started and not window.runs
    window.run_button.click()
    window.select(runnable.tree)
    assert window.run_button.text() == "Run app" and [a.text() for a in window.run_actions] == ["app"]
    window.run_button.click()  # without asking for a command again
    assert runnable.started == [(runnable.main, "serve"), (runnable.tree, "serve")]
    window.run_edit_action.trigger()
    assert shown == [[], [], [["app", "serve"]]] and len(runnable.started) == 2  # runs nothing
    window.settings.sync()
    again = main_window.Cockpit()
    assert again.commands_of(runnable.main) == {"app": "serve"}
    assert again.commands_of(runnable.tree) == {"app": "changed"}


def test_a_start_command_saved_alone_becomes_the_first_of_the_list(runnable):
    window = runnable.window
    repo = window.repo_key(runnable.main)
    window.settings.setValue("run_commands", main_window.json.dumps({repo: "serve"}))
    assert main_window.Cockpit().run_commands[repo] == [["app", "serve"]]


def test_commands_run_side_by_side_each_in_its_tab(runnable, monkeypatch):
    window = runnable.window
    button, stop = window.run_button, window.run_stop_action
    answer(monkeypatch, [("dev", "serve"), ("test", "pytest")])
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a: main_window.QMessageBox.Yes)
    window.select(runnable.main)
    tabs = window.tabs[runnable.main]
    button.click()  # the first of the list
    window.run_actions[1].trigger()
    assert titles(tabs) == ["Claude", "Run: dev", "Run: test"] and button.text() == "Restart test"
    assert [command for _, command in runnable.started] == ["serve", "pytest"] and not runnable.disposed

    window.run_actions[0].trigger()  # it runs: shown, not started again
    assert tabs.currentWidget() is window.runs[runnable.main, "dev"] and len(runnable.started) == 2
    assert button.text() == "Restart dev"
    stop.trigger()  # only the chosen one
    assert window.running() == [(runnable.main, "test")] and button.text() == "Run dev"


def test_a_command_removed_from_the_list_can_be_stopped_while_it_runs(runnable, monkeypatch):
    window = runnable.window
    answer(monkeypatch, [("dev", "serve")], [("test", "pytest")])
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a: main_window.QMessageBox.Yes)
    window.select(runnable.main)
    window.run_button.click()
    window.run_edit_action.trigger()
    assert window.run_button.text() == "Restart dev" and len(window.run_actions) == 2
    window.run_stop_action.trigger()
    assert window.run_button.text() == "Run test" and len(window.run_actions) == 1


def test_the_commands_dialog_names_and_numbers_the_rows(app):
    dialog = main_window.RunCommandsDialog(None, "repo", [("a", "one"), ("a", "two")])
    dialog.add("", "npm run dev")
    dialog.add("empty", " ")
    assert dialog.commands() == [["a", "one"], ["a 2", "two"], ["npm", "npm run dev"]]


def test_run_again_restarts_in_the_same_tab(runnable, monkeypatch):
    window = runnable.window
    answer(monkeypatch, "serve")
    window.select(runnable.main)
    tabs = window.tabs[runnable.main]
    window.run_button.click()
    window.new_shell()
    for ended in (False, True):
        old = window.runs[runnable.main, "app"]
        old.pty.exited = ended
        assert titles(tabs) == ["Claude", "Run: app", "Terminal"]  # also once it ended
        window.run_button.click()
        assert runnable.disposed[-1] is old and tabs.currentWidget() is window.runs[runnable.main, "app"] is not old
        assert titles(tabs) == ["Claude", "Run: app", "Terminal"]


def test_stopping_a_running_command_is_asked_first(runnable, monkeypatch):
    window = runnable.window
    answer(monkeypatch, "serve")
    window.select(runnable.main)
    window.run_button.click()
    window.select(runnable.tree)  # it counts in a session that is not on screen too
    asked, reply = [], [main_window.QMessageBox.No]
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a: asked.append(a[2]) or reply[0])
    tabs = window.tabs[runnable.main]

    assert not window.close() and "repo:main: serve" in asked[0] and "stop-loss" in asked[0]
    tabs.tabCloseRequested.emit(1)
    assert len(asked) == 2 and tabs.count() == 2 and not runnable.disposed

    window.runs[runnable.main, "app"].pty.exited = True  # nothing to lose any more
    tabs.tabCloseRequested.emit(1)
    assert len(asked) == 2 and tabs.count() == 1 and not window.runs

    window.select(runnable.main)
    window.run_button.click()
    reply[0] = main_window.QMessageBox.Yes
    assert window.close() and len(asked) == 3 and len(runnable.disposed) == 2


def test_run_button_says_what_a_click_does(runnable, monkeypatch):
    window = runnable.window
    button, stop = window.run_button, window.run_stop_action
    answer(monkeypatch, "serve")
    reply = [main_window.QMessageBox.No]
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a: reply[0])
    window.select(runnable.main)
    assert (button.text(), stop.isEnabled()) == ("Run", False)
    button.click()
    assert (button.text(), stop.isEnabled()) == ("Restart app", True)
    window.select(runnable.tree)  # nothing runs there
    assert (button.text(), stop.isEnabled()) == ("Run app", False)
    window.select(runnable.main)
    stop.trigger()  # not confirmed
    assert button.text() == "Restart app" and window.run_active(runnable.main)

    reply[0] = main_window.QMessageBox.Yes
    stop.trigger()
    assert (button.text(), stop.isEnabled()) == ("Run app", False)
    assert window.tabs[runnable.main].count() == 2 and not runnable.disposed  # the output stays
    button.click()
    assert button.text() == "Restart app"
    window.tabs[runnable.main].tabCloseRequested.emit(1)
    assert button.text() == "Run app"


def test_remove_finished_leaves_out_a_session_with_a_running_command(runnable, monkeypatch):
    window = runnable.window
    answer(monkeypatch, "serve")
    window.select(runnable.main)
    window.run_button.click()
    done = watch.event("merged", "merged", "Done with: merged")
    window.events = {runnable.main: [done], runnable.tree: [done]}
    assert window.removable() == [runnable.tree]
    # asked for by name, from its menu, it goes although its command runs
    monkeypatch.setattr(main_window.RemoveDialog, "exec", lambda dialog: main_window.QDialog.Accepted)
    window.ask_remove([runnable.main])
    assert runnable.main not in window.sessions and not window.run_active(runnable.main)


def test_alt_a_goes_back_and_forth(runnable):
    window = runnable.window
    window.select(runnable.main)
    window.select(runnable.tree)
    window.last_session()
    assert window.current == runnable.main
    window.last_session()
    assert window.current == runnable.tree
    window.show_session(None)
    window.last_session()
    assert window.current == runnable.tree


def test_stopping_the_tree_ends_what_the_command_started(tmp_path):
    """The child ignores the terminal: it writes to a file for as long as it lives."""
    beat = tmp_path / "beat"
    child = tmp_path / "child.py"
    child.write_text("import sys, time\nfor _ in range(600):\n    open(sys.argv[1], 'a').write('x')\n    time.sleep(0.05)\n")
    parent = tmp_path / "parent.py"
    parent.write_text("import subprocess, sys, time\n"
                      "flags = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}\n"
                      "subprocess.Popen([sys.executable, *sys.argv[1:]], **flags)\ntime.sleep(30)\n")
    console = Console(str(tmp_path), [sys.executable, str(parent), str(child), str(beat)], dict(os.environ), 24, 80)
    deadline = time.monotonic() + 20
    while not beat.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert beat.exists()
    console.stop(tree=True)
    time.sleep(0.3)
    size = beat.stat().st_size
    time.sleep(0.5)
    assert beat.stat().st_size == size


def routine_fields(**fields):
    return {"name": "check", "kind": "command", "body": "exit 0", "minutes": 5, "at": None, "where": "main",
            "tools": "Read", "enabled": True, **fields}


def test_routine_schedule_and_hold():
    number = routines.add("a", routine_fields(kind="claude"), 0)
    assert not routines.due(routines.find(number), 299) and routines.due(routines.find(number), 300)
    routines.set_result(number, "a", state="need_you")
    assert not routines.due(routines.find(number), 300)  # a Claude waits for the user
    routines.seen(number)
    assert routines.due(routines.find(number), 300)
    routines.update(number, kind="command")
    routines.set_result(number, "a", state="need_you")
    assert routines.due(routines.find(number), 300)  # a command goes on
    noon = time.mktime((2026, 6, 1, 12, 0, 0, 0, 0, -1))
    assert routines.next_run({"at": "13:00"}, noon) == noon + 3600
    assert routines.next_run({"at": "12:00"}, noon) == noon + 24 * 3600


@pytest.mark.parametrize("code, out, state", [
    (0, '{"structured_output": {"status": "ok", "summary": "s"}}', "ok"),
    (0, 'warning\n{"structured_output": {"status": "need_you", "summary": "s"}}', "need_you"),
    (0, '{"is_error": true, "structured_output": {"status": "ok", "summary": "s"}}', "failed"),
    (1, "not logged in", "failed"),
])
def test_routine_claude_result(code, out, state):
    assert routines.parse("claude", code, out)[0] == state


@pytest.mark.parametrize("body, state", [("echo hello", "ok"), ("echo hello; exit 3", "need_you")])
def test_routine_command_runs_in_every_worktree(tmp_path, body, state):
    main = str(tmp_path / "repo")
    subprocess.run(["git", "init", "-q", main], check=True)
    subprocess.run(["git", "-C", main, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                    "--allow-empty", "-m", "1"], check=True)
    subprocess.run(["git", "-C", main, "worktree", "add", "-q", "-b", "x", str(tmp_path / "x")], check=True)
    number = routines.add(cli_todo.repo_of(main), routine_fields(body=body, where="worktrees"), 0)
    runner = routines.Runner(lambda folder: True)  # a command does not wait for a Claude

    deadline = time.monotonic() + 30  # no Qt events: a window left by another test would run the routine too
    runner.tick()
    while runner.running and time.monotonic() < deadline:
        time.sleep(0.05)
        runner.tick()
    results = routines.find(number)["results"]
    assert [r["state"] for r in results.values()] == [state, state]
    assert all("hello" in r["summary"] for r in results.values())


def test_routine_claude_waits_for_a_busy_folder_and_an_interrupted_run_is_reported(tmp_path):
    main = str(tmp_path / "repo")
    subprocess.run(["git", "init", "-q", main], check=True)
    number = routines.add(cli_todo.repo_of(main), routine_fields(kind="claude"), 0)
    routines.Runner(lambda folder: True).tick()
    assert routines.find(number)["results"] == {} and len(routines.find(number)["queue"]) == 1
    routines.set_result(number, main, state="running")
    routines.Runner(lambda folder: False)
    assert routines.find(number)["results"][main]["state"] == "failed"


def test_routine_stop_ends_the_run(tmp_path):
    main = str(tmp_path / "repo")
    subprocess.run(["git", "init", "-q", main], check=True)
    number = routines.add(cli_todo.repo_of(main), routine_fields(body="sleep 60"), 0)
    runner = routines.Runner(lambda folder: False)
    runner.tick()
    process = runner.running[number][0]
    runner.stop(number)
    assert process.poll() is not None and not runner.running
    assert [r["state"] for r in routines.find(number)["results"].values()] == ["failed"]


def test_watch_tab_shows_only_the_problems_of_the_repository_on_screen(runnable):
    window = runnable.window
    window.events, window.unknown = {runnable.main: []}, {runnable.tree: {"ci"}}
    number = routines.add(cli_todo.repo_of(runnable.main), routine_fields(), 0)
    routines.set_result(number, runnable.tree, state="need_you", summary="boom", ran=time.time(), session="")
    other = routines.add("elsewhere", routine_fields(), 0)
    routines.set_result(other, "elsewhere", state="failed", summary="no", ran=time.time(), session="")
    window.select(runnable.main)
    window.refresh()
    rows, foot = window.watch_panel.shown
    assert [row[1] for row in rows] == ["Could not check: Failed CI checks", "check needs you"]
    assert "1 ok" in foot and "1 in other repositories" in foot
    shown = window.watch_panel.list.item(1)
    assert shown.text().startswith("check needs you\n") and re.fullmatch(r"\d\d:\d\d", shown.data(WHEN_ROLE))
    assert window.lower.tabText(1) == "Watch (2)" and window.lower.tabToolTip(1) == "repo"
    assert window.lower.tabText(0) == "To do" and window.lower.tabToolTip(0) == "repo"
    cards = {window.list.item(i).data(Qt.UserRole): window.list.item(i).text() for i in range(window.list.count())}
    assert cards[runnable.tree].endswith(" · routine") and not cards[runnable.main].endswith(" · routine")
    window.open_row(("session", runnable.tree))
    assert window.current == runnable.tree


def test_notices_stay_until_marked_as_seen_and_only_the_newest_are_kept(runnable, monkeypatch):
    window = runnable.window
    opened = []
    monkeypatch.setattr(main_window.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    number = routines.add(cli_todo.repo_of(runnable.main), routine_fields(), 0)
    routines.add_notices(number, "".join(f"NOTICE: v{i} http://x/{i}\n" for i in range(7)) + "plain\n")
    assert [n["text"][:2] for n in routines.find(number)["notices"]] == ["v0", "v1", "v2", "v3", "v4"]
    window.select(runnable.main)
    window.refresh()
    rows, _ = window.watch_panel.shown
    assert len(rows) == 5 and not any(row[4] for row in rows) and window.lower.tabText(1) == "Watch (5)"
    window.open_row(rows[0][0])
    assert opened == ["http://x/0"] and len(window.watch_panel.shown[0]) == 5
    menu = QMenu()
    window.row_menu(rows[0][0], menu)
    menu.actions()[0].trigger()
    assert len(window.watch_panel.shown[0]) == 4
    routines.add_notices(number, "NOTICE: v0 http://x/0")  # seen, and still kept: no news again
    window.refresh()
    assert len(window.watch_panel.shown[0]) == 4


def test_only_the_tag_of_a_notice_is_colored(app, monkeypatch):
    def picture(text, tagged, accent):
        monkeypatch.setattr(theme, "current", SimpleNamespace(**{**vars(theme.current), "accent": accent}))
        tree = table(["What", "Where"])
        tree.setFocusPolicy(Qt.NoFocus)  # the look of a focused row depends on which window is active
        tree.setItemDelegateForColumn(0, TagDelegate(tree))
        tree.resize(500, 200)
        fill(tree, [(1, [text, "Release"], "", theme.current.text)])
        tree.topLevelItem(0).setData(0, TAG_ROLE, tagged)
        tree.show()
        app.processEvents()
        image = tree.viewport().grab().toImage()
        tree.close()
        return image, tree.fontMetrics().horizontalAdvance("[Release]") + 20

    def colored(text, tagged=True):
        """The columns that change with the accent color, and where the tag ends."""
        (one, end), (other, _) = picture(text, tagged, "#ff0000"), picture(text, tagged, "#00ff00")
        return {x for x in range(one.width()) for y in range(one.height()) if one.pixel(x, y) != other.pixel(x, y)}, end

    found, end = colored("[Release] v1.0.7: http://x/some/long/address")
    assert found and max(found) < end
    assert not colored("no tag [Release]")[0] and not colored("[CI] failed", tagged=False)[0]


@pytest.mark.parametrize("what, where, text", [
    ("[Release] v1.0.7: https://github.com/a/b", "Release", "[Release] v1.0.7\nhttps://github.com/a/b"),
    ("[CI] main is green", "CI watch", "[CI] main is green\nCI watch"),
    ("see https://a.b/c for more", "News", "see https://a.b/c for more\nNews"),
    ("https://a.b/c", "News", "https://a.b/c\nNews"),
    ("[Release]", "News", "[Release]\nNews"),
    ("12 commits behind", "fix", "12 commits behind\nfix")])
def test_a_watch_row_has_a_short_title_and_all_of_it_in_the_tooltip(app, what, where, text):
    panel = WatchPanel()
    panel.show_problems([(1, what, where, "C:/folder", False, "10:00")], "")
    assert panel.list.item(0).text() == text
    assert panel.list.item(0).toolTip() == f"{what}\nC:/folder"


def test_default_branch_reads_as_not_checked_not_as_ok(runnable):
    window = runnable.window
    subprocess.run(["git", "-C", runnable.main, "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
    subprocess.run(["git", "-C", runnable.main, "symbolic-ref", "refs/remotes/origin/HEAD",
                    "refs/remotes/origin/main"], check=True)
    assert watch.not_checked(runnable.main) == "default branch" and watch.not_checked(runnable.tree) == ""
    window.events, window.skipped = {runnable.main: []}, {runnable.main: "default branch"}
    assert window.watch_results()[0]["state"] == "not checked (default branch)"


def test_manage_window_holds_one_repository_and_applies_at_once(runnable, monkeypatch):
    monkeypatch.setattr(main_window.shutil, "which", lambda name: name)  # as if gh were installed
    window = runnable.window
    repo = cli_todo.repo_of(runnable.main)
    number = routines.add(repo, routine_fields(), 0)
    routines.set_result(number, runnable.main, state="ok", summary="fine", ran=time.time(), session="")
    routines.add("elsewhere", routine_fields(), 0)
    dialog = main_window.ManageDialog(window, repo, watch.KINDS)
    assert dialog.routines.topLevelItemCount() == 1 and dialog.results.topLevelItemCount() == 3
    dialog.routines.topLevelItem(0).setCheckState(0, Qt.Unchecked)
    assert not routines.find(number)["enabled"]
    assert window.off_of("never-set") == list(watch.KINDS)  # off until turned on
    window.watch_off = {}
    dialog.show_kinds()
    assert not dialog.on.isChecked() and not dialog.kinds["ci"].isEnabled() and not dialog.minutes.isEnabled()
    dialog.on.setChecked(True)
    dialog.minutes.setValue(30)
    assert window.watch_minutes(repo) == 30 and window.watch_minutes("never-set") == 5
    dialog.kinds["ci"].setChecked(False)
    assert window.watch_off[repo] == ["ci"]
    dialog.on.setChecked(False)
    assert window.watch_off[repo] == list(watch.KINDS) and not dialog.kinds["behind"].isEnabled()
    window.watched = dict.fromkeys(window.sessions, time.time())  # from when it was on
    window.watch()
    assert {(r["state"], r["when"]) for r in window.watch_results() if r["data"][0] == "session"} == {("off", "")}
    dialog.on.setChecked(True)
    assert window.watch_off[repo] == [] and dialog.kinds["ci"].isChecked()


def test_a_task_is_written_with_ai(app, monkeypatch, tmp_path):
    monkeypatch.setattr(cli_new, "STATE", str(tmp_path))
    monkeypatch.setattr(todo_panel, "AI_TOOL", sys.executable)
    monkeypatch.setattr(todo_panel, "AI_ARGS", ["-c", "import sys; print('Fix: ' + sys.stdin.read())"])
    panel = todo_panel.TodoPanel()
    panel.set_repo("one")
    panel.entry.setText("the login breaks")
    panel.add_with_ai()
    panel.set_repo("two")  # the task still goes to the list it was typed in
    assert panel.writer.waitForFinished(20000)
    app.processEvents()
    assert [t["text"] for t in cli_todo.tasks("one")] == ["Fix: the login breaks"]
    assert not cli_todo.tasks("two") and not panel.entry.text() and panel.ai.isEnabled()


def test_a_task_given_to_claude_is_followed_to_its_report(app, monkeypatch, tmp_path):
    monkeypatch.setattr(cli_new, "STATE", str(tmp_path))
    cli_todo.add("fix the login", "one")
    number = cli_todo.tasks("one")[0]["id"]
    with pytest.raises(SystemExit):  # nobody gave it away
        cli_todo.main(["report", str(number), "done"])

    rules = main_window.claude_argv("x", "n", "hi", task=number)
    assert f"report {number} " in " ".join(rules) and "Do not push" in " ".join(rules)
    assert "verify the work yourself" in " ".join(rules) and "Check (how the user" in " ".join(rules)

    cli_todo.update(number, state="working", session="somewhere")
    panel = todo_panel.TodoPanel()
    panel.set_repo("one")
    went = []
    panel.go.connect(went.append)
    panel.open_task(number)
    assert went == ["somewhere"]

    cli_todo.main(["ask", str(number), "A or B?"])
    assert cli_todo.tasks("one")[0]["state"] == "ask"
    cli_todo.main(["report", str(number), "Done: it\nTested: yes"])
    panel.load()
    item = panel.list.item(1)  # below the "In Progress" separator
    assert item.data(todo_panel.STATE_ROLE) == "review" and item.text() == "fix the login"
    panel.open_task(number)
    head = lambda name, color: f'<b style="color:{getattr(todo_panel.theme.current, color)}">{name}:</b>'
    assert panel.report.text() == f"<p>{head('Done', 'green')} it</p><p>{head('Tested', 'accent')} yes</p>"
    panel.report.close()
    # one line, as a session may send it; what is in it is no markup
    assert todo_panel.report_html("Done: <b> & it. Tested: not the UI。Check: click it. Assumed: a\nb") == (
        f"<p>{head('Done', 'green')} &lt;b&gt; &amp; it.</p><p>{head('Tested', 'accent')} not the UI。</p>"
        f"<p>{head('Check', 'yellow')} click it.</p><p>{head('Assumed', 'purple')} a<br>b</p>")
    assert todo_panel.report_html("A or B?\n\nI would take A") == "<p>A or B?<br><br>I would take A</p>"


def test_queued_tasks_are_started_a_few_at_a_time(app, monkeypatch, tmp_path):
    monkeypatch.setattr(cli_new, "STATE", str(tmp_path))
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    started = []
    monkeypatch.setattr(main_window.Cockpit, "new_session", lambda self, *args, **kw: started.append(args))
    repo = str(tmp_path / "repo")
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    for text in ("one", "two", "three", "an idea"):
        cli_todo.add(text, cli_todo.repo_of(repo))
    ids = [t["id"] for t in cli_todo.load()]
    for number in ids[:3]:
        cli_todo.update(number, state="queued")
    cli_todo.update(ids[2], star=True)
    window = main_window.Cockpit()
    window.take_task()
    assert started == []  # the idle time counts from the start of the app
    window.idle_since -= 60 * main_window.IDLE_MINUTES
    assert main_window.branch_for("ABC-12 fix the login", 3) == "ABC-12_fix_the_login"
    assert main_window.branch_for("修登入", 4) == "task-4"

    for _ in range(4):
        window.take_task()
    assert [args[2] for args in started] == ["three", "one"]  # the starred one first, and no more than two
    window.task_failed(ids[2])
    window.take_task()
    assert [args[2] for args in started] == ["three", "one", "two"]


@pytest.fixture
def pickup(app, monkeypatch):
    """A window whose started sessions are only noted, and a task "first" in To do of the repository "one"."""
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    window, started, clock = main_window.Cockpit(), [], SimpleNamespace(now=1e6)
    monkeypatch.setattr(main_window.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(window, "new_session", lambda repo, branch, text, *args, **kw: started.append(text))
    status = {}
    monkeypatch.setattr(window, "live", lambda path: {"status": status.get(path)})
    window.idle_since = clock.now
    cli_todo.add("first", "one")
    number = cli_todo.load()[0]["id"]
    cli_todo.place(number, cli_todo.TODO)

    def after(minutes):
        clock.now += 60 * minutes
        window.note_activity()
        window.take_task()
        return started

    return SimpleNamespace(window=window, after=after, status=status, number=number,
                           note=lambda: window.pickup_note("one", cli_todo.load()))


def test_tasks_are_picked_up_only_once_the_user_is_idle(pickup):
    window = pickup.window
    window.sessions = {"mine": {"id": "x", "name": "mine"}, "bot": {"id": "y", "name": "bot"}}
    cli_todo.add("other", "one")
    cli_todo.update(2, state="working", session="bot")
    pickup.status.update(mine="busy", bot="busy")
    assert pickup.after(30) == [] and pickup.note() == "starts in 10 min"
    pickup.status["mine"] = "waiting"  # for the user, who is away; the task's session does not count
    assert pickup.after(9) == [] and pickup.note() == "starts in 1 min"
    pickup.status[main_window.ASK] = "busy"  # the side chat is the user's too
    assert pickup.after(1) == []
    del pickup.status[main_window.ASK]
    assert pickup.after(10) == ["first"]

    window.settings.setValue("task_idle", 0)
    cli_todo.place(2, cli_todo.TODO)  # a session has it
    cli_todo.add("third", "one")
    assert pickup.after(0) == ["first"]  # it is in the backlog
    pickup.status["mine"] = "busy"
    cli_todo.update(2, state="")
    cli_todo.place(3, cli_todo.TODO)
    assert pickup.after(0) == ["first", "third"]  # at once


def test_pickup_pauses_while_too_many_tasks_wait_for_the_user(pickup):
    for number, state in ((2, "review"), (3, "ask"), (4, "review")):
        cli_todo.add(state, "one")
        cli_todo.update(number, state=state, session=str(number))
        pickup.window.sessions[str(number)] = {"id": "x", "name": "x"}
    assert pickup.after(20) == [] and pickup.note() == "paused: 3 waiting for you"
    cli_todo.add("elsewhere", "two")
    cli_todo.place(5, cli_todo.TODO)
    assert pickup.after(0) == ["elsewhere"]  # only that repository is paused
    cli_todo.update(4, done=True)
    assert pickup.after(0) == ["elsewhere", "first"]


def test_auto_pickup_can_be_turned_off_and_start_now_goes_first(pickup):
    window = pickup.window
    window.todos.set_repo("one")
    assert window.todos.auto.text() == "Auto on"
    window.todos.auto.click()
    assert window.todos.auto.text() == "Auto off"
    assert pickup.after(20) == [] and pickup.note() == "auto pickup off"
    assert main_window.Cockpit().auto_off == ["one"]  # kept
    window.idle_since += 1200  # and not idle either
    window.todos.give(pickup.number, now=True)
    item = window.todos.list.item(1)  # below the separator
    assert item.data(todo_panel.STATE_ROLE) == "now"
    assert pickup.after(0) == ["first"]
    window.todos.auto.click()
    assert window.auto_off == []


def test_claude_moves_tasks_between_the_backlog_and_to_do(capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    cli_todo.main(["add", "fix"])
    cli_todo.main(["todo", "1"])
    assert capsys.readouterr().out == "Backlog:\n  1 [ ] fix\nTo do:\n  1 [ ] fix\n"
    cli_todo.main(["backlog", "1"])
    assert capsys.readouterr().out == "Backlog:\n  1 [ ] fix\n"
    cli_todo.update(1, state="working", session="there")
    for command in ("todo", "backlog"):
        with pytest.raises(SystemExit):
            cli_todo.main([command, "1"])
    assert cli_todo.load()[0]["state"] == "working"


def test_the_state_of_a_task_follows_its_session(app, monkeypatch, tmp_path):
    monkeypatch.setattr(cli_new, "STATE", str(tmp_path))
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    window = main_window.Cockpit()
    cli_todo.add("fix", "one")
    number = cli_todo.tasks("one")[0]["id"]
    cli_todo.update(number, state="working", session="here", was="")

    def after(before, status):
        window.follow_task("here", before, status)
        return cli_todo.tasks("one")[0]["state"]

    assert after("busy", "waiting") == "ask"  # a permission prompt
    assert after("waiting", "busy") == "working"
    assert after("busy", "idle") == "ask"  # it stopped without saying why
    assert after("idle", "busy") == "working"
    cli_todo.main(["report", str(number), "Done: it"])
    assert after("busy", "idle") == "review"
    assert after("idle", "busy") == "working"  # asked for more
    assert after("busy", "idle") == "review"


@pytest.mark.parametrize("state", ["working", "ask"])
def test_stopping_a_task_ends_its_claude_and_keeps_its_session(app, monkeypatch, tmp_path, state):
    monkeypatch.setattr(cli_new, "STATE", str(tmp_path))
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    window = main_window.Cockpit()
    cli_todo.add("fix", "one")
    number = cli_todo.tasks("one")[0]["id"]
    cli_todo.update(number, state=state, session="here", report="A or B?" if state == "ask" else "")
    window.todos.set_repo("one")
    ended = []
    terminal = SimpleNamespace(pty=SimpleNamespace(stop=lambda tree=False: ended.append(tree), exited=False, pid=0))
    window.terminals["here"] = terminal
    monkeypatch.setattr(window, "drop_terminal", lambda path: window.terminals.pop(path))
    task = lambda: cli_todo.tasks("one")[0]

    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a: main_window.QMessageBox.No)
    window.todos.stop.emit(number)
    assert task()["state"] == state and not ended

    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a: main_window.QMessageBox.Yes)
    window.todos.stop.emit(number)
    assert ended == [True] and "here" not in window.terminals
    assert task()["state"] == "" and task()["session"] == "here"
    window.todos.reconnect(number)
    assert task()["state"] == "ask"  # not ready to review, though it may have asked something


@pytest.mark.parametrize("shown", ["task", "task, main has a session", "another"])
def test_accepting_the_task_on_screen_goes_to_the_main_checkout(app, monkeypatch, tmp_path, shown):
    monkeypatch.setattr(cli_new, "STATE", str(tmp_path / "state"))
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(main_window.Cockpit, "look", lambda self, watcher, title, run, then: then(run()))
    repo, path = os.path.realpath(tmp_path / "repo"), os.path.realpath(tmp_path / "work")

    def run(folder, *args):
        subprocess.run(["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True)

    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    run(repo, "commit", "-qm", "first", "--allow-empty")
    run(repo, "worktree", "add", "-qb", "task", path)

    window = main_window.Cockpit()
    window.sessions[path] = {"id": "x", "name": "repo:task"}
    if shown == "task, main has a session":
        window.sessions[repo] = {"id": "y", "name": "repo:main"}
    cli_todo.add("do it", "one")
    number = cli_todo.tasks("one")[0]["id"]
    cli_todo.update(number, state="review", session=path)
    window.current = "elsewhere" if shown == "another" else path
    selected, viewed = [], []
    monkeypatch.setattr(window, "select", lambda path, prompt="": selected.append(path))
    monkeypatch.setattr(window.git, "set_repo", viewed.append)
    window.accept_task(number, confirm=False)

    assert cli_todo.tasks("one")[0]["done"] and not os.path.exists(path)
    assert selected == ([repo] if shown == "task, main has a session" else [])
    if shown == "task":
        assert os.path.samefile(viewed[-1], repo) and window.header.text().startswith("repo:main")


@pytest.mark.parametrize("case", ["clean", "conflict", "uncommitted", "edited", "clash"])
def test_accepting_a_task_merges_and_cleans_up(app, monkeypatch, tmp_path, case):
    monkeypatch.setattr(cli_new, "STATE", str(tmp_path / "state"))
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(main_window.Cockpit, "look", lambda self, watcher, title, run, then: then(run()))
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a: main_window.QMessageBox.Yes)
    warned = []
    monkeypatch.setattr(main_window.QMessageBox, "warning", lambda *a: warned.append(a[2]))
    repo, path = str(tmp_path / "repo"), os.path.realpath(tmp_path / "work")

    def run(folder, *args):
        subprocess.run(["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True)

    def commit(folder, name, text):
        with open(os.path.join(folder, name), "w") as f:
            f.write(text)
        run(folder, "add", name)
        run(folder, "commit", "-qm", name)

    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    run(repo, "config", "user.name", "t")
    run(repo, "config", "user.email", "t@t")
    commit(repo, "a", "1\n2\n3\n4\n5\n")
    run(repo, "worktree", "add", "-qb", "task", path)
    commit(path, "b", "theirs")
    commit(repo, "b" if case == "conflict" else "c", "ours")
    if case in ("edited", "clash"):
        commit(path, "a", "1\n2\n3\n4\nfive\n")
        with open(os.path.join(repo, "a"), "w") as f:  # not committed, on another line or on the same one
            f.write("one\n2\n3\n4\n5\n" if case == "edited" else "1\n2\n3\n4\ncinco\n")
    if case == "uncommitted":
        with open(os.path.join(repo, "b"), "w") as f:
            f.write("half done")

    window = main_window.Cockpit()
    window.sessions[path] = {"id": "x", "name": "repo:task"}
    cli_todo.add("do b", "one")
    number = cli_todo.tasks("one")[0]["id"]
    cli_todo.update(number, state="review", session=path)
    asked = []
    monkeypatch.setattr(window, "select", lambda path, prompt="": asked.append(prompt))
    window.accept_task(number)

    task = cli_todo.tasks("one")[0]
    branches = subprocess.run(["git", "-C", repo, "branch", "--list", "task"], capture_output=True, check=True).stdout
    if case in ("clean", "edited", "clash"):
        assert task["done"] and os.path.isfile(os.path.join(repo, "b"))
        with open(os.path.join(repo, "a")) as f:
            text = f.read()
        if case == "edited":
            assert text == "one\n2\n3\n4\nfive\n"
        if case == "clash":
            assert "cinco" in text and "five" in text and warned[0].endswith("\na")
        else:
            assert not warned
        assert not os.path.exists(path) and path not in window.sessions and not branches
        return
    assert not task["done"] and os.path.isdir(path) and path in window.sessions and branches
    if case == "conflict":
        assert "git rebase main" in asked[0] and task["state"] == "working" and not warned
        status = subprocess.run(["git", "-C", path, "status"], capture_output=True, check=True).stdout
        assert b"rebase" not in status  # left for the session to start
        with open(os.path.join(repo, "b")) as f:
            assert f.read() == "ours"
        subprocess.run(["git", "-C", path, "rebase", "-q", "-X", "theirs", "main"], check=True)  # what the session does
        window.follow_task(path, "busy", "idle")
        app.processEvents()
        assert cli_todo.tasks("one")[0]["done"] and not os.path.exists(path) and not warned
    else:
        assert warned and "\tb\n" in warned[0] and task["state"] == "review" and not asked


def test_a_task_given_to_claude_runs_on_the_model_of_the_settings(app, monkeypatch, tmp_path):
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    window = main_window.Cockpit()
    started = []

    def terminal(folder, argv):
        started.append(argv)
        raise InterruptedError  # the command is all that matters here

    monkeypatch.setattr(main_window, "Terminal", terminal)
    path = str(tmp_path)

    def model(**session):
        window.sessions[path] = {"id": "x", "name": "n", **session}
        with pytest.raises(InterruptedError):
            window.show_session(path, "fix it")
        argv = started.pop()
        assert argv[-2:] == ["--", "fix it"]
        return argv[argv.index("--model") + 1] if "--model" in argv else ""

    assert model(task=3) == "sonnet" and model() == ""  # a session of the user's own is left alone

    for chosen in ("opus", ""):
        window.settings.setValue("task_model", chosen)
        assert model(task=3) == chosen
    window.settings.setValue("task_model", "opus")
    monkeypatch.setattr(sessions, "has_transcript", lambda session_id: True)
    assert model(task=3) == ""  # resumed: it keeps its model, which may have been changed in the chat


def test_the_model_for_tasks_is_chosen_in_the_settings(app, monkeypatch):
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    window = main_window.Cockpit()
    shown = []

    def fill(dialog):
        shown.append(dialog.task_model.currentData())
        dialog.task_model.setCurrentIndex(0)
        return main_window.QDialog.Accepted

    monkeypatch.setattr(main_window.SettingsDialog, "exec", fill)
    window.edit_settings()
    window.edit_settings()
    assert shown == ["sonnet", ""]  # the default, then "Claude's default" as picked


def test_todo_list_keeps_only_the_tasks_done_last(app):
    for text in "abcdefgh":
        cli_todo.add(text, "one")
    cli_todo.add("elsewhere", "two")
    cli_todo.update(9, done=True)
    for number in (8, 1, 2, 3, 4, 5):  # the order they are done in counts, not the order in the list
        cli_todo.update(number, done=True)
    assert [t["text"] for t in cli_todo.tasks("one")] == list("cdefg")
    assert [t["text"] for t in cli_todo.tasks("two")] == ["elsewhere"]


def test_a_task_dragged_to_in_progress_gets_a_session_at_once(app, monkeypatch):
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(main_window, "git", lambda *args: "")
    cli_todo.add("fix", "one")
    window = main_window.Cockpit()
    asked = []
    monkeypatch.setattr(window, "new_session", lambda *args, **kwargs: asked.append(args))
    window.todos.set_repo("one")
    window.todos.start(1)
    app.processEvents()
    assert [args[2:] for args in asked] == [("fix", 1)]
    assert cli_todo.load()[0]["state"] == "starting"


@pytest.mark.parametrize("unpushed", [False, True])
def test_abandoning_a_task_removes_its_session_and_worktree(app, monkeypatch, tmp_path, unpushed):
    monkeypatch.setattr(cli_new, "STATE", str(tmp_path / "state"))
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)
    main, tree = str(tmp_path / "repo"), str(tmp_path / "tree")

    def run(*args, cwd=main):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                       capture_output=True)

    run("init", "--bare", str(tmp_path / "origin"), cwd=str(tmp_path))
    run("clone", str(tmp_path / "origin"), main, cwd=str(tmp_path))
    run("commit", "--allow-empty", "-m", "first")
    run("push", "origin", "HEAD")
    run("worktree", "add", "-b", "work", tree)
    if unpushed:
        run("commit", "--allow-empty", "-m", "second", cwd=tree)
        (tmp_path / "tree" / "new.txt").write_text("not committed")
    window = main_window.Cockpit()
    window.sessions[tree] = {"id": "1", "name": "T", "task": 1}
    window.refresh()
    cli_todo.add("fix", "one")
    cli_todo.update(1, state="ask", session=tree)
    monkeypatch.setattr(window, "look", lambda worker, title, work, done: done(work()))
    asked, reply = [], [main_window.QMessageBox.No]
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or reply[0])

    window.todos.abandon.emit(1)
    assert cli_todo.load() and tree in window.sessions and os.path.isdir(tree)
    lost = "loses 1 commit(s) that are nowhere else and 1 uncommitted file(s)"
    assert (lost if unpushed else "no work that is only there") in asked[0]

    reply[0] = main_window.QMessageBox.Yes
    window.todos.abandon.emit(1)
    assert not cli_todo.load() and tree not in window.sessions
    assert not os.path.isdir(tree)
    assert not subprocess.run(["git", "branch", "--list", "work"], cwd=main, capture_output=True, text=True).stdout
