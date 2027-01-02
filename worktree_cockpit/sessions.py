"""What a session runs: its command lines, its checkout, and how its state is worded."""
import glob
import json
import os
import shutil
import sys
import zlib

from PySide6.QtCore import QStandardPaths

from worktree_cockpit.cli import new as cli_new
from worktree_cockpit.git.ops import git, main_checkout, worktrees
from worktree_cockpit.widgets import theme


HERE = os.path.dirname(os.path.abspath(__file__))
# where the side chat runs, unless the settings say otherwise: in the platform's folder for application data
# (one made under the app's old name stays: Claude files the conversation under the folder's path)
ASK_DIR = os.path.normpath(os.path.join(
    cli_new.folder(QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation)), "ask"))
COMMIT_PROMPT = ("Commit the current work: stage only the files that belong to it (no unrelated, generated, "
                 "temporary or secret files), write a commit message that follows this repository's conventions, and "
                 "commit. Do not push. Then list what you committed and what you left out.")
MODELS = ["haiku", "sonnet", "opus"]  # offered in the settings
TASK_MODEL = "sonnet"  # of a task given to Claude, unless the settings say otherwise
COMMIT_TOOLS = ",".join(f"Bash(git {c}:*)" for c in ("status", "diff", "log", "add", "commit"))  # nobody to ask
# typed into the terminal, so one line each
BARE_REPLIES = {"y", "yes", "ok", "okay", "go", "continue", "好", "好的", "可以", "繼續", "是", "對"}
COLORS = ["#2471a3", "#229954", "#d68910", "#7d3c98", "#17a589", "#c0392b", "#ba4a00", "#6c7a96"]


def only_shell_running(pid):
    """Whether a "busy" Claude is at its prompt, with just a background shell still running.

    `claude agents --json` words both as "busy"; the file Claude keeps about its process says "shell".
    """
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    try:
        with open(os.path.join(config, "sessions", f"{pid}.json"), encoding="utf-8") as f:
            return json.load(f).get("status") == "shell"
    except (OSError, ValueError):
        return False


def status_label(entry):
    """(text, color) for the `claude agents --json` entry of one of our Claude processes."""
    status = entry.get("status")
    if status == "waiting":
        return f"needs you: {entry.get('waitingFor', 'input')}", theme.current.red
    if status == "busy":
        return "working", theme.current.accent
    if status == "idle":
        return "idle", theme.current.green
    if status == "shell":  # ours, see only_shell_running()
        return "idle, shell running", theme.current.green
    return "starting", theme.current.muted


def age_label(seconds):
    """" · 4m" for how long a session has been in its state, nothing in the first minute."""
    minutes = int(seconds // 60)
    if not minutes:
        return ""
    return f" · {minutes}m" if minutes < 60 else f" · {minutes // 60}h {minutes % 60}m"


def script_command(script):
    """How a Claude runs one of our scripts."""
    path = os.path.join(HERE, script)
    python = sys.executable.replace("pythonw.exe", "python.exe")
    return " ".join(f'"{p}"'.replace("\\", "/") for p in (python, path))  # "/" works in Bash and PowerShell


def shell_argv():
    """The shell of a Terminal tab."""
    if sys.platform == "win32":
        return [shutil.which("pwsh") or "powershell.exe"]
    return [os.environ.get("SHELL", "/bin/bash")]


def run_argv(command):
    """Runs a repository's start command, a line for the shell of a Terminal tab."""
    if sys.platform == "win32":
        return [*shell_argv(), "-NoLogo", "-Command", command]
    return [*shell_argv(), "-c", command]


def worktree_command(folder, repo, branch):
    """(argv, path) that creates a worktree for branch under folder."""
    path = os.path.join(folder, os.path.basename(repo), branch)
    exists = git(repo, "for-each-ref", f"refs/heads/{branch}", f"refs/remotes/*/{branch}")
    return ["git", "worktree", "add", *([path, branch] if exists else ["-b", branch, path])], path


def has_transcript(session_id):
    return bool(glob.glob(os.path.expanduser(f"~/.claude/projects/*/{session_id}.jsonl")))


_prompts = {}  # session id -> (transcript, size when read, prompt)


def last_prompt(session_id):
    """The last thing the user asked in that conversation, on one line, "" if nothing yet. A bare reply such as
    "yes" says nothing about the work, so it is passed over. Only the end of the transcript is read, and only
    after it has grown, as it is asked for every session on every poll."""
    path, size, prompt = _prompts.get(session_id, ("", -1, ""))
    if not path:
        path = next(iter(glob.glob(os.path.expanduser(f"~/.claude/projects/*/{session_id}.jsonl"))), "")
    try:
        now = os.path.getsize(path)
        if now == size:
            return prompt
        with open(path, "rb") as f:
            f.seek(max(0, now - 262144))
            lines = f.read().splitlines()
    except OSError:
        return prompt
    for line in reversed(lines):
        if line.startswith(b'{"type":"last-prompt"'):
            try:
                found = " ".join(json.loads(line).get("lastPrompt", "").split())
            except ValueError:  # still being written
                continue
            if found and found.lower().strip(" .!") not in BARE_REPLIES:
                prompt = found
                break
    _prompts[session_id] = path, now, prompt
    return prompt


class TaskList:
    """The task list Claude keeps in a conversation, followed through its transcript. The list may have been made
    long ago, so the first read is of the whole file, and each later one of what has been added since."""

    NAMES = tuple(f'"name":"{name}"'.encode() for name in ("TaskCreate", "TaskUpdate", "TodoWrite"))

    def __init__(self, path):
        self.path = path
        self.reset()

    def reset(self):
        self.offset = 0
        self.calls = {}  # id of a call without a result yet -> (tool, input)
        self.tasks = {}  # task id -> {"status", "subject", "activeForm"}

    def read(self):
        try:
            size = os.path.getsize(self.path)
            if size == self.offset:
                return
            if size < self.offset:  # rewritten
                self.reset()
            with open(self.path, "rb") as f:
                f.seek(self.offset)
                for line in f:
                    if not line.endswith(b"\n"):  # still being written
                        break
                    self.offset += len(line)
                    # parsing every line would take seconds in a long conversation
                    if any(name in line for name in self.NAMES) or self.calls and b'"tool_result"' in line:
                        self.take(line)
        except OSError:
            pass

    def take(self, line):
        try:
            row = json.loads(line)
        except ValueError:
            return
        if row.get("type") not in ("assistant", "user") or row.get("isSidechain"):  # a subagent has its own list
            return
        content = row.get("message", {}).get("content")
        for part in content if isinstance(content, list) else ():
            if part.get("type") == "tool_use" and part.get("name") in ("TaskCreate", "TaskUpdate", "TodoWrite"):
                self.calls[part["id"]] = part["name"], part["input"]
            elif part.get("type") == "tool_result" and part.get("tool_use_id") in self.calls:
                tool, given = self.calls.pop(part["tool_use_id"])
                result = row.get("toolUseResult")
                if not part.get("is_error") and isinstance(result, dict):
                    self.apply(tool, given, result)

    def apply(self, tool, given, result):
        if tool == "TodoWrite":  # gives the whole list each time
            self.tasks = {i: {**todo, "subject": todo.get("content", "")} for i, todo in enumerate(given.get("todos", []))}
        elif tool == "TaskCreate":
            if all(task["status"] == "completed" for task in self.tasks.values()):
                self.tasks = {}  # the next piece of work
            self.tasks[result.get("task", {}).get("id")] = {**given, "status": "pending"}
        elif given.get("status") == "deleted":
            self.tasks.pop(given.get("taskId"), None)
        elif given.get("taskId") in self.tasks:
            self.tasks[given["taskId"]].update(given)

    def label(self):
        """"2/5 Running the tests": how many are done, and the one in progress if there is one. "" without a list."""
        if not self.tasks:
            return ""
        tasks = self.tasks.values()
        done = sum(task.get("status") == "completed" for task in tasks)
        step = next((task.get("activeForm") or task["subject"] for task in tasks if task.get("status") == "in_progress"), "")
        return " ".join(f"{done}/{len(tasks)} {step}".split())


_task_lists = {}  # session id -> TaskList


def task_progress(session_id):
    """How far Claude is with its task list in that conversation, "" if it keeps none."""
    if session_id not in _task_lists:
        path = next(iter(glob.glob(os.path.expanduser(f"~/.claude/projects/*/{session_id}.jsonl"))), "")
        if not path:
            return ""
        _task_lists[session_id] = TaskList(path)
    _task_lists[session_id].read()
    return _task_lists[session_id].label()


# Added to the system prompt, so that it still holds after the session is resumed
TASK_RULES = """
This session was given task {id} of the to-do list to do by itself: the user is not watching. The first message is
the task.

- Before you change anything, read what the task is about. If its goal, or what counts as done, is unclear in a way
  that would change what you build, ask all of that at once with the command below and stop. A clear task is not a
  reason to ask.
- Decide by yourself whatever can be undone, and note what you assumed.
- Do not push, do not delete anything that you did not make, and change nothing outside this worktree. Commit your
  work on this branch.
- When only the user can decide something, first finish everything that does not depend on it. Then run
  `{todo} ask {id} "<the question, the choices and which you would take>"` and stop.
- Before you report, verify the work yourself: run the tests and use what you changed. For a change to a user
  interface, also take a screenshot of the window without showing it on the user's screen (Qt:
  QT_QPA_PLATFORM=offscreen, on Windows with QT_QPA_FONTDIR=C:/Windows/Fonts, and grab()), look at it, and keep it in
  the temporary folder, not in the repository. Fix what you find.
- When the task is done, run `{todo} report {id} "<report>"`. Keep it brief, one short line under each of: Done,
  Tested (say what was not; with the full path of the screenshot), Check (how the user can see that it works: what to
  start or click, and what should then be seen), Assumed, For you to decide. Give only what the user
  needs to accept the work, not how you got there, and leave out a heading with nothing under it. Do not mark the task
  done: the user does that.
"""


def claude_argv(session_id, name, prompt="", worktree_dir="", task=None, model=""):
    """Resume the conversation if it has a transcript, else start one under that id, on model if one is given. A
    resumed one keeps its own model, which the user may have changed."""
    resumed = has_transcript(session_id)
    how = "--resume" if resumed else "--session-id"
    with open(os.path.join(HERE, "instructions.md"), encoding="utf-8") as f:
        instructions = f.read().replace("{script}", script_command("cli/new.py"))
    instructions = instructions.replace("{todo}", script_command("cli/todo.py"))
    instructions = instructions.replace("{notes}", cli_new.NOTES)
    worktrees_in = worktree_dir.replace("\\", "/") or "a folder the app asks the user for"
    instructions = instructions.replace("{worktrees}", worktrees_in)
    if task is not None:
        instructions += TASK_RULES.format(id=task, todo=script_command("cli/todo.py"))
    return ["claude", how, session_id, "--name", name, "--append-system-prompt", instructions,
            *(["--model", model] if model and not resumed else []), *(["--", prompt] if prompt else [])]


def session_color(cwd):
    return COLORS[zlib.crc32(cwd.encode()) % len(COLORS)]


def checkout_of(cwd):
    """Root of the git checkout cwd is in, or None."""
    return (git(cwd, "rev-parse", "--show-toplevel").strip() or None) if os.path.isdir(cwd) else None


def branch_of(repo):
    """Checked-out branch, also in a repository without commits."""
    return git(repo, "symbolic-ref", "--short", "HEAD").strip() or "HEAD"


def head_branch(path):
    """Checked-out branch of the checkout at path, None if detached or unreadable. Without running git, as it
    is asked for every session on every poll."""
    try:
        git_dir = os.path.join(path, ".git")
        if os.path.isfile(git_dir):  # a worktree
            with open(git_dir, encoding="utf-8") as f:
                git_dir = os.path.join(path, f.read().removeprefix("gitdir:").strip())
        with open(os.path.join(git_dir, "HEAD"), encoding="utf-8") as f:
            head = f.read().strip()
    except (OSError, ValueError):
        return None
    return head.removeprefix("ref: refs/heads/") if head.startswith("ref: refs/heads/") else None


def current_name(name, path):
    """A session's name with the branch that is checked out now, if it is still the "repository:branch" that the
    app gave it. A name of the user's own stays."""
    branch = head_branch(path)
    if not branch or ":" not in name:
        return name
    repo, _, old = name.partition(":")
    if old == branch or " " in old:
        return name
    main = main_checkout(path)
    return f"{repo}:{branch}" if main and repo == os.path.basename(main) else name


def checkout_for(repo, branch):
    """Where a session on that branch runs: the repository folder without one, None if it has no worktree yet."""
    path = next((p for p, label in worktrees(repo) if label == branch), None) if branch else repo
    return path and os.path.realpath(path)
