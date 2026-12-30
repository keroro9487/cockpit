"""What the app is doing in the background, and for how long, in the status bar."""
import time

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QLabel

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def clock(seconds):
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


class TaskStrip(QLabel):
    """One part per running task: its name, the time it has taken and the time it took last. A widget of its own, as
    any other message of the status bar would replace a message. Hidden while nothing runs."""

    ticked = Signal()  # the times have moved on

    def __init__(self, settings):
        super().__init__(objectName="tasks")
        self.settings = settings
        self.tasks = {}  # token -> (title, what it is about, when it started)
        self.frame = 0
        self.timer = QTimer(self, interval=200, timeout=self.tick)
        self.hide()

    def start(self, title, about=""):
        """Show a task; returns what stop() takes."""
        token = object()
        self.tasks[token] = (title, about, time.monotonic())
        self.timer.start()
        self.show()
        self.draw()
        return token

    def stop(self, token, succeeded):
        """Take a task off; the time of one that succeeded is what the next of its title is compared with."""
        task = self.tasks.pop(token, None)
        if task and succeeded:
            self.settings.setValue(f"took/{task[0]}", time.monotonic() - task[2])
        if not self.tasks:
            self.timer.stop()
            self.hide()
        self.draw()

    def elapsed(self, token):
        return clock(time.monotonic() - self.tasks[token][2])

    def tick(self):
        self.frame = (self.frame + 1) % len(SPINNER)
        self.draw()
        self.ticked.emit()

    def draw(self):
        parts = []
        for token, (title, about, _) in self.tasks.items():
            took = float(self.settings.value(f"took/{title}", 0))
            last = f" (last {clock(took)})" if took else ""
            name = f"{title} · {about}" if about else title
            parts.append(f"{SPINNER[self.frame]} {name}  {self.elapsed(token)}{last}")
        self.setText("     ".join(parts))
