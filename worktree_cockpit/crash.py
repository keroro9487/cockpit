"""Uncaught errors go to a log file: run.bat starts the app with pythonw, which has nowhere to print them.

Standard library only: this must work when the app's own imports fail."""
import os
import sys
import threading
import time
import traceback

from worktree_cockpit.cli import new as cli_new

started = False  # the window is up: from then on an error is only logged


def log_path():
    return os.path.join(cli_new.STATE, "cockpit.log")


def record(kind, error, trace):
    text = "".join(traceback.format_exception(kind, error, trace))
    try:
        os.makedirs(cli_new.STATE, exist_ok=True)
        with open(log_path(), "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}\n{text}")
    except OSError:
        pass  # an error while reporting one would hide it
    if sys.stderr:
        sys.stderr.write(text)


def tell(message):
    """A message box that needs no Qt, which may be what failed to load."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "Worktree Cockpit", 0x10)  # error icon


def on_error(kind, error, trace):
    record(kind, error, trace)
    if not started:
        tell(f"Worktree Cockpit could not start:\n\n{kind.__name__}: {error}\n\nDetails: {log_path()}")


def install():
    sys.excepthook = on_error
    threading.excepthook = lambda args: record(args.exc_type, args.exc_value, args.exc_traceback)
