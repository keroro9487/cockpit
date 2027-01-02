# Worktree Cockpit

One desktop window that runs several Claude Code sessions side by side, each in its own git worktree.
Left: sessions and Watch. Beside them two tabs: **To-do**, a board of tasks, and **Session**, with Claude and shell
tabs, the git pane and the side chat.

![The app over two demo repositories](docs/screenshot.png)

## Install

Needs Windows 10 1809+ or Linux (macOS is untested), [uv](https://docs.astral.sh/uv/), Git, and
[Claude Code](https://code.claude.com) logged in, with `claude` on `PATH` (on Windows: the native `claude.exe`).

```sh
uv tool install git+https://github.com/keroro9487/cockpit
worktree-cockpit
```

`uv tool upgrade worktree-cockpit` updates it. If the command is not found, run `uv tool update-shell` and open a
new terminal.

## Using it

- **New session** (**+**): pick a repository and a branch. Claude runs in `<worktree folder>/<project>/<branch>`,
  or in the repository folder if the branch is empty.
- **To-do tab**: the tasks of the repository on screen, with a column each for Backlog, To do, In Progress and Done.
  Drag a card to another column to move it. The tab says how many need you: to answer or to review. A click on a session
  at the left goes to the **Session** tab, and Alt+K switches between the two.
- **Tasks**: type a rough note and press **AI** (Ctrl+Enter), Claude shortens it into a task. New tasks go to
  the **Backlog**, where nothing happens to them. Move one to **To do** (button or drag) and the app starts a session
  for it in its own worktree, without pushing, on Sonnet unless the settings name another model. It does so once none
  of your own sessions has been at work for 10 minutes (see the settings), two tasks at a time, starred ones first,
  until To do is empty or you are back at work; with 3 tasks of a repository waiting for you, it starts no more of
  them. The title of To do says what it waits for. **Start now** in the right-click menu waits only for a free place, and so does dragging a task from the Backlog
  or To do onto **In Progress**.
  **Auto** turns the pickup off for a repository. The card shows a task's state: queued, working, needs
  you or ready to review. A task that a session is on is under **In Progress** (each list keeps the 3 finished last; older done tasks are deleted). Click its card to switch to its session, or press **Review** or **Answer** on it to see the report or question too. To change its text, use **Edit** in the right-click menu. **Stop**, on a card that is working or needs you, ends that Claude and puts the task back in the backlog; the session and worktree stay, and **Reconnect to its session** in the right-click menu takes it up again. **Abandon**, on a card in In Progress or in the right-click menu of any task that has a session, deletes the task, its session and that session's worktree and local branch, **with any uncommitted or unpushed work in them**; it says how much that is before you confirm. **Accept**, in that report or in the right-click
  menu of a task that is ready to review, rebases its branch
  onto the main checkout and fast-forwards that, keeping
  what is not committed there (conflicts go back to the session, and it is accepted once they are
  resolved), marks the task done and deletes the session and worktree. If that session was on screen, the main checkout's
  session takes its place; with no such session, its git pane and to-do list do. Nothing is pushed. These sessions are listed last,
  under **DELEGATED**.
- **Unfinished work** (hourglass): uncommitted and unpushed work of every repository used in the app (not stashes).
- **Finished sessions** (branch merged, deleted or folder gone) are marked **can remove**; nothing is removed by
  itself. Removing can also delete the worktree and local branch. Worktrees with uncommitted or unpushed work are
  kept, but **ignored files such as `.env` are deleted with the worktree**.
- **Built-in checks** (off by default; **Manage…** beside Watch): every few minutes, looks for failed CI, review
  comments, a branch that is behind or conflicting, and a finished branch. No Claude involved. CI and review comments
  need the [GitHub CLI](https://cli.github.com), signed in.
- **Routines** (same place): your own shell command or headless Claude prompt, on a schedule, while the app is open.
  A Claude routine only reads unless you allow more.
  A command's output line `NOTICE: …` shows as news under Watch; the newest five are kept.
- **Run** starts a repository's saved commands, each in its own tab. A new session has those saved last in its
  repository, until you edit them there. **Closing the app, tab or session stops them**;
  for a trading app, its stop-loss orders then no longer trigger, so the app asks first.
- **Task progress** on the session cards: turn on **Task list** in the settings (costs some tokens).
- Closing the app stops Claude; picking a session again resumes it. **Restart** picks up a new version.
- Keys: Alt+Up/Down sessions, Alt+Left/Right tabs, Alt+J next session that needs you, Alt+A previous session,
  Alt+K To-do or Session tab, Ctrl+Shift+C/V copy and paste, Ctrl + wheel font size.
- Errors are logged to `~/.local/state/worktree_cockpit/cockpit.log`.

## Settings

Theme, fonts, terminal background image, worktree folder, Ask session folder, diff tool (a command that takes two
files, such as `code --wait --diff`; default: git's `diff.tool`, else Meld), the models of AI Commit and of To do tasks, and how long
you have to be idle before To do tasks are started.

Optional files:

- `~/.config/worktree_cockpit/repos.md`: which repository covers what, and branch naming rules, for Claude when you
  ask it to start a task.
- `worktree_cockpit/instructions.md`: appended to every session's system prompt.

## Development

```sh
git clone https://github.com/keroro9487/cockpit.git
cd cockpit
./setup.sh && ./run.sh        # Linux
.\setup.bat; .\run.bat        # Windows
uv run --with pytest pytest   # tests
```

### Preview

`preview.bat` (Linux: `preview.sh`) runs a worktree's code beside the app in daily use, to try out a task's work before
**Accept**. It uses the `.venv` of the main checkout. To have it on the **Run** button, save `.\preview.bat` (Linux:
`./preview.sh`) once as a Run command of a session in this repository; the button of every session without commands of
its own then says **Run preview**.

The scripts set `WORKTREE_COCKPIT_PREVIEW=1`. The app then shows PREVIEW in its title and keeps its to-do lists, session
requests, routines, log, notes and settings under `worktree_cockpit_preview` instead of `worktree_cockpit`, as do the
Claude sessions it starts. It starts empty, and all previews share that state, so run one at a time. **Repositories,
worktrees and branches are the real ones**: Accept or Remove in a preview changes them.

Pull requests run the tests. Every push to `main` releases a new version.

## License

MIT, see [LICENSE](LICENSE). The terminal is [xterm.js](https://xtermjs.org) (MIT). The git pane comes from git_ui,
see [worktree_cockpit/git/LICENSE](worktree_cockpit/git/LICENSE). Themes are
[Base16](https://github.com/tinted-theming/schemes) schemes.
