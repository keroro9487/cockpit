import json

import pytest
from PySide6.QtCore import QRect, QSettings, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QListWidget, QListWidgetItem, QStyleOptionViewItem

from worktree_cockpit import sessions
from worktree_cockpit import window as main_window
from worktree_cockpit.cli import new as cli_new
from worktree_cockpit.terminal import terminal
from worktree_cockpit.widgets.cards import SessionDelegate


class Transcript:
    """Writes the lines Claude Code 2.1 writes for its task tools."""

    def __init__(self, path):
        self.path, self.calls, self.created = path, 0, 0

    def add(self, row):
        with open(self.path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n")

    def call(self, tool, given, result, error=False, **more):
        self.calls += 1
        use = {"type": "tool_use", "id": f"toolu_{self.calls}", "name": tool, "input": given}
        self.add({"message": {"role": "assistant", "content": [use]}, "type": "assistant", **more})
        answer = {"tool_use_id": use["id"], "type": "tool_result", "content": "", "is_error": error}
        self.add({"type": "user", "message": {"role": "user", "content": [answer]}, "toolUseResult": result, **more})

    def create(self, subject, **more):
        self.created += 1
        self.call("TaskCreate", {"subject": subject, "description": "", "activeForm": f"Doing {subject}"},
                  {"task": {"id": str(self.created), "subject": subject}}, **more)

    def update(self, task, status):
        self.call("TaskUpdate", {"taskId": task, "status": status}, {"success": True, "taskId": task})


@pytest.fixture
def transcript(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions.os.path, "expanduser", lambda path: path.replace("~", str(tmp_path), 1))
    monkeypatch.setattr(sessions, "_task_lists", {})
    folder = tmp_path / ".claude/projects/p"
    folder.mkdir(parents=True)
    return Transcript(folder / "s.jsonl")


def progress():
    return sessions.task_progress("s")


def test_no_task_list_shows_nothing(transcript):
    assert progress() == ""  # no transcript yet
    transcript.add({"type": "user", "message": {"role": "user", "content": 'say "name":"TaskCreate"'}})
    assert progress() == ""


def test_tasks_are_counted_as_they_move_on(transcript):
    for subject in "ABC":
        transcript.create(subject)
    assert progress() == "0/3"
    transcript.update("1", "in_progress")
    assert progress() == "0/3 Doing A"
    transcript.update("1", "completed")
    transcript.update("2", "in_progress")
    assert progress() == "1/3 Doing B"
    transcript.update("3", "deleted")
    assert progress() == "1/2 Doing B"
    transcript.update("2", "completed")
    assert progress() == "2/2"
    transcript.create("D")  # the finished list makes way for the next one
    assert progress() == "0/1"


def test_a_list_from_long_ago_is_found(transcript):
    transcript.create("A")
    transcript.update("1", "in_progress")
    for _ in range(20):
        transcript.add({"type": "user", "message": {"role": "user", "content": "x" * 50000}})
    assert progress() == "0/1 Doing A"


def test_todo_write_replaces_the_list(transcript):
    todos = [{"content": "A", "status": "completed", "activeForm": "Doing A"},
             {"content": "測試", "status": "in_progress", "activeForm": "跑測試"}]
    transcript.call("TodoWrite", {"todos": todos}, {"oldTodos": [], "newTodos": todos})
    assert progress() == "1/2 跑測試"
    transcript.call("TodoWrite", {"todos": []}, {"oldTodos": todos, "newTodos": []})
    assert progress() == ""


def test_failed_calls_and_subagents_do_not_count(transcript):
    transcript.create("A")
    transcript.create("B", isSidechain=True)
    transcript.call("TaskCreate", {"subject": "C"}, "Error: denied", error=True)
    assert progress() == "0/1"


def test_a_line_still_being_written_is_read_once_complete(transcript):
    transcript.create("A")
    data = transcript.path.read_bytes()
    transcript.path.write_bytes(data[:-20])
    assert progress() == ""
    transcript.path.write_bytes(data)
    assert progress() == "0/1"


def test_a_rewritten_transcript_is_read_anew(transcript):
    transcript.create("A")
    transcript.create("B")
    assert progress() == "0/2"
    transcript.path.write_bytes(b"")
    assert progress() == ""


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def isolated(app, monkeypatch, tmp_path):
    """Windows made in the test have settings and state of their own."""
    monkeypatch.setattr(main_window, "QSettings",
                        lambda *names: QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    for name in ("STATE", "REQUESTS", "NOTES"):
        monkeypatch.setattr(cli_new, name, str(tmp_path / name))
    monkeypatch.setattr(main_window.Cockpit, "poll", lambda self: None)


def test_the_card_of_a_session_with_tasks_shows_them(isolated, transcript):
    transcript.create("A")
    transcript.update("1", "in_progress")
    window = main_window.Cockpit()
    window.sessions = {"/tmp/a": {"id": "s", "name": "a"}, "/tmp/b": {"id": "other", "name": "b"}}
    window.refresh()
    items = {i.data(Qt.UserRole): i for i in map(window.list.item, range(window.list.count()))}
    shown = {path: item.data(SessionDelegate.PROGRESS) for path, item in items.items()}
    assert shown == {main_window.ASK: "", "/tmp/a": "0/1 Doing A", "/tmp/b": ""}
    assert "Tasks: 0/1 Doing A" in items["/tmp/a"].toolTip() and "Tasks" not in items["/tmp/b"].toolTip()


def test_progress_is_drawn_at_the_right_of_the_name(app):
    rows = QListWidget()
    item = QListWidgetItem("name\nprompt · idle", rows)
    item.setData(Qt.UserRole, "/tmp/a")
    item.setForeground(QColor("green"))

    def paint(progress):
        item.setData(SessionDelegate.PROGRESS, progress)
        image = QImage(400, 60, QImage.Format_RGB32)
        image.fill(0)
        option = QStyleOptionViewItem()
        option.rect = image.rect()
        painter = QPainter(image)
        SessionDelegate().paint(painter, option, rows.indexFromItem(item))
        painter.end()
        return image

    without, with_tasks = paint(""), paint("1/3 Doing B")
    left, right = QRect(0, 0, 200, 60), QRect(200, 0, 200, 60)
    assert without.copy(left) == with_tasks.copy(left)
    assert without.copy(right) != with_tasks.copy(right)


def test_the_task_list_setting_reaches_a_claude_started_after_a_restart(isolated, monkeypatch, tmp_path):
    started = []

    def console(cwd, argv, env, rows, cols):
        started.append((argv[0], env.get("CLAUDE_CODE_ENABLE_TODO_TOOLS"), "PATH" in env))
        raise OSError

    monkeypatch.setattr(terminal, "Console", console)
    monkeypatch.delenv("CLAUDE_CODE_ENABLE_TODO_TOOLS", raising=False)

    def start():
        window = main_window.Cockpit()  # as after a restart
        window.sessions = {str(tmp_path): {"id": "s", "name": "a"}}
        window.show_session(str(tmp_path))
        window.terminals[str(tmp_path)].pty.start(24, 80)  # what the page does once it is there
        return window

    window = start()
    for on, result in ((True, main_window.QDialog.Rejected), (True, main_window.QDialog.Accepted),
                       (False, main_window.QDialog.Accepted)):
        def fill(dialog):
            dialog.task_list.setChecked(on)
            return result

        monkeypatch.setattr(main_window.SettingsDialog, "exec", fill)
        window.edit_settings()
        window.settings.sync()
        window = start()
    assert started == [("claude", value, True) for value in (None, None, "1", None)]
