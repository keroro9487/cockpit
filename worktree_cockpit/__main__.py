"""Starts the app: `worktree-cockpit`, `python -m worktree_cockpit`, or `python path/to/worktree_cockpit`."""
import os
import sys

if not __package__:  # run by path: import from the folder above, not from this one
    sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run():
    from worktree_cockpit import rename

    rename.move()

    from worktree_cockpit import crash

    crash.install()  # before the rest is imported, so that a missing package is reported too

    from worktree_cockpit.window import main

    main()


if __name__ == "__main__":
    run()
