"""Runs the bot tasks that are due, each as a headless Claude in the background."""
import os
import time
import uuid

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from worktree_cockpit import bots
from worktree_cockpit.git.ops import main_checkout, worktrees

TIMEOUT_MS = 30 * 60 * 1000  # a run that hangs would hold back its repository for good


class Runner(QObject):
    changed = Signal()  # a task started or finished

    def __init__(self, parent, busy):
        super().__init__(parent)
        self.busy = busy  # busy(folder): whether a session's Claude is at work there
        self.running = {}  # task id -> QProcess
        for task in bots.load():  # the app went away in the middle of it
            if task["state"] == "running":
                bots.update(task["id"], state="failed", summary="Interrupted: the app stopped during the run.")

    def tick(self):
        for task in bots.due(bots.load(), time.time()):
            self.start(task)

    def targets(self, task):
        main = main_checkout(task["repo"])
        if not main:
            return []
        found = [main] if task["where"] == "main" else [path for path, _ in worktrees(main)]
        return [os.path.realpath(path) for path in found]

    def start(self, task):
        number, fields = task["id"], {"now": False}
        queue = task.get("queue")
        if not queue:
            queue, fields["next"] = self.targets(task), bots.next_run(task, time.time())
        queue = [path for path in queue if os.path.isdir(path)]
        cwd = next((path for path in queue if not self.busy(path)), None)
        if cwd is None:  # try again at the next tick
            if not queue:
                fields.update(state="failed", summary="No folder to run in.")
            bots.update(number, queue=queue, **fields)
            return

        session = str(uuid.uuid4())
        argv = bots.argv(task, session)
        proc = self.running[number] = QProcess(self)
        proc.setWorkingDirectory(cwd)

        def done(code):
            if self.running.get(number) is not proc:  # stopped, or reported already
                return
            del self.running[number]
            out, err = (bytes(data).decode("utf-8", errors="replace")
                        for data in (proc.readAllStandardOutput(), proc.readAllStandardError()))
            proc.deleteLater()
            state, summary = bots.parse(code, out, err or proc.errorString())
            bots.update(number, state=state, summary=summary, ran=time.time())
            self.changed.emit()

        proc.finished.connect(lambda code, _status: done(code))
        proc.errorOccurred.connect(lambda _: done(1) if proc.state() == QProcess.NotRunning else None)
        QTimer.singleShot(TIMEOUT_MS, proc, proc.kill)
        bots.update(number, state="running", summary="", session=session, cwd=cwd,
                    queue=[path for path in queue if path != cwd], **fields)
        proc.start(argv[0], argv[1:])
        proc.closeWriteChannel()
        self.changed.emit()

    def stop(self, number):
        proc = self.running.pop(number, None)
        if proc:
            proc.kill()
            proc.waitForFinished(3000)
            bots.update(number, state="failed", summary="Stopped before it finished.")

    def stop_all(self):
        for number in list(self.running):
            self.stop(number)
