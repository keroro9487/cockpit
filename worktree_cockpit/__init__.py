"""Worktree Cockpit."""
import os

# Set for a copy of the app that runs beside the one in daily use, to try out a worktree's code: it keeps its state
# and settings under a name of its own. What the app starts inherits the variable, so its sessions use that state too
PREVIEW = bool(os.environ.get("WORKTREE_COCKPIT_PREVIEW"))
APP = "worktree_cockpit_preview" if PREVIEW else "worktree_cockpit"  # names the folders and the settings
