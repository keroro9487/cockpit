# Claude Cockpit

One desktop window that runs several Claude Code sessions side by side, each in its own git worktree.
Left: sessions and a shared to-do list. Center: the selected session's Claude, plus shell tabs.
Right: a git pane for its worktree, and a side chat.

## Requirements

- Windows 10 1809 or newer, or Linux (macOS is untested)
- Python 3.10 or newer
- Node.js and npm
- Git (on Windows: [Git for Windows](https://git-scm.com/download/win))
- [Claude Code](https://code.claude.com), installed and logged in, with `claude` on `PATH`.
  On Windows use the native installer (`claude.exe`).

## Install and run

Windows:

```bat
git clone https://github.com/keroro9487/cockpit.git
cd cockpit
.\setup.bat
.\run.bat
```

Linux:

```sh
git clone https://github.com/keroro9487/cockpit.git
cd cockpit
./setup.sh
./run.sh
```

## Using it

- **New Session**: pick a repository and a branch above the button. With a branch, Claude runs in a worktree of its own,
  by default `~/work/ad/wt/<project>/<branch>`. With the branch left empty, it runs in the repository folder.
  A worktree has one session: where there is one already, the button reads **Go to Session**.
- **Terminal** opens a shell (PowerShell on Windows) in the session's worktree.
- Closing the app stops Claude. Picking the session again resumes the conversation.
- Alt+Up / Down switch sessions, Alt+Left / Right switch tabs, Alt+J jumps to the next session that needs you.
- Ctrl+Shift+C / V copy and paste.

## Optional setup

- `~/.config/claude_cockpit/repos.md`: notes on which repository covers what, read by Claude when you ask it
  to start a task.
- `~/script/will_git.py`: if present, it creates worktrees instead of `git worktree add`. It is run as
  `will_git.py wt <branch>` in the repository and must print the worktree path last.
- `instructions.md` is appended to every session's system prompt. It mentions Jira tickets; edit it to
  fit your workflow.

## Tests

```sh
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q        # Linux
```

```powershell
$env:QT_QPA_PLATFORM="offscreen"; .venv\Scripts\python -m pytest -q    # Windows
```

## Credits

The git pane (`git_ops.py`, `git_pane.py`) comes from git_ui, MIT license, see [gitui.LICENSE](gitui.LICENSE).
