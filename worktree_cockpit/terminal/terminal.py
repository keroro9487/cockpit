"""A terminal widget: a command on a pseudo terminal, drawn by xterm.js."""
import base64
import json
import os
import sys

from PySide6.QtCore import QObject, QSocketNotifier, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView

from worktree_cockpit.terminal.console import Console
from worktree_cockpit.widgets import theme

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_FONT = "Consolas" if sys.platform == "win32" else "monospace"
# set when the app itself is started from a Claude Code session; the new Claude must not think it is a child
PARENT_SESSION = ("CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "AI_AGENT", "CLAUDE_CODE_CHILD_SESSION",
                  "CLAUDE_CODE_CHILD_NOTES_DIR", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_SESSION_ATTENDED",
                  "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH", "CLAUDE_CODE_MESSAGING_SOCKET",
                  "CLAUDE_CODE_MESSAGING_TOKEN")


def child_env():
    env = dict(os.environ)
    if "CLAUDECODE" in env:
        for name in PARENT_SESSION:
            env.pop(name, None)
    # the left arrow would leave the session for the list of all sessions
    # Claude does not recognise this terminal, which would show its frames half drawn (flicker): xterm.js can hold
    # them until they are whole
    return {**env, "TERM": "xterm-256color", "CLAUDE_CODE_DISABLE_AGENT_VIEW": "1",
            "CLAUDE_CODE_FORCE_SYNC_OUTPUT": "1"}


class Pty(QObject):
    received = Signal(str)  # base64; a signal named "output" never reached the page
    ended = Signal()  # the command finished by itself
    alt_key = Signal(str)  # a key the app takes: the DOM code, pressed with Alt
    zoomed = Signal(int)  # Ctrl + mouse wheel: +1 for a larger font, -1 for a smaller one

    def __init__(self, cwd, argv, parent=None):
        super().__init__(parent)
        self.cwd, self.argv, self.console, self.pid = cwd, argv, None, None
        self.exited = False
        self.env = {}  # on top of the app's own; read when the page is there and the command starts

    @Slot(int, int)
    def start(self, rows, cols):
        try:
            self.console = Console(self.cwd, self.argv, {**child_env(), **self.env}, rows, cols)
        except OSError as e:  # on Windows a missing command fails here
            self.exited = True
            self.received.emit(base64.b64encode(f"Cannot start {self.argv[0]}: {e}".encode()).decode())
            return
        self.pid = self.console.pid
        self.notifier = QSocketNotifier(self.console.fileno(), QSocketNotifier.Read, self)
        self.notifier.activated.connect(self.read)

    @Slot()  # a slot added later by connect() rebuilds the meta-object and QWebChannel loses the signal
    def read(self):
        data = self.console.read() if self.pid else None
        if data:
            self.received.emit(base64.b64encode(data).decode())
        elif data is None:
            self.stop()
            self.ended.emit()

    @Slot(str)
    def input(self, text):
        if self.pid:
            self.console.write(text)

    @Slot(int, int)
    def resize(self, rows, cols):
        if self.pid:
            self.console.resize(rows, cols)

    @Slot(str)
    def alt(self, key):
        self.alt_key.emit(key)

    @Slot(int)
    def zoom(self, step):
        self.zoomed.emit(step)

    @Slot(str)
    def copy(self, text):
        if text:
            QGuiApplication.clipboard().setText(text)

    @Slot(result=str)
    def clipboard(self):
        return QGuiApplication.clipboard().text()

    def show(self, text):
        """Write a line of the app's own into the terminal."""
        self.received.emit(base64.b64encode(f"\r\n{text}\r\n".encode()).decode())

    def stop(self, tree=False):
        """Stop the command; tree: and everything it started."""
        if not self.pid:
            return
        self.notifier.setEnabled(False)
        self.console.stop(tree)
        self.pid, self.exited = None, True


class Terminal(QWebEngineView):
    font_choice = (DEFAULT_FONT, 16)  # family, size in pixels; the same for all terminals

    picture_choice = ("", 20)  # image file behind the text, opacity in percent; the same for all terminals

    def __init__(self, cwd, argv):
        super().__init__()
        self.pty = Pty(cwd, argv, self)
        channel = QWebChannel(self)
        channel.registerObject("pty", self.pty)
        self.page().setWebChannel(channel)
        self.apply_theme()
        self.loadFinished.connect(self.apply_theme)
        self.loadFinished.connect(self.apply_font)
        self.load(QUrl.fromLocalFile(os.path.join(HERE, "term.html")))

    def apply_theme(self):
        self.page().setBackgroundColor(QColor(theme.current.window))  # no white flash before the page is there
        path, opacity = self.picture_choice
        image = bytes(QUrl.fromLocalFile(path).toEncoded()).decode() if path else ""
        arguments = json.dumps([theme.current.terminal, image, opacity])
        self.page().runJavaScript(f"window.setTheme && setTheme(...{arguments})")

    def apply_font(self):
        self.page().runJavaScript(f"setFont(...{json.dumps(self.font_choice)})")

    def dispose(self, tree=False):
        self.pty.stop(tree)
        self.deleteLater()
