"""A command on a pseudo terminal: a pty on Linux and macOS, ConPTY (through pywinpty) on Windows.

Console(cwd, argv, env, rows, cols) has pid, fileno() for a QSocketNotifier, read() (bytes, or None at the end),
write(text), resize(rows, cols) and stop()."""
import os
import sys

if sys.platform == "win32":
    from winpty import PtyProcess

    class Console:
        def __init__(self, cwd, argv, env, rows, cols):
            self.process = PtyProcess.spawn(argv, cwd=cwd, env=env, dimensions=(rows, cols))
            self.pid = self.process.pid

        def fileno(self):
            return self.process.fileno()  # a socket that pywinpty's reader thread fills

        def read(self):
            try:
                data = self.process.fileobj.recv(65536)
            except OSError:
                return None
            # pywinpty sends this marker for an empty read
            return data.replace(b"0011Ignore", b"") if data else None

        def write(self, text):
            try:
                self.process.write(text)
            except (EOFError, OSError):
                pass  # it has just ended; read() reports that

        def resize(self, rows, cols):
            try:
                self.process.setwinsize(rows, cols)
            except OSError:
                pass

        def stop(self):
            try:
                self.process.close(force=True)
            except OSError:
                pass  # already gone

else:
    import fcntl
    import pty
    import signal
    import struct
    import termios

    class Console:
        def __init__(self, cwd, argv, env, rows, cols):
            self.pid, self.fd = pty.fork()
            if self.pid == 0:
                try:
                    os.chdir(cwd)
                    os.execvpe(argv[0], argv, env)
                finally:
                    os._exit(127)  # never run the parent's Qt code in the child
            self.resize(rows, cols)

        def fileno(self):
            return self.fd

        def read(self):
            try:
                return os.read(self.fd, 65536) or None
            except OSError:
                return None

        def write(self, text):
            data = text.encode()
            while data:
                data = data[os.write(self.fd, data):]

        def resize(self, rows, cols):
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

        def stop(self):
            """Hang up and reap."""
            os.close(self.fd)  # the hangup
            try:
                os.kill(self.pid, signal.SIGHUP)
                os.waitpid(self.pid, 0)
            except (ProcessLookupError, ChildProcessError):
                pass
