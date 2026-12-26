import subprocess
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QStyleOptionViewItem

import cockpit
import cockpit_new
import cockpit_todo
import git_pane
import sessions
import todo_panel


@pytest.fixture(autouse=True)
def state(monkeypatch, tmp_path):
    """Keep the tests away from the real settings, requests and repository list."""

    class Ini(QSettings):  # QSettings.setPath() cannot move the Windows registry
        def __init__(self, organization, application):
            super().__init__(str(tmp_path / f"{organization}.{application}.ini"), QSettings.IniFormat)

    monkeypatch.setattr(cockpit, "QSettings", Ini)
    monkeypatch.setattr(cockpit_new, "STATE", str(tmp_path / "state"))
    monkeypatch.setattr(cockpit_new, "REQUESTS", str(tmp_path / "state/requests"))
    monkeypatch.setattr(cockpit_new, "NOTES", str(tmp_path / "repos.md"))


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("entry, text", [
    ({"status": "waiting", "waitingFor": "input needed"}, "needs you: input needed"),
    ({"status": "busy"}, "working"),
    ({"status": "idle"}, "idle"),
    ({}, "starting"),
])
def test_status_label(entry, text):
    assert cockpit.status_label(entry)[0] == text


def test_git_panel_follows_repo_and_takes_no_shortcuts(app, tmp_path):
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    (tmp_path / "new.txt").write_text("x\n")
    panel = cockpit.GitPanel()
    assert all(a.shortcut().isEmpty() for a in panel.findChildren(QAction))
    panel.set_repo(str(tmp_path))
    assert "Local changes" in panel.log.topLevelItem(0).text(1)
    panel.set_repo(None)
    assert panel.log.topLevelItemCount() == 0 and panel.files.topLevelItemCount() == 0


def test_sessions_are_kept_and_nothing_runs_until_picked(app, monkeypatch, tmp_path):
    monkeypatch.setattr(cockpit.Cockpit, "poll", lambda self: None)
    first = cockpit.Cockpit()
    first.sessions = {"/tmp/b": {"id": "2", "name": "B"}, "/tmp/a": {"id": "1", "name": "A"}}
    first.save()
    first.settings.sync()
    window = cockpit.Cockpit()
    assert [window.list.item(i).text() for i in range(window.list.count())] == ["B\nb · closed", "A\na · closed"]
    assert window.current is None and not window.terminals
    window.remove("/tmp/b")
    assert list(window.sessions) == ["/tmp/a"] and window.list.count() == 1


def test_resume_only_a_conversation_that_exists(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # what Windows reads
    assert cockpit.claude_argv("x", "n")[1] == "--session-id"
    (tmp_path / ".claude/projects/p").mkdir(parents=True)
    (tmp_path / ".claude/projects/p/x.jsonl").write_text("")
    argv = cockpit.claude_argv("x", "n", "hi")
    assert argv[:6] == ["claude", "--resume", "x", "--name", "n", "--append-system-prompt"]
    assert f"{sessions.script_command('cockpit_new.py')} --list" in argv[6] and "{" not in argv[6]
    assert argv[7:] == ["--", "hi"]


def test_repo_without_commits_runs_in_its_own_folder(app, monkeypatch, tmp_path):
    repo = str(tmp_path / "fresh")
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    monkeypatch.setattr(cockpit.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(cockpit.Cockpit, "select", lambda self, path, prompt="": None)

    window = cockpit.Cockpit()
    window.form.select_repo(repo)
    window.start_from_form()
    assert window.sessions[repo]["name"] == "fresh:main"


def test_an_existing_session_is_offered_instead_of_a_new_one(app, monkeypatch, tmp_path):
    repo = str(tmp_path / "fresh")
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    monkeypatch.setattr(cockpit.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(cockpit.Cockpit, "select", lambda self, path, prompt="": None)
    window = cockpit.Cockpit()
    window.form.select_repo(repo)
    assert window.new_button.text() == "New Session"
    window.start_from_form()
    assert window.new_button.text() == "Go to Session"
    window.form.branch.setCurrentText("other")
    assert window.new_button.text() == "New Session"

    dialog = cockpit.SuggestionDialog(window, [repo], window.sessions, repo, "", "fix it")
    ok = dialog.buttons.button(QDialogButtonBox.Ok)
    assert ok.text() == "Go to Session" and "Not sent: fix it" in dialog.message.text()
    dialog.form.branch.setCurrentText("other")
    assert ok.text() == "OK" and dialog.message.text() == "First message: fix it"

    window.form.branch.setCurrentText("")
    window.remove(next(iter(window.sessions)))
    assert window.new_button.text() == "New Session"


@pytest.mark.parametrize("seconds, text", [(59, ""), (240, " · 4m"), (3900, " · 1h 5m")])
def test_age_label(seconds, text):
    assert cockpit.age_label(seconds) == text


@pytest.fixture
def two(app, monkeypatch, tmp_path):
    """A window with two sessions whose Claude status the test sets."""
    monkeypatch.setattr(cockpit.Cockpit, "poll", lambda self: None)
    status = {"/tmp/a": "busy", "/tmp/b": "busy"}
    monkeypatch.setattr(cockpit.Cockpit, "live", lambda self, path: {"status": status.get(path)})
    window = cockpit.Cockpit()
    window.sessions = {path: {"id": path, "name": path} for path in status}
    window.refresh()
    return window, status


def test_flash_when_a_session_needs_you_or_finishes(two, monkeypatch):
    window, status = two
    flashes = []
    monkeypatch.setattr(cockpit.QApplication, "alert", lambda *a: flashes.append(1))
    for state, total in (("waiting", 1), ("waiting", 1), ("busy", 1), ("idle", 2)):
        status["/tmp/a"] = state
        window.refresh()
        assert len(flashes) == total


def test_commands_are_sent_only_to_an_idle_claude(two, monkeypatch):
    window, status = two
    sent = []
    pty = SimpleNamespace(input=sent.append, exited=False)
    window.terminals["/tmp/a"] = terminal = cockpit.QWidget()
    terminal.pty = pty
    window.tabs_of("/tmp/a").addTab(terminal, "Claude")
    window.current = "/tmp/a"
    monkeypatch.setattr(cockpit.QTimer, "singleShot", lambda ms, context, run: run())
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

    assert window.git.findChild(cockpit.QToolBar).actions()[0] is window.commit_button


@pytest.mark.parametrize("model", ["", "haiku"])
def test_ai_commit_leaves_the_chat_alone(two, monkeypatch, model):
    window, status = two
    sent, started, shown = [], [], []
    monkeypatch.setattr(window, "run", lambda title, cwd, argv, then: started.append((cwd, argv, then)))
    monkeypatch.setattr(cockpit.QMessageBox, "information", lambda parent, title, text: shown.append(text))
    window.terminals["/tmp/a"] = chat = cockpit.QWidget()
    chat.pty = SimpleNamespace(input=sent.append, exited=False)
    window.tabs_of("/tmp/a").addTab(chat, "Claude")
    window.current = "/tmp/a"
    status["/tmp/a"] = "idle"
    window.refresh()
    window.settings.setValue("commit_model", model)
    monkeypatch.setattr(cockpit, "has_transcript", lambda session_id: True)

    window.commit_button.trigger()
    window.refresh()
    assert not window.commit_button.isEnabled()  # until it is done
    (cwd, argv, then), = started
    assert cwd == "/tmp/a" and argv[:3] == ["claude", "-p", cockpit.COMMIT_PROMPT]
    assert (argv[argv.index("--model") + 1] if "--model" in argv else "") == model and "--fork-session" in argv
    assert not sent and window.tabs_of("/tmp/a").count() == 1

    then(0, "Committed abc123")
    assert shown == ["Committed abc123"] and window.commit_button.isEnabled()


def test_keys_move_between_sessions(two):
    window, status = two
    window.step_session(1)
    assert window.current == "/tmp/a"
    window.step_session(-1)
    assert window.current == "/tmp/b"
    window.next_waiting()
    assert window.current == "/tmp/b"
    status["/tmp/a"] = "waiting"
    window.next_waiting()
    assert window.current == "/tmp/a"


def test_filter_hides_sessions_and_keys_skip_them(two):
    window, status = two
    status["/tmp/b"] = "waiting"
    window.refresh()
    window.filter.setText("needs B")
    assert [window.list.item(i).isHidden() for i in range(2)] == [True, False]
    for step in (1, 1, -1):
        window.step_session(step)
        assert window.current == "/tmp/b"
    window.filter.clear()
    window.step_session(1)
    assert window.current == "/tmp/a"


def test_suggested_session_is_shown_once_and_starts_on_ok(app, monkeypatch, tmp_path, capsys):
    repo = str(tmp_path / "work/fresh")
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    monkeypatch.setattr(cockpit.Cockpit, "poll", lambda self: None)
    started, shown = [], []
    monkeypatch.setattr(cockpit.Cockpit, "select", lambda self, path, prompt="": started.append((path, prompt)))
    cockpit.QSettings("claude_cockpit", "cockpit").setValue("repos_dir", str(tmp_path / "work"))
    window = cockpit.Cockpit()

    cockpit_new.main(["--list"])
    assert repo in capsys.readouterr().out
    cockpit_new.main(["--repo", "fresh", "--prompt", "fix\n  it"])

    def confirm(dialog):
        window.take_request()  # poll() while the dialog is open
        shown.append((*dialog.form.choice(), dialog.message.text()))
        assert not any(b.autoDefault() or b.isDefault() for b in dialog.buttons.buttons())
        return cockpit.QDialog.Accepted

    monkeypatch.setattr(cockpit.SuggestionDialog, "exec", confirm)
    window.take_request()
    window.take_request()
    assert shown == [(repo, "", "First message: fix it")]
    assert started == [(repo, "fix it")]


@pytest.mark.parametrize("args", [["--repo", "nowhere"], ["--repo", ".", "--branch", "a b"]])
def test_bad_suggestion_is_refused(args):
    with pytest.raises(SystemExit) as refused:
        cockpit_new.main(args)
    assert refused.value.code
    assert not cockpit_new.glob.glob(cockpit_new.REQUESTS + "/*")


@pytest.mark.parametrize("answer, closes", [("No", False), ("Yes", True)])
def test_close_asks_while_claude_is_not_finished(two, monkeypatch, answer, closes):
    window, _ = two
    monkeypatch.setattr(cockpit.QMessageBox, "question", lambda *a: getattr(cockpit.QMessageBox, answer))
    assert window.close() is closes


def test_side_chat_starts_on_click_and_is_resumed(app, monkeypatch, tmp_path):
    monkeypatch.setattr(cockpit.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(cockpit, "ASK_DIR", str(tmp_path / "ask"))
    started = []

    class Fake(cockpit.QWidget):
        def __init__(self, cwd, argv):
            super().__init__()
            started.append((cwd, argv[2]))
            self.pty = type("P", (), {"exited": False, "pid": 7, "alt_key": type("S", (), {"connect": print})})

        def dispose(self):
            pass

    monkeypatch.setattr(cockpit, "Terminal", Fake)
    window = cockpit.Cockpit()
    assert not started
    window.side.tabBarClicked.emit(1)
    window.side.tabBarClicked.emit(1)
    assert started == [(str(tmp_path / "ask"), window.ask_id)] and window.side.currentIndex() == 1
    window.others = [{"pid": 7, "status": "busy"}]
    monkeypatch.setattr(cockpit.QMessageBox, "question", lambda *a: cockpit.QMessageBox.No)
    assert not window.close()
    window.ask.pty.exited = True
    window.open_ask()
    assert len(started) == 2
    window.settings.sync()
    assert cockpit.Cockpit().ask_id == window.ask_id


def test_todo_list_is_shared_by_app_and_claude(app, capsys):
    panel = cockpit.TodoPanel()
    panel.entry.setText("  write   tests ")
    panel.add()
    cockpit_todo.main(["add", "review PR"])
    panel.load()
    assert [panel.list.item(i).text() for i in range(panel.list.count())] == ["write tests", "review PR"]

    panel.list.item(1).setText("review the PR")
    panel.list.item(0).setCheckState(cockpit.Qt.Checked)
    capsys.readouterr()
    cockpit_todo.main(["list"])
    assert capsys.readouterr().out == "  1 [x] write tests\n  2 [ ] review the PR\n"
    assert panel.list.item(2).font().strikeOut()

    panel.toggle_star(panel.list.item(0))
    assert panel.list.item(0).data(cockpit.Qt.BackgroundRole) == cockpit.QColor(todo_panel.STAR_BACKGROUND)
    assert panel.list.item(0).text() == "review the PR"  # the star is only drawn
    capsys.readouterr()
    cockpit_todo.main(["list"])
    assert "  2 [ ] ★ review the PR\n" in capsys.readouterr().out
    cockpit_todo.main(["unstar", "2"])
    panel.load()
    assert panel.list.item(0).data(cockpit.Qt.BackgroundRole) is None
    cockpit_todo.main(["star", "2"])

    assert [panel.list.item(i).data(cockpit.Qt.UserRole) for i in range(3)] == [2, None, 1]  # done ones below
    panel.delete(panel.list.item(1))  # the separator is not a task
    assert panel.list.count() == 3

    panel.delete(panel.list.item(2))
    cockpit_todo.main(["done", "2"])
    panel.load()
    assert panel.list.count() == 2 and panel.list.item(1).checkState() == cockpit.Qt.Checked
    with pytest.raises(SystemExit):
        cockpit_todo.main(["rm", "1"])


def test_todo_drag_and_star_click(app):
    for text in ("a", "b", "c"):
        cockpit_todo.add(text)
    panel = cockpit.TodoPanel()
    texts = lambda: [panel.list.item(i).text() for i in range(panel.list.count())]
    panel.list.drop_at(panel.list.item(2), 0)
    assert texts() == ["c", "a", "b"]
    panel.list.drop_at(panel.list.item(0), 3)
    assert texts() == ["a", "b", "c"]

    panel.resize(300, 300)
    panel.show()
    delegate, index = panel.list.itemDelegate(), panel.list.indexFromItem(panel.list.item(1))
    option = QStyleOptionViewItem()
    option.initFrom(panel.list)
    option.widget, option.rect = panel.list, panel.list.visualItemRect(panel.list.item(1))
    option.features |= QStyleOptionViewItem.HasCheckIndicator
    pos = delegate.star_rect(option, index).center()
    for starred in (True, False):
        QTest.mouseClick(panel.list.viewport(), cockpit.Qt.LeftButton, pos=pos)
        assert cockpit_todo.load()[1].get("star") is starred


def test_font_setting_is_kept_on_ok_and_restored_on_cancel(app, monkeypatch, tmp_path):
    monkeypatch.setattr(cockpit.Cockpit, "poll", lambda self: None)
    monkeypatch.setattr(cockpit.Terminal, "font_choice", cockpit.Terminal.font_choice)
    window = cockpit.Cockpit()
    for answer, size in ((cockpit.QDialog.Accepted, 20), (cockpit.QDialog.Rejected, 30)):
        monkeypatch.setattr(cockpit.SettingsDialog, "exec",
                            lambda dialog, size=size, answer=answer: dialog.size.setValue(size) or answer)
        window.edit_settings()
    assert cockpit.Terminal.font_choice[1] == 20
    assert int(window.settings.value("font_size")) == 20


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
    panel = cockpit.GitPanel()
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
    monkeypatch.setattr(cockpit.Cockpit, "poll", lambda self: None)
    window = cockpit.Cockpit()
    asked, created = [], []
    answers = iter(["", folder])
    monkeypatch.setattr(cockpit.QFileDialog, "getExistingDirectory", lambda *a: asked.append(1) or next(answers))
    monkeypatch.setattr(window, "run", lambda title, cwd, argv, then: created.append(argv))

    window.new_session(repo, "one")  # cancelled
    assert not created
    window.new_session(repo, "two")
    window.new_session(repo, "three")
    assert len(asked) == 2
    assert [argv[-1] for argv in created] == [cockpit.os.path.join(folder, "proj", b) for b in ("two", "three")]


def test_path_settings_are_kept_and_applied(app, monkeypatch, tmp_path):
    repo = str(tmp_path / "repos/proj")
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
    monkeypatch.setattr(cockpit.Cockpit, "poll", lambda self: None)
    window = cockpit.Cockpit()
    assert window.form.repo.count() == 0 and cockpit_new.known_repos() == []

    def fill(dialog):
        dialog.paths["repos_dir"].line.setText(str(tmp_path / "repos"))
        dialog.paths["diff_tool"].line.setText(" code --wait --diff ")
        return cockpit.QDialog.Accepted

    monkeypatch.setattr(cockpit.SettingsDialog, "exec", fill)
    window.edit_settings()
    assert window.form.repo.itemData(0) == repo and cockpit_new.known_repos() == [repo]
    assert window.git.diff_tool == "code --wait --diff"
    assert cockpit.Cockpit().git.diff_tool == "code --wait --diff"
