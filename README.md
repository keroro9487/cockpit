# Worktree Cockpit

One desktop window that runs several Claude Code sessions side by side, each in its own git worktree.
Left: sessions, the repository's to-do list, and what is watched. Center: the selected session's Claude, plus shell tabs.
Right: a git pane for its worktree, and a side chat.

## Requirements

- Windows 10 1809 or newer, or Linux (macOS is untested)
- [uv](https://docs.astral.sh/uv/), which also fetches Python if needed
- Git (on Windows: [Git for Windows](https://git-scm.com/download/win))
- [Claude Code](https://code.claude.com), installed and logged in, with `claude` on `PATH`.
  On Windows use the native installer (`claude.exe`).

## Install and run

```sh
uv tool install git+https://github.com/keroro9487/cockpit
worktree-cockpit
```

If `worktree-cockpit` is not found, run `uv tool update-shell` and open a new terminal.
`uv tool upgrade worktree-cockpit` updates it.

### From a clone, to work on the app

This needs Python 3.10 or newer.

```sh
git clone https://github.com/keroro9487/cockpit.git
cd cockpit
./setup.sh && ./run.sh          # Linux
.\setup.bat; .\run.bat          # Windows
```

## Using it

- **New Session**: the **+** above the session list asks for a repository and a branch. With a branch, Claude runs in a worktree of its own,
  `<worktree folder>/<project>/<branch>`; the app asks for the folder the first time. With the branch left empty, it runs in the repository folder.
  A worktree has one session: where there is one already, the button reads **Go to Session**.
- **Task progress**: when Claude keeps a task list, its session's card shows how many tasks are done and the current one,
  such as `2/5 Running the tests`. Turn it on
  with **Task list** in the settings; Claude itself decides when to keep a list.
- **Unfinished work** (the hourglass above the list) lists the uncommitted and unpushed work of every repository used here, also
  what no session shows. It looks when you open it. **Show** opens a worktree in the git pane without
  starting Claude. Repositories never used in the app are not looked at, nor are stashes.
- **Finished sessions**: a session whose branch is done with (merged, deleted on the remote, or its folder gone) has a
  card marked **can remove**. Nothing is removed by itself. **Remove N finished sessions** below the list removes them
  all after asking: untick the ones to keep. The same window comes up for **Remove from list…** in a session's right-click menu. Tick **Also
  delete worktree and local branch** there to delete them too. The main checkout, a worktree with uncommitted or
  unpushed work, a branch with commits on no remote and the remote branch are all kept. Ignored files such as `.env`
  go with the worktree for good.
- **Events**: off until turned on for a repository, in **Manage…** of the Watch tab or by right-clicking a session.
  Then every five minutes (or as set) while it is open, the app looks at each session's worktree with `git` and `gh`, without
  starting Claude. It marks the session's card and shows a row above the terminal for: failed CI checks or review comments
  by others on the branch's pull request, a branch behind or conflicting with the branch it grew from (origin's default, or the one the main checkout is on), and a branch that is
  done with (merged, deleted on the remote, or its folder gone). **Give to Claude** sends a prompt for it to the session,
  once its Claude is idle; a branch that is done with offers **Remove session** instead. **Dismiss** hides the row until
  there is something new. Right-click a session to choose what its repository is watched for; a finished session is only
  marked where that is on. CI and review comments need
  the [GitHub CLI](https://cli.github.com), signed in with `gh auth login`; the rest needs only git.
- **Watch** (tab beside the to-do list) shows what needs you in the repository on screen: what those checks found or
  could not check, and what your routines report. Click one to go to its session or read its output. **Manage…** opens
  that repository's routines, what it is checked for (or not at all) and all its results, and how often its
  built-in checks run. A session on the default branch has no branch work to
  check, and reads **not checked**.
- **Routines** (**Manage…** in the Watch tab) are your own checks of a repository: a shell command, where an exit
  code other than 0 means that it needs you, or a prompt for a headless Claude. Each runs every so many minutes or
  hours, or daily, in the repository folder or in each worktree. They run only while the app is open; missed runs are
  made up once. Nobody is asked during a Claude run: a tool that neither the routine nor your Claude settings allow is
  denied, and by default it only reads. A Claude routine that needs you or fails waits until you **Mark as seen** or
  **Run now**. The output window has **Give to Claude**, which sends it to the folder's session, and opens the
  Claude conversation of a Claude routine.
- **Terminal** opens a shell (PowerShell on Windows) in the session's worktree.
- **Run** starts a command of the repository, in a tab of its own in the session's worktree. A repository has a list of
  commands, each with a name, such as `app` for `.\start.cmd -Restart` and `test` for `uv run pytest`. **Run** asks for
  them the first time; **Edit commands…** in the button's menu changes them, for the next run. Each command is a line for
  the shell (PowerShell on Windows). The menu lists them: picking one starts it, or shows its tab if it runs already, and
  the button then stands for it. Several can run at the same time. While the chosen one runs, the button reads
  **Restart** and starts it anew in the same tab; **Stop** in the menu only stops it. When a command ends, its tab stays
  open with its output.
  Closing the app, the tab or the session stops the command and everything it started. If it is a trading app, its
  stop-loss orders then no longer trigger, so Cockpit asks first while the command is running.
- Closing the app stops Claude. Picking the session again resumes the conversation, and the app opens on the session
  you were on last. **Restart** in the toolbar does both, to pick up a new version of the app.
- Alt+Up / Down switch sessions, Alt+Left / Right switch tabs, Alt+J jumps to the next session that needs you,
  Alt+A goes back to the session you were on before.
- Ctrl+Shift+C / V copy and paste.
- Errors are logged to `~/.local/state/worktree_cockpit/cockpit.log`.

## Settings

**Appearance** has the theme and the code font, with one size for the terminals and one for the diff and commit message, and the font size of the rest of the git pane. Ctrl + mouse wheel over a terminal, the diff or the git pane changes its size too. **Terminal background** puts an image behind the text of every terminal, as strong as **Image opacity** says. **Git** has the diff tool and the model of AI Commit. **Claude** has **Task list**, off by default: it gives the sessions Claude's task tools, for the progress on the cards, at the cost of some more tokens. It applies to a Claude started afterwards, so press **Restart**.

| Section | Setting | Empty means |
|---|---|---|
| Folders | Create worktrees in | asked for when the first worktree is made |
| Folders | Run Ask session in | `worktree_cockpit/ask` in the platform's application data folder |
| Git | Diff tool | git's `diff.tool`, else [Meld](https://meldmerge.org) |

The diff tool is for double-clicking a file in the git pane. It is a command that takes two files, such as
`code --wait --diff`.

The themes besides the default are [Base16](https://github.com/tinted-theming/schemes) schemes: to add one, copy its
16 colors into `worktree_cockpit/widgets/schemes.py`. The Claude in the terminal has its own colors; with a light theme, pick a
light one there with `/theme`.

## Optional setup

- `~/.config/worktree_cockpit/repos.md`: notes on which repository covers what, read by Claude when you ask it
  to start a task. A branch naming rule can go there too.
- `worktree_cockpit/instructions.md` is appended to every session's system prompt; edit it to fit your workflow.

## Layout

| Path | Content |
|---|---|
| `worktree_cockpit/window.py` | the main window |
| `worktree_cockpit/crash.py` | logs uncaught errors |
| `worktree_cockpit/watch.py` | events of a worktree: CI, review comments, behind, merged |
| `worktree_cockpit/routines.py` | routines: their schedule, and running them |
| `worktree_cockpit/sessions.py` | what a session runs: command lines, checkout, status |
| `worktree_cockpit/widgets/` | to-do list, event rows, Watch tab, new-session form, dialogs, icons |
| `worktree_cockpit/git/` | the git pane |
| `worktree_cockpit/terminal/` | the terminal widget |
| `worktree_cockpit/cli/` | the scripts a Claude session runs |
| `tests/` | tests |

## Tests

```sh
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q        # Linux
```

```powershell
$env:QT_QPA_PLATFORM="offscreen"; .venv\Scripts\python -m pytest -q    # Windows
```

## License

MIT, see [LICENSE](LICENSE). The terminal is [xterm.js](https://xtermjs.org), MIT license.

## Credits

The git pane (`worktree_cockpit/git`) comes from git_ui, MIT license, see [worktree_cockpit/git/LICENSE](worktree_cockpit/git/LICENSE).
