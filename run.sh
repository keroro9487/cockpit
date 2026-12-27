#!/bin/sh
HERE=$(cd "$(dirname "$0")" && pwd)
exec "$HERE/.venv/bin/python" "$HERE/worktree_cockpit" "$@"
