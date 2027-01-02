#!/usr/bin/env python3
"""The to-do lists shown in Worktree Cockpit, one per repository. The app and the Claude sessions both change them
through here."""
import argparse
import contextlib
import json
import os
import sys
import time

if not __package__:  # run by path, as a Claude does: import from the folder of the app package
    sys.path[0] = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from worktree_cockpit.cli import new as cli_new
from worktree_cockpit.git.ops import main_checkout

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

BACKLOG, TODO, IN_PROGRESS, DONE = "Backlog", "To do", "In Progress", "Done"  # the sections of a list
KEEP_DONE = 3  # done tasks of each list; the ones finished before them are deleted


def retrying(action):
    """Windows refuses to open or replace a file for the moment another process is doing the same."""
    for _ in range(50):
        try:
            return action()
        except PermissionError:
            time.sleep(0.02)
    return action()


@contextlib.contextmanager
def locked(path):
    """Hold the lock file at path."""
    with open(path, "a") as lock:
        if sys.platform != "win32":
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield  # closing the file unlocks it
            return
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def repo_of(path):
    """Which list belongs to path: its repository's main checkout, shared by the worktrees; "" outside any."""
    main = main_checkout(path)
    return os.path.normcase(os.path.realpath(main)) if main else ""


def load():
    """[{"id", "text", "done", "star", "repo"}], all repositories', in the user's order. "star" marks priority;
    it and "repo" may be missing, and so may "finished", which counts up in the order the tasks were done."""
    try:
        with retrying(lambda: open(os.path.join(cli_new.STATE, "todos.json"))) as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def tasks(repo):
    """The list of one repository, as repo_of() names it."""
    return [t for t in load() if t.get("repo", "") == repo]


@contextlib.contextmanager
def changing():
    """The list, to modify in place. Locked, so that two writers do not lose each other's changes."""
    os.makedirs(cli_new.STATE, exist_ok=True)
    path = os.path.join(cli_new.STATE, "todos.json")
    with locked(path + ".lock"):
        todos = load()
        yield todos
        with open(path + ".tmp", "w") as f:  # a reader must not see half a file
            json.dump(todos, f)
        retrying(lambda: os.replace(path + ".tmp", path))


def add(text, repo):
    text = " ".join(text.split())
    if text:
        with changing() as todos:
            todos.append({"id": max((t["id"] for t in todos), default=0) + 1, "text": text, "done": False,
                          "repo": repo})


def update(number, **fields):
    """Set text, done or star of one task. False if there is no such task. Finishing one deletes the done tasks
    of its list beyond the KEEP_DONE finished last."""
    with changing() as todos:
        found = [t for t in todos if t["id"] == number]
        for todo in found:
            todo.update(fields)
            if fields.get("done"):
                todo["finished"] = max(t.get("finished", 0) for t in todos) + 1
                done = [t for t in todos if t["done"] and t.get("repo", "") == todo.get("repo", "")]
                done.sort(key=lambda t: t.get("finished", 0))  # stable: uncounted ones stay in list order
                for old in done[:-KEEP_DONE]:
                    todos.remove(old)
    return bool(found)


def hand_back(number, **fields):
    """Set the state or report of a task that was given to Claude, of any repository. False if there is none: an
    id is used again after its task is deleted, and the new one was not given to anybody."""
    with changing() as todos:
        found = [t for t in todos if t["id"] == number and t.get("state")]
        for todo in found:
            todo.update(fields)
    return bool(found)


def section(todo):
    """Where a task is. New ones are in the backlog; the app starts sessions only for those in To do."""
    if todo["done"]:
        return DONE
    state = todo.get("state")
    if state in ("starting", "working", "ask", "review"):  # a session has it
        return IN_PROGRESS
    return TODO if state == "queued" else BACKLOG


def place(number, where, now=False, drop_session=False):
    """Move a task between the backlog and To do; now: to start without waiting for the user to be idle. False if it is
    in neither, or if a session that is no longer tracked has it, unless that is to be dropped with its report."""
    with changing() as todos:
        todo = next((t for t in todos if t["id"] == number), None)
        if not todo or section(todo) not in (BACKLOG, TODO) or todo.get("session") and not drop_session:
            return False
        if where == TODO:
            todo.update(state="queued", now=now, session="", report="", was="", stopped="")
        elif section(todo) == TODO:  # one in the backlog already keeps that it failed
            todo.update(state="", now=False)
    return True


def move(number, before):
    """Put a task in front of the task `before`, or at the end if that is None."""
    with changing() as todos:
        moved = [t for t in todos if t["id"] == number]
        if moved and number != before:
            todos.remove(moved[0])
            todos.insert(next((i for i, t in enumerate(todos) if t["id"] == before), len(todos)), moved[0])


def remove(*numbers):
    with changing() as todos:
        todos[:] = [t for t in todos if t["id"] not in numbers]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    commands.add_parser("add").add_argument("text")
    for name in ("done", "undo", "star", "unstar", "rm", "todo", "backlog"):
        commands.add_parser(name).add_argument("id", type=int)
    edit = commands.add_parser("edit")
    edit.add_argument("id", type=int)
    edit.add_argument("text")
    for name in ("report", "ask"):  # for the session a task was given to
        command = commands.add_parser(name)
        command.add_argument("id", type=int)
        command.add_argument("text")
    args = parser.parse_args(argv)
    if args.command in ("report", "ask"):
        if not hand_back(args.id, state="review" if args.command == "report" else "ask", report=args.text.strip()):
            sys.exit(f"task {args.id} was not given to Claude")
        print("noted")
        return
    repo = repo_of(os.getcwd())
    if args.command == "add":
        add(args.text, repo)
    elif args.command != "list":
        if not any(t["id"] == args.id for t in tasks(repo)):
            sys.exit(f"no task {args.id} (see list)")
        if args.command == "rm":
            remove(args.id)
        elif args.command == "edit":
            update(args.id, text=" ".join(args.text.split()))
        elif args.command in ("todo", "backlog"):
            if not place(args.id, TODO if args.command == "todo" else BACKLOG):
                sys.exit(f"task {args.id} is done, or a session has it")
        elif args.command in ("star", "unstar"):
            update(args.id, star=args.command == "star")
        else:
            update(args.id, done=args.command == "done")
    todos = tasks(repo)
    for title in (BACKLOG, TODO, IN_PROGRESS, DONE):
        found = [t for t in todos if section(t) == title]
        if found:
            print(f"{title}:")
        for todo in found:
            print(f"{todo['id']:>3} [{'x' if todo['done'] else ' '}] {'★ ' if todo.get('star') else ''}{todo['text']}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # a Windows code page cannot print the star
    main()
