#!/bin/sh
# Uses git_ui's venv, which already has PySide6 with WebEngine.
exec "$HOME/tools/git_ui/.venv/bin/python" "$(dirname "$(readlink -f "$0")")/cockpit.py" "$@"
