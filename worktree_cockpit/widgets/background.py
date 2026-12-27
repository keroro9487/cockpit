"""Slow reads off the UI thread: a window that waits for git does not take keys."""
import threading

from PySide6.QtCore import QObject, Signal, Slot


class Background(QObject):
    """Runs one job at a time in a thread and hands its result back on the UI thread."""

    finished = Signal(object, object)  # then, result

    def __init__(self, parent):
        super().__init__(parent)
        self.busy = False
        self.finished.connect(self.deliver)

    def run(self, work, then):
        """then(work()) later; nothing if the previous job is still running, as the next poll asks again."""
        if self.busy:
            return
        self.busy = True

        def job():
            result = None
            try:
                result = (work(),)
            finally:  # also after an error, or nothing would ever run again
                try:
                    self.finished.emit(then, result)
                except RuntimeError:
                    pass  # the window is gone

        threading.Thread(target=job, daemon=True).start()

    @Slot(object, object)
    def deliver(self, then, result):
        self.busy = False
        if result:
            then(*result)
