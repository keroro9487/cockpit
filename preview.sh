#!/bin/sh
# Runs this worktree's code beside the app in daily use, with state of its own and the main checkout's .venv.
HERE=$(cd "$(dirname "$0")" && pwd)
MAIN=$(git -C "$HERE" rev-parse --path-format=absolute --git-common-dir)/..
WORKTREE_COCKPIT_PREVIEW=1 exec "$MAIN/.venv/bin/python" "$HERE/worktree_cockpit" "$@"
