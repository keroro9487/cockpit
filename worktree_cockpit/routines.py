"""The user's routines of a repository: a command line or a Claude prompt, run on a schedule. No Qt in here.

A routine is a dict. What the user sets: "id", "repo" (as cli.todo.repo_of() names it), "name", "kind" ("command" or
"claude"), "body" (the command line or the prompt), "minutes" (every so many) or "at" (daily, "HH:MM"), "where"
("main" checkout or all "worktrees"), "tools" (claude only: allowed without asking) and "enabled". What the app keeps:
"next" (when it is due), "now" (asked to run), "queue" (folders still to run in) and "results": folder ->
{"state": "running", "ok", "need_you", "failed" or "" once seen; "summary", "ran", "session"}, and "notices": what
a command has reported in a line "NOTICE: …" of its output, newest first, {"text", "time", "seen"} each."""
import datetime
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid

from worktree_cockpit.cli import new as cli_new
from worktree_cockpit.cli.todo import retrying
from worktree_cockpit.git.ops import NO_WINDOW, main_checkout, worktrees
from worktree_cockpit.sessions import run_argv
from worktree_cockpit.watch import QUIET

BAD = ("need_you", "failed")
NOTICE = "NOTICE: "  # news, which is no trouble: not an exit code, as a script that does not even start has one
NOTICES = 5  # kept per routine
TIMEOUT = 30 * 60  # seconds; a run that hangs would keep its routine from ever running again
# nothing here changes the work: fetch only moves the remote-tracking branches
DEFAULT_TOOLS = "Read,Grep,Glob,Bash(git status:*),Bash(git log:*),Bash(git diff:*),Bash(git fetch:*)"
SCHEMA = json.dumps({"type": "object", "required": ["status", "summary"], "properties": {
    "status": {"enum": ["ok", "need_you", "failed"]}, "summary": {"type": "string"}}})
INSTRUCTIONS = ("You run as a scheduled routine and nobody is watching: you cannot ask anything. Never discard or "
                "overwrite uncommitted work. If a decision is the user's to make, something was denied that the routine "
                "needs, or a merge or rebase conflicts (abort it), stop and report status need_you, saying what is "
                "needed. Report failed if the routine could not be done for another reason, else ok. Keep the summary "
                "to a few lines.")


def path():
    return os.path.join(cli_new.STATE, "routines.json")


def load():
    """All repositories' routines. Only the app writes them, so there is no lock."""
    try:
        with retrying(lambda: open(path(), encoding="utf-8")) as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def save(routines):
    os.makedirs(cli_new.STATE, exist_ok=True)
    with open(path() + ".tmp", "w", encoding="utf-8") as f:
        json.dump(routines, f)
    retrying(lambda: os.replace(path() + ".tmp", path()))


def find(number):
    return next((r for r in load() if r["id"] == number), None)


def add(repo, fields, now):
    routines = load()
    routine = {"id": max((r["id"] for r in routines), default=0) + 1, "repo": repo, "queue": [], "results": {},
               **fields}
    routine["next"] = next_run(routine, now)
    save([*routines, routine])
    return routine["id"]


def update(number, **fields):
    """Change one routine; nothing if it has been removed."""
    routines = load()
    for routine in routines:
        if routine["id"] == number:
            routine.update(fields)
    save(routines)


def set_result(number, folder, **fields):
    routine = find(number)
    if routine:
        results = routine["results"]
        results[folder] = {**results.get(folder, {}), **fields}
        update(number, results=results)


def remove(number):
    save([r for r in load() if r["id"] != number])


def seen(number):
    """The user has seen what it found: a Claude routine that waited for that goes on."""
    routine = find(number)
    if routine:
        for result in routine["results"].values():
            if result["state"] in BAD:
                result["state"] = ""
        update(number, results=routine["results"])


def add_notices(number, output):
    """Keep what the output reports as news. A text that is still kept is no news again."""
    routine = find(number)
    if not routine:
        return
    old = routine.get("notices", [])
    known, new = {n["text"] for n in old}, []
    for line in output.splitlines():
        text = line[len(NOTICE):].strip() if line.startswith(NOTICE) else ""
        if text and text not in known:
            known.add(text)
            new.append({"text": text, "time": time.time(), "seen": False})
    if new:
        update(number, notices=(new + old)[:NOTICES])


def see_notice(number, text):
    routine = find(number)
    if routine:
        update(number, notices=[{**n, "seen": n["seen"] or n["text"] == text} for n in routine.get("notices", [])])


def next_run(routine, now):
    """When the routine is due after now, in seconds since the epoch. Runs missed while the app was closed are one."""
    if not routine.get("at"):
        return now + routine["minutes"] * 60
    hour, minute = map(int, routine["at"].split(":"))
    then = datetime.datetime.fromtimestamp(now).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if then.timestamp() <= now:
        then += datetime.timedelta(days=1)
    return then.timestamp()


def held(routine):
    """A Claude routine that needs the user is not run again until they have seen to it: each run costs tokens.
    A command costs nothing, and goes on to say whether it still fails."""
    return routine["kind"] == "claude" and any(r["state"] in BAD for r in routine["results"].values())


def due(routine, now):
    if routine.get("now"):
        return True
    return routine["enabled"] and bool(routine["queue"] or not held(routine) and routine["next"] <= now)


def targets(routine):
    main = main_checkout(routine["repo"])
    if not main:
        return []
    found = [main] if routine["where"] == "main" else [folder for folder, _ in worktrees(main)]
    return [os.path.realpath(folder) for folder in found if os.path.isdir(folder)]


def argv(routine, session):
    """For a Claude routine the conversation is kept, so that the user can resume it. What `tools` does not allow is
    denied: the permission mode is set, so that the user's default one does not apply."""
    if routine["kind"] == "command":
        return run_argv(routine["body"])
    return [shutil.which("claude") or "claude", "-p", routine["body"], "--session-id", session,
            "--name", f"routine: {routine['name']}", "--output-format", "json", "--json-schema", SCHEMA,
            "--permission-mode", "manual", "--permission-prompts", "none", "--allowedTools", routine["tools"],
            "--append-system-prompt", INSTRUCTIONS]


def parse(kind, code, out):
    """(state, summary) of a finished run."""
    out = out.strip()
    if kind == "command":
        return ("need_you" if code else "ok"), out[-2000:] or f"exit code {code}"
    for line in reversed(out.splitlines()):
        try:
            result = json.loads(line)
            answer = result["structured_output"]
            state, summary = answer["status"], answer["summary"]
        except (ValueError, KeyError, TypeError):
            continue
        if code or result.get("is_error") or state not in ("ok", *BAD):
            break
        denied = sorted({d.get("tool_name", "?") for d in result.get("permission_denials") or []})
        return state, summary + (f"\nDenied: {', '.join(denied)}" if denied else "")
    return "failed", out[-2000:] or f"claude failed ({code})"


def kill(process):
    """The process and all it started: a shell that is killed alone leaves its command running."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], stdin=subprocess.DEVNULL, capture_output=True, creationflags=NO_WINDOW)
        process.kill()  # taskkill fails at times, as when one of the tree ends meanwhile; does nothing if it is gone
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait(10)


def decode(data):
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:  # a Windows program may write in the console's code page
        return data.decode("oem" if sys.platform == "win32" else "utf-8", errors="replace")


class Runner:
    """Runs the routines that are due in the background. Nothing happens but in tick() and stop()."""

    def __init__(self, busy):
        self.busy = busy  # busy(folder): whether a session's Claude is at work there
        self.running = {}  # routine id -> (process, its output file, folder, when it is given up)
        for routine in load():  # the app went away in the middle of it
            for folder, result in routine["results"].items():
                if result["state"] == "running":
                    set_result(routine["id"], folder, state="failed", summary="The app stopped during the run.")

    def tick(self):
        """Collect what has finished and start what is due. True if a result changed."""
        changed = False
        for number, (process, out, folder, deadline) in list(self.running.items()):
            code = process.poll()
            if code is None and time.time() < deadline:
                continue
            if code is None:
                kill(process)
                self.finish(number, folder, "failed", f"Given up after {TIMEOUT // 60} minutes.")
            else:
                out.seek(0)
                routine = find(number)
                if routine:
                    output = decode(out.read())
                    if routine["kind"] == "command":
                        add_notices(number, output)
                    self.finish(number, folder, *parse(routine["kind"], code, output))
                else:
                    self.running.pop(number)[1].close()
            changed = True
        routines = load()
        # one Claude at a time in a repository: two may edit the same things
        taken = {r["repo"] for r in routines if r["kind"] == "claude" and r["id"] in self.running}
        for routine in routines:
            claude = routine["kind"] == "claude"
            if routine["id"] in self.running or claude and routine["repo"] in taken or not due(routine, time.time()):
                continue
            if self.start(routine):
                changed = True
                if claude:
                    taken.add(routine["repo"])
        return changed

    def start(self, routine):
        number, fields, results = routine["id"], {"now": False}, routine["results"]
        queue = routine["queue"]
        if not queue:  # a new round
            queue = targets(routine)
            fields["next"] = next_run(routine, time.time())
            fields["results"] = results = {folder: r for folder, r in results.items() if folder in queue}
        queue = [folder for folder in queue if os.path.isdir(folder)]
        folder = next((f for f in queue if routine["kind"] == "command" or not self.busy(f)), None)
        if folder is None:  # try again at the next tick
            if not queue:
                results[routine["repo"]] = {"state": "failed", "summary": "No folder to run in.", "ran": time.time()}
                fields["results"] = results
            update(number, queue=queue, **fields)
            return not queue

        session = str(uuid.uuid4()) if routine["kind"] == "claude" else ""
        out = tempfile.TemporaryFile()  # not a pipe: one that is not read fills up and stops the run
        update(number, queue=[f for f in queue if f != folder], **fields)
        try:
            process = subprocess.Popen(
                argv(routine, session), cwd=folder, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                env={**os.environ, **QUIET}, creationflags=NO_WINDOW, start_new_session=True)
        except OSError as e:
            out.close()
            set_result(number, folder, state="failed", summary=str(e), ran=time.time(), session="")
            return True
        self.running[number] = process, out, folder, time.time() + TIMEOUT
        set_result(number, folder, state="running", summary="", session=session)
        return True

    def finish(self, number, folder, state, summary):
        self.running.pop(number)[1].close()
        set_result(number, folder, state=state, summary=summary, ran=time.time())

    def stop(self, number):
        if number in self.running:
            process, _, folder, _ = self.running[number]
            kill(process)
            self.finish(number, folder, "failed", "Stopped before it finished.")
            update(number, queue=[])

    def stop_all(self):
        for number in list(self.running):
            self.stop(number)
