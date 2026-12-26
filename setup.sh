#!/bin/sh
# Creates .venv and installs everything Claude Cockpit needs.
set -e
cd "$(dirname "$0")"
python3 -c "import sys; sys.exit(sys.version_info < (3, 11))" || { echo "Python 3.11 or newer is required."; exit 1; }
[ -d .venv ] || python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm install
command -v claude >/dev/null || echo "Note: claude is not on PATH. Install Claude Code first."
echo "Done. Start the app with ./run.sh"
