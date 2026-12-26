#!/usr/bin/env python3
"""The to-do list shown in Claude Cockpit. The app and the Claude sessions both change it through here."""
import argparse
import contextlib
import fcntl
import json
import os
import sys

import cockpit_new


def load():
    """[{"id", "text", "done", "star"}], in the user's order. "star" marks priority; it may be missing."""
    try:
        with open(os.path.join(cockpit_new.STATE, "todos.json")) as f:
            return json.load(f)
    except FileNotFoundError:
        return []


@contextlib.contextmanager
def changing():
    """The list, to modify in place. Locked, so that two writers do not lose each other's changes."""
    os.makedirs(cockpit_new.STATE, exist_ok=True)
    path = os.path.join(cockpit_new.STATE, "todos.json")
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        todos = load()
        yield todos
        with open(path + ".tmp", "w") as f:  # a reader must not see half a file
            json.dump(todos, f)
        os.replace(path + ".tmp", path)


def add(text):
    text = " ".join(text.split())
    if text:
        with changing() as todos:
            todos.append({"id": max((t["id"] for t in todos), default=0) + 1, "text": text, "done": False})


def update(number, **fields):
    """Set text, done or star of one task. False if there is no such task."""
    with changing() as todos:
        found = [t for t in todos if t["id"] == number]
        for todo in found:
            todo.update(fields)
    return bool(found)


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
    for name in ("done", "undo", "star", "unstar", "rm"):
        commands.add_parser(name).add_argument("id", type=int)
    edit = commands.add_parser("edit")
    edit.add_argument("id", type=int)
    edit.add_argument("text")
    args = parser.parse_args(argv)
    if args.command == "add":
        add(args.text)
    elif args.command != "list":
        if not any(t["id"] == args.id for t in load()):
            sys.exit(f"no task {args.id} (see list)")
        if args.command == "rm":
            remove(args.id)
        elif args.command == "edit":
            update(args.id, text=" ".join(args.text.split()))
        elif args.command in ("star", "unstar"):
            update(args.id, star=args.command == "star")
        else:
            update(args.id, done=args.command == "done")
    for todo in load():
        print(f"{todo['id']:>3} [{'x' if todo['done'] else ' '}] {'★ ' if todo.get('star') else ''}{todo['text']}")


if __name__ == "__main__":
    main()
