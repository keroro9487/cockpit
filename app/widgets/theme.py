"""The dark look of the app: its colors, and the style applied to every widget."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette

WINDOW = "#16181d"  # term.html has the same
SURFACE = "#1d2027"  # lists, trees and fields
RAISED = "#272b34"  # buttons, chips and cards
BORDER = "#333845"
TEXT = "#d7dae0"
MUTED = "#858c9b"
ACCENT = "#5b8cff"

STYLE = f"""
QSplitter::handle {{ background: {BORDER}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QToolBar {{ border: none; spacing: 4px; padding: 3px; }}
QPushButton {{ background: {RAISED}; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 12px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:pressed {{ background: {BORDER}; }}
QPushButton:disabled {{ background: transparent; color: {MUTED}; }}
QLineEdit {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 6px; padding: 4px 6px; }}
QLineEdit:focus {{ border-color: {ACCENT}; }}
QAbstractItemView QLineEdit {{ border-radius: 0; padding: 0; }}
QTabWidget::pane {{ border: none; border-top: 1px solid {BORDER}; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; border: none; border-bottom: 2px solid transparent;
                padding: 6px 14px; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom-color: {ACCENT}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QListWidget, QTreeWidget, QPlainTextEdit, QTextBrowser {{ border: none; }}
QHeaderView::section {{ background: {WINDOW}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
                        padding: 4px 6px; }}
"""


def apply(app):
    if hasattr(app.styleHints(), "setColorScheme"):  # Qt 6.8: also darkens the title bar
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setStyle("Fusion")  # the native styles ignore much of a palette
    palette = QPalette()
    for role, color in ((QPalette.Window, WINDOW), (QPalette.WindowText, TEXT), (QPalette.Base, SURFACE),
                        (QPalette.AlternateBase, RAISED), (QPalette.Text, TEXT), (QPalette.Button, RAISED),
                        (QPalette.ButtonText, TEXT), (QPalette.ToolTipBase, RAISED), (QPalette.ToolTipText, TEXT),
                        (QPalette.PlaceholderText, MUTED), (QPalette.Highlight, "#31436e"),
                        (QPalette.HighlightedText, "#ffffff"), (QPalette.Link, ACCENT)):
        palette.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor(MUTED))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)
