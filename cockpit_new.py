#!/usr/bin/env python3
"""Run by a Claude session to suggest a new session; Claude Cockpit shows it for the user to confirm."""
import argparse
import glob
import json
import os
import subprocess
import sys
import time

STATE = os.path.expanduser("~/.local/state/claude_cockpit")
REQUESTS = os.path.join(STATE, "requests")
NOTES = os.path.expanduser("~/.config/claude_cockpit/repos.md")  # which repo covers what
REPOS_FOLDER = "repos_folder"  # in STATE: the folder of the settings


def cloned_in(folder):
    """The main checkouts directly in folder."""
    found = glob.glob(os.path.join(glob.escape(folder), "*", ".git")) if folder else []
    return [os.path.dirname(git) for git in found if os.path.isdir(git)]


def known_repos():
    """The repositories the app has used, and the main checkouts in the repositories folder of its settings."""
    try:
        with open(os.path.join(STATE, REPOS_FOLDER), encoding="utf-8") as f:
            folder = f.read()
    except OSError:
        folder = ""
    try:
        with open(os.path.join(STATE, "repos.json")) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        saved = []
    return sorted({os.path.normpath(r) for r in (*saved, *cloned_in(folder))}, key=os.path.basename)


def git_ok(*args):
    return subprocess.run(["git", *args], capture_output=True).returncode == 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="print the repositories and the notes about them")
    parser.add_argument("--repo", help="path or folder name of the main checkout")
    parser.add_argument("--branch", default="", help="empty: run in the repository folder, without a worktree")
    parser.add_argument("--prompt", default="", help="first message to the new Claude, one line")
    args = parser.parse_args(argv)
    if args.list:
        print("\n".join(known_repos()))
        if os.path.isfile(NOTES):
            with open(NOTES, encoding="utf-8", errors="replace") as f:
                print(f"\nNotes ({NOTES}):\n{f.read()}")
        return
    if not args.repo:
        parser.error("--repo or --list is required")
    matches = [r for r in known_repos() if os.path.basename(r) == args.repo]
    repo = matches[0] if len(matches) == 1 else os.path.abspath(os.path.expanduser(args.repo))
    if not git_ok("-C", repo, "rev-parse", "--git-dir"):
        sys.exit(f"not a git repository: {args.repo} (see --list)")
    if args.branch and (args.branch.startswith("-") or not git_ok("check-ref-format", "--branch", args.branch)):
        sys.exit(f"not a valid branch name: {args.branch}")
    os.makedirs(REQUESTS, exist_ok=True)
    path = os.path.join(REQUESTS, f"{time.time_ns()}.json")
    with open(path + ".tmp", "w") as f:  # the app must not see half a file
        # one line: the dialog shows exactly what will be sent
        json.dump({"repo": repo, "branch": args.branch, "prompt": " ".join(args.prompt.split())}, f)
    os.replace(path + ".tmp", path)
    print("Sent to Claude Cockpit. The user confirms or changes it there; nothing is created before that.")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
