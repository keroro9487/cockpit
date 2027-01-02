"""The app was called Claude Cockpit: move what it saved under that name.

Runs before app.cli.new is imported, which looks up where these folders are."""
import os

from worktree_cockpit import PREVIEW


def move():
    if PREVIEW:  # those folders belong to the app in daily use
        return
    for base in ("~/.local/state", "~/.config"):
        old, new = (os.path.expanduser(f"{base}/{name}") for name in ("claude_cockpit", "worktree_cockpit"))
        if os.path.isdir(old) and not os.path.exists(new):
            try:
                os.rename(old, new)
            except OSError:
                pass  # in use: the old folder stays the one in use
