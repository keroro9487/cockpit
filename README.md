# Claude Cockpit

One desktop window that runs several Claude Code sessions side by side, each in its own git worktree.
Left: sessions and a shared to-do list. Center: the selected session's Claude. Right: git pane for its worktree.

## Requirements

- Linux (uses `pty`, `fcntl` and `termios`; does not run on Windows or macOS as is)
- Python 3.10+
- Node.js and npm (for xterm.js)
- Git
- [Claude Code](https://code.claude.com) CLI on `PATH` as `claude`
- The `gitui` module (the Git pane is built on it, see below)

## Install

```sh
git clone https://github.com/keroro9487/cockpit.git
cd cockpit

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

npm install
```

## Run

```sh
.venv/bin/python cockpit.py
```

`run.sh` runs the same thing with a venv at `~/tools/git_ui/.venv`; use it only if that is where your PySide6 lives.

## Tests

```sh
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q
```

## Known gaps

- **`gitui` is not included.** `cockpit.py` imports it from `~/tools/git_ui` and `terminal.py` depends on
  xterm.js from `npm install`. Until `gitui` is packaged or vendored, the app will not start outside the
  author's machine.
- **Personal paths are hard-coded:** `~/work/ad` (worktrees and new-session notes), `~/work/ask` (side chat),
  `~/script/will_git.py` (worktree helper), `~/.config/claude_cockpit/repos.md`. They are not settings yet,
  so change the constants in the source to match your setup.
- `instructions.md` is appended to each Claude session's system prompt. It describes the author's workflow
  (Jira keys, worktree layout); edit it to fit yours.
