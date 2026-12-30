"""The bot tasks of a repository: prompts that a headless Claude runs on a schedule. No Qt in here.

A task is a dict. What the user sets: "id", "repo" (as cli.todo.repo_of() names it), "name", "prompt", "hours" (every
so many) or "at" (daily, "HH:MM"), "where" ("main" checkout or all "worktrees"), "tools" (allowed without asking) and
"enabled". What the app keeps: "next" (when it is due), "now" (asked to run), "queue" (folders still to run in),
"state", "summary", "session" and "cwd" (the last run's conversation) and "ran"."""
import datetime
import json
import os

from worktree_cockpit.cli import new as cli_new
from worktree_cockpit.cli.todo import retrying

BLOCKING = ("need_you", "failed")  # one such task holds back all tasks of its repository
# nothing here changes the work: fetch only moves the remote-tracking branches
DEFAULT_TOOLS = "Read,Grep,Glob,Bash(git status:*),Bash(git log:*),Bash(git diff:*),Bash(git fetch:*)"
SCHEMA = json.dumps({"type": "object", "required": ["status", "summary"], "properties": {
    "status": {"enum": ["done", "need_you", "failed"]}, "summary": {"type": "string"}}})
INSTRUCTIONS = ("You run as a scheduled task and nobody is watching: you cannot ask anything. Never discard or "
                "overwrite uncommitted work. If a decision is the user's to make, something was denied that the task "
                "needs, or a merge or rebase conflicts (abort it), stop and report status need_you, saying what is "
                "needed. Report failed if the task could not be done for another reason, else done. Keep the summary "
                "to a few lines.")


def path():
    return os.path.join(cli_new.STATE, "bots.json")


def load():
    """All repositories' tasks, in the order they run in. Only the app writes them, so there is no lock."""
    try:
        with retrying(lambda: open(path(), encoding="utf-8")) as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def save(tasks):
    os.makedirs(cli_new.STATE, exist_ok=True)
    with open(path() + ".tmp", "w", encoding="utf-8") as f:
        json.dump(tasks, f)
    retrying(lambda: os.replace(path() + ".tmp", path()))


def tasks(repo):
    return [t for t in load() if t["repo"] == repo]


def add(repo, fields, now):
    all_tasks = load()
    task = {"id": max((t["id"] for t in all_tasks), default=0) + 1, "repo": repo, "state": "", **fields}
    task["next"] = next_run(task, now)
    save([*all_tasks, task])
    return task["id"]


def update(number, **fields):
    """Change one task; nothing if it has been removed."""
    all_tasks = load()
    for task in all_tasks:
        if task["id"] == number:
            task.update(fields)
    save(all_tasks)


def remove(number):
    save([t for t in load() if t["id"] != number])


def next_run(task, now):
    """When the task is due after now, in seconds since the epoch. Runs missed while the app was closed are one."""
    if not task.get("at"):
        return now + task["hours"] * 3600
    hour, minute = map(int, task["at"].split(":"))
    then = datetime.datetime.fromtimestamp(now).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if then.timestamp() <= now:
        then += datetime.timedelta(days=1)
    return then.timestamp()


def blocked(all_tasks, repo):
    return any(t["repo"] == repo and t["state"] in BLOCKING for t in all_tasks)


def due(all_tasks, now):
    """The task to start in each repository that has nothing running or waiting for the user."""
    held = {t["repo"] for t in all_tasks if t["state"] in (*BLOCKING, "running")}
    found = {}
    for task in all_tasks:
        ready = task.get("now") or task["enabled"] and (task.get("queue") or task["next"] <= now)
        if ready and task["repo"] not in held:
            found.setdefault(task["repo"], task)
    return list(found.values())


def resume(repo):
    """The user has seen to it: let the repository's tasks run again."""
    all_tasks = load()
    for task in all_tasks:
        if task["repo"] == repo and task["state"] in BLOCKING:
            task["state"] = ""
    save(all_tasks)


def argv(task, session_id):
    """The conversation is kept, so that the user can resume it. What `tools` does not allow is denied: the
    permission mode is set, so that the user's default one does not apply."""
    return ["claude", "-p", task["prompt"], "--session-id", session_id, "--name", f"bot: {task['name']}",
            "--output-format", "json", "--json-schema", SCHEMA, "--permission-mode", "manual",
            "--permission-prompts", "none", "--allowedTools", task["tools"],
            "--append-system-prompt", INSTRUCTIONS]


def parse(code, out, err):
    """(state, summary) of a finished run."""
    for line in reversed(out.strip().splitlines()):
        try:
            result = json.loads(line)
            answer = result["structured_output"]
            state, summary = answer["status"], answer["summary"]
        except (ValueError, KeyError, TypeError):
            continue
        if code or result.get("is_error") or state not in ("done", *BLOCKING):
            break
        denied = sorted({d.get("tool_name", "?") for d in result.get("permission_denials") or []})
        return state, summary + (f"\nDenied: {', '.join(denied)}" if denied else "")
    return "failed", (err.strip() or out.strip() or f"claude failed ({code})")[-2000:]
