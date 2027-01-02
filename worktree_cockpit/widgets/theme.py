"""The themes: their colors, and the style applied to every widget.

A theme is the 16 colors of a Base16 scheme, from which the app's colors are derived. `current` is the one in use:
read it when you paint, not at import, as apply() sets it at startup."""
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette

from worktree_cockpit.widgets.schemes import SCHEMES

DEFAULT = "Cockpit Dark"


def mix(color, base, share):
    """That share of color over base."""
    a, b = QColor(color), QColor(base)
    return QColor(*(round(x * share + y * (1 - share)) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))).name()


def from_base16(scheme):
    """The app's colors for base00 … base0F. Surfaces are shades between the background and the text: what schemes
    put in base01 … base04 differs too much to rely on."""
    base = scheme.split()
    bg, fg = base[0], base[5]
    red, _, yellow, green, cyan, blue, purple = base[8:15]
    dark = QColor(bg).lightness() < 128
    muted = mix(fg, bg, 0.65)
    selection = mix(blue, bg, 0.3)
    ansi = {"black": mix(fg, bg, 0.35) if dark else fg, "red": red, "green": green, "yellow": yellow, "blue": blue,
            "magenta": purple, "cyan": cyan, "white": fg if dark else muted}
    bright = {f"bright{name.capitalize()}": color for name, color in ansi.items()}
    bright.update(brightBlack=muted, brightWhite=base[7] if dark else mix(fg, bg, 0.45))
    return SimpleNamespace(
        dark=dark, window=bg, surface=mix(fg, bg, 0.03), raised=mix(fg, bg, 0.09), border=mix(fg, bg, 0.2),
        text=fg, muted=muted, accent=blue, selection=selection, strong="#ffffff" if dark else "#000000",
        icon=mix(fg, bg, 0.9), red=red, green=green, yellow=yellow, purple=purple,
        diff_del=mix(red, bg, 0.22), diff_add=mix(green, bg, 0.22), diff_pad=mix(fg, bg, 0.04),
        diff_gap=mix(blue, bg, 0.14), mark_del=red, mark_add=green, mark_chg=yellow,
        star_bg=mix(yellow, bg, 0.25), star_text=fg,
        refs={"head": (red, red, bg, True),  # background, border, text, bold
              "local": (mix(green, bg, 0.18), green, fg, False),
              "remote": (mix(blue, bg, 0.18), blue, fg, False),
              "tag": (mix(yellow, bg, 0.18), yellow, fg, False)},
        terminal={"background": bg, "foreground": fg, "cursor": blue, "selectionBackground": selection,
                  **ansi, **bright})


COCKPIT_DARK = SimpleNamespace(
    dark=True, window="#16181d", surface="#1d2027", raised="#272b34", border="#333845", text="#d7dae0",
    muted="#858c9b", accent="#5b8cff", selection="#31436e", strong="#ffffff", icon="#c4c8d0",
    red="#ff6b6b", green="#4cc38a", yellow="#e5a94b", purple="#c08be6",
    diff_del="#4a2529", diff_add="#1e3d2b", diff_pad="#22252d", diff_gap="#2a3242",
    mark_del="#d9534f", mark_add="#3fa34d", mark_chg="#e0a030", star_bg="#4a4020", star_text="#ffe58a",
    refs={"head": ("#c0392b", "#922b21", "#ffffff", True), "local": ("#1e3d2b", "#2f8f5b", "#8fe0b4", False),
          "remote": ("#1f3350", "#3d73b8", "#a5cbff", False), "tag": ("#3d3519", "#8f7a1f", "#f0d877", False)},
    # the terminal keeps xterm.js's own 16 colors
    terminal={"background": "#16181d", "foreground": "#d7dae0", "cursor": "#5b8cff", "selectionBackground": "#31436e"})

NAMES = [DEFAULT, *SCHEMES]
current = COCKPIT_DARK


def style(t):
    return f"""
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 6px; }}
QSplitter::handle:vertical {{ height: 6px; }}
QToolBar {{ border: none; spacing: 4px; padding: 3px; }}
QLabel#tasks {{ background: {t.selection}; color: {t.strong}; border-radius: 6px; padding: 3px 10px; }}
QPushButton {{ background: {t.raised}; border: 1px solid {t.border}; border-radius: 6px; padding: 5px 12px; }}
QPushButton:hover {{ border-color: {t.accent}; }}
QPushButton:pressed {{ background: {t.border}; }}
QPushButton:disabled {{ background: transparent; color: {t.muted}; }}
QToolButton[popupMode="1"] {{ background: {t.raised}; border: 1px solid {t.border}; border-radius: 6px;
                              padding: 4px 30px 3px 10px; }}
QToolButton[popupMode="1"]:hover {{ border-color: {t.accent}; }}
QToolButton[popupMode="1"]:pressed {{ background: {t.border}; }}
QToolButton[popupMode="1"]:disabled {{ background: transparent; color: {t.muted}; }}
QToolButton::menu-button {{ width: 20px; border: none; border-left: 1px solid {t.border};
                           border-top-right-radius: 5px; border-bottom-right-radius: 5px; }}
QToolButton::menu-button:hover {{ background: {t.border}; }}
QLineEdit {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 6px; padding: 4px 6px; }}
QLineEdit:focus {{ border-color: {t.accent}; }}
QSpinBox:disabled {{ background: transparent; color: {t.muted}; border: 1px dashed {t.border}; }}
QCheckBox:disabled, QLabel:disabled {{ color: {t.muted}; }}
QAbstractItemView QLineEdit {{ border-radius: 0; padding: 0; }}
QTabWidget::pane {{ border: none; border-top: 1px solid {t.border}; }}
QTabBar::tab {{ background: transparent; color: {t.muted}; border: none; border-bottom: 2px solid transparent;
                padding: 6px 14px; }}
QTabBar::tab:selected {{ color: {t.text}; border-bottom-color: {t.accent}; }}
QTabBar::tab:hover {{ color: {t.text}; }}
QTabWidget#pages > QTabBar::tab {{ border: none; border-radius: 6px; padding: 5px 18px; margin: 2px 4px 4px 0; }}
QTabWidget#pages > QTabBar::tab:selected {{ background: {t.selection}; color: {t.strong}; }}
QListWidget, QTreeWidget, QPlainTextEdit, QTextBrowser {{ border: none; }}
QHeaderView::section {{ background: {t.window}; color: {t.muted}; border: none; border-bottom: 1px solid {t.border};
                        padding: 4px 6px; }}
"""


def use(name):
    """Make the theme of that name current; an unknown one gives the default."""
    global current
    current = from_base16(SCHEMES[name]) if name in SCHEMES else COCKPIT_DARK


def apply(app, name=DEFAULT):
    use(name)
    t = current
    if hasattr(app.styleHints(), "setColorScheme"):  # Qt 6.8: also colors the title bar
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark if t.dark else Qt.ColorScheme.Light)
    app.setStyle("Fusion")  # the native styles ignore much of a palette
    palette = QPalette()
    for role, color in ((QPalette.Window, t.window), (QPalette.WindowText, t.text), (QPalette.Base, t.surface),
                        (QPalette.AlternateBase, t.raised), (QPalette.Text, t.text), (QPalette.Button, t.raised),
                        (QPalette.ButtonText, t.text), (QPalette.ToolTipBase, t.raised),
                        (QPalette.ToolTipText, t.text), (QPalette.PlaceholderText, t.muted),
                        (QPalette.Highlight, t.selection), (QPalette.HighlightedText, t.strong),
                        (QPalette.Link, t.accent)):
        palette.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor(t.muted))
    palette.setColor(QPalette.Disabled, QPalette.Highlight, QColor(t.border))  # a slider's filled part
    app.setPalette(palette)
    # or a setFont() on a pane stops at the pane: with a style sheet, its children would not inherit it
    app.setAttribute(Qt.AA_UseStyleSheetPropagationInWidgetStyles)
    app.setStyleSheet(style(t))
