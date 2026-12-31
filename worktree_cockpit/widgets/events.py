"""The rows above the terminal that say what may need the user in the session's worktree."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


class EventBar(QWidget):
    act = Signal(dict)  # hand it to Claude, or remove the session if it has no prompt
    dismiss = Signal(dict)

    def __init__(self):
        super().__init__()
        self.shown = None  # what the rows were built from
        self.buttons = []  # (action button, its event)
        self.rows = QVBoxLayout(self)
        self.rows.setContentsMargins(10, 0, 0, 0)
        self.hide()

    def show_events(self, path, events, idle):
        """idle: whether the session's Claude can be given a prompt."""
        if (path, events) != self.shown:  # not anew at each poll: a click would be lost with its button
            self.shown = path, events
            while self.rows.count():
                row = self.rows.takeAt(0).widget()
                row.hide()
                row.deleteLater()
            self.buttons = [(self.add_row(each), each) for each in events]
            self.setVisible(bool(events))
        for button, each in self.buttons:
            button.setEnabled(idle or not each["prompt"])

    def add_row(self, found):
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        label = QLabel(found["text"], wordWrap=True)
        label.setTextFormat(Qt.PlainText)  # check names come from the repository
        lay.addWidget(label, 1)
        action = QPushButton("Give to Claude" if found["prompt"] else "Remove session")
        action.setToolTip(found["prompt"] or "Stops its Claude; the worktree and branch are kept")
        action.clicked.connect(lambda _=False: self.act.emit(found))
        away = QPushButton("Dismiss", toolTip="Hide this until there is something new")
        away.clicked.connect(lambda _=False: self.dismiss.emit(found))
        lay.addWidget(action)
        lay.addWidget(away)
        self.rows.addWidget(row)
        return action
