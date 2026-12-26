"""A terminal widget: a command on a pty, drawn by xterm.js."""
import base64
import fcntl
import json
import os
import pty
import signal
import struct
import termios

from PySide6.QtCore import QObject, QSocketNotifier, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView

HERE = os.path.dirname(os.path.abspath(__file__))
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
    return {**env, "TERM": "xterm-256color", "CLAUDE_CODE_DISABLE_AGENT_VIEW": "1"}


class Pty(QObject):
    received = Signal(str)  # base64; a signal named "output" never reached the page
    ended = Signal()  # the command finished by itself
    alt_key = Signal(str)  # a key the app takes: the DOM code, pressed with Alt

    def __init__(self, cwd, argv, parent=None):
        super().__init__(parent)
        self.cwd, self.argv, self.fd, self.pid = cwd, argv, None, None
        self.exited = False

    @Slot(int, int)
    def start(self, rows, cols):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            try:
                os.chdir(self.cwd)
                os.execvpe(self.argv[0], self.argv, child_env())
            finally:
                os._exit(127)  # never run the parent's Qt code in the child
        self.resize(rows, cols)
        self.notifier = QSocketNotifier(self.fd, QSocketNotifier.Read, self)
        self.notifier.activated.connect(self.read)

    @Slot()  # a slot added later by connect() rebuilds the meta-object and QWebChannel loses the signal
    def read(self):
        try:
            data = os.read(self.fd, 65536)
        except OSError:
            data = b""
        if data:
            self.received.emit(base64.b64encode(data).decode())
        else:
            self.stop()
            self.ended.emit()

    @Slot(str)
    def input(self, text):
        data = text.encode()
        while data and self.pid:
            data = data[os.write(self.fd, data):]

    @Slot(int, int)
    def resize(self, rows, cols):
        if self.pid:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    @Slot(str)
    def alt(self, key):
        self.alt_key.emit(key)

    @Slot(str)
    def copy(self, text):
        if text:
            QGuiApplication.clipboard().setText(text)

    @Slot(result=str)
    def clipboard(self):
        return QGuiApplication.clipboard().text()

    def stop(self):
        """Hang up and reap."""
        if not self.pid:
            return
        self.notifier.setEnabled(False)
        os.close(self.fd)  # the hangup
        try:
            os.kill(self.pid, signal.SIGHUP)
            os.waitpid(self.pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass
        self.pid, self.exited = None, True


class Terminal(QWebEngineView):
    font_choice = ("monospace", 16)  # family, size in pixels; the same for all terminals

    def __init__(self, cwd, argv):
        super().__init__()
        self.pty = Pty(cwd, argv, self)
        channel = QWebChannel(self)
        channel.registerObject("pty", self.pty)
        self.page().setWebChannel(channel)
        self.loadFinished.connect(self.apply_font)
        self.load(QUrl.fromLocalFile(os.path.join(HERE, "term.html")))

    def apply_font(self):
        self.page().runJavaScript(f"setFont(...{json.dumps(self.font_choice)})")

    def dispose(self):
        self.pty.stop()
        self.deleteLater()
