"""Qt stylesheets (QSS) generated from :mod:`nova.ui.themes.tokens`.

The stylesheet is plain text, so this module is importable without PySide6.
Widgets opt in to special styling through ``objectName`` / dynamic properties:

* ``#Sidebar``, ``#TopBar``, ``#Panel`` - chrome surfaces
* ``QPushButton[kind="primary"|"ghost"|"danger"|"nav"]``
* ``QLabel[role="muted"|"title"|"chip"|"brand"|"section"]``
"""
from __future__ import annotations

from nova.ui.themes.tokens import DARK, LIGHT, Theme

_TEMPLATE = """
QWidget {{
    background-color: {background};
    color: {text};
    font-family: {font_family};
    font-size: 13px;
    selection-background-color: {accent};
    selection-color: #FFFFFF;
}}
QMainWindow, QDialog {{ background-color: {background}; }}
QToolTip {{
    background-color: {panel_raised}; color: {text};
    border: 1px solid {border}; padding: 6px 8px; border-radius: {radius_small}px;
}}

/* ------------------------------------------------------------ surfaces */
#Sidebar {{ background-color: {panel}; border-right: 1px solid {border}; }}
#TopBar {{ background-color: {panel}; border-bottom: 1px solid {border}; }}
#Panel, QFrame[panel="true"] {{
    background-color: {panel}; border: 1px solid {border}; border-radius: {radius}px;
}}
#Panel QWidget, QFrame[panel="true"] QWidget {{ background-color: transparent; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}

/* ------------------------------------------------------------ labels */
QLabel {{ background: transparent; }}
QLabel[role="brand"] {{ font-size: 18px; font-weight: 700; letter-spacing: 4px; color: {text}; }}
QLabel[role="title"] {{ font-size: 16px; font-weight: 600; }}
QLabel[role="section"] {{
    font-size: 11px; font-weight: 600; letter-spacing: 1.5px; color: {text_muted};
}}
QLabel[role="muted"] {{ color: {text_muted}; }}
QLabel[role="state"] {{ font-size: 15px; font-weight: 600; letter-spacing: 1px; }}
QLabel[role="chip"] {{
    background-color: {accent_soft}; color: {text};
    border: 1px solid {border}; border-radius: 11px; padding: 3px 10px; font-size: 12px; font-weight: 600;
}}
QLabel[role="status"] {{
    color: {secondary}; border: 1px solid {border}; border-radius: 11px;
    padding: 3px 10px; font-size: 11px; font-weight: 700; letter-spacing: 1px;
}}
QLabel[role="error"] {{ color: {danger}; }}
QLabel[role="citation"] {{ color: {text_muted}; font-size: 12px; font-style: italic; }}

/* ------------------------------------------------------------ buttons */
QPushButton {{
    background-color: {panel_raised}; color: {text};
    border: 1px solid {border}; border-radius: {radius_small}px; padding: 7px 14px; font-weight: 500;
}}
QPushButton:hover {{ border-color: {accent}; }}
QPushButton:pressed {{ background-color: {accent_soft}; }}
QPushButton:disabled {{ color: {text_muted}; border-color: {border}; }}
QPushButton[kind="primary"] {{ background-color: {accent}; color: #FFFFFF; border: 1px solid {accent}; }}
QPushButton[kind="primary"]:hover {{ background-color: {accent_hover}; border-color: {accent_hover}; }}
QPushButton[kind="primary"]:disabled {{ background-color: {accent_soft}; color: {text_muted}; }}
QPushButton[kind="danger"] {{ background-color: transparent; color: {danger}; border: 1px solid {danger}; }}
QPushButton[kind="danger"]:hover {{ background-color: {danger}; color: #FFFFFF; }}
QPushButton[kind="ghost"] {{ background-color: transparent; border: 1px solid transparent; color: {text_muted}; }}
QPushButton[kind="ghost"]:hover {{ color: {text}; border-color: {border}; }}
QPushButton[kind="nav"] {{
    background-color: transparent; border: 1px solid transparent; text-align: left;
    padding: 8px 12px; color: {text_muted}; border-radius: {radius_small}px;
}}
QPushButton[kind="nav"]:hover {{ color: {text}; background-color: {panel_raised}; }}
QPushButton[kind="nav"]:checked {{ color: {text}; background-color: {accent_soft}; border-color: {border}; }}
QPushButton[kind="mode"] {{
    background-color: transparent; border: 1px solid transparent; text-align: left;
    padding: 5px 12px; color: {text_muted}; font-size: 12px;
}}
QPushButton[kind="mode"]:checked {{ color: {secondary}; }}
QPushButton[kind="mode"]:hover {{ color: {text}; }}
QPushButton[kind="talk"] {{
    background-color: {accent}; color: #FFFFFF; border: 1px solid {accent};
    border-radius: 22px; padding: 10px 24px; font-weight: 600; font-size: 13px;
}}
QPushButton[kind="talk"]:hover {{ background-color: {accent_hover}; }}
QPushButton[kind="talk"]:checked {{ background-color: {secondary}; border-color: {secondary}; color: #0B0D12; }}

/* ------------------------------------------------------------ inputs */
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: {panel_raised}; color: {text};
    border: 1px solid {border}; border-radius: {radius_small}px; padding: 7px 10px;
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border-color: {accent}; }}
QLineEdit[role="ask"] {{ padding: 10px 14px; border-radius: 18px; font-size: 14px; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{
    background-color: {panel_raised}; border: 1px solid {border}; selection-background-color: {accent_soft};
}}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{
    width: 16px; height: 16px; border: 1px solid {border}; border-radius: 4px; background: {panel_raised};
}}
QCheckBox::indicator:checked {{ background-color: {accent}; border-color: {accent}; }}

/* ------------------------------------------------------------ tables & lists */
QTableWidget, QTableView, QListWidget, QTreeWidget {{
    background-color: {panel}; alternate-background-color: {panel_raised};
    border: 1px solid {border}; border-radius: {radius_small}px; gridline-color: {border};
}}
QHeaderView::section {{
    background-color: {panel_raised}; color: {text_muted}; padding: 6px 8px;
    border: none; border-bottom: 1px solid {border}; font-weight: 600; font-size: 12px;
}}
QTableWidget::item, QListWidget::item {{ padding: 6px 8px; }}
QTableWidget::item:selected, QListWidget::item:selected {{ background-color: {accent_soft}; color: {text}; }}

/* ------------------------------------------------------------ misc */
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {border}; border-radius: 4px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {text_muted}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {border}; border-radius: 4px; min-width: 24px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QSplitter::handle {{ background-color: {border}; width: 1px; }}
QProgressBar {{ border: 1px solid {border}; border-radius: 4px; background: {panel_raised}; text-align: center; }}
QProgressBar::chunk {{ background-color: {accent}; border-radius: 4px; }}
QTabWidget::pane {{ border: 1px solid {border}; border-radius: {radius_small}px; }}
QTabBar::tab {{ background: transparent; color: {text_muted}; padding: 8px 14px; }}
QTabBar::tab:selected {{ color: {text}; border-bottom: 2px solid {accent}; }}
QMenu {{ background-color: {panel_raised}; border: 1px solid {border}; }}
QMenu::item:selected {{ background-color: {accent_soft}; }}
"""


def build_qss(theme: Theme) -> str:
    """Render the stylesheet for ``theme``."""
    return _TEMPLATE.format(**theme.__dict__)


DARK_QSS: str = build_qss(DARK)
LIGHT_QSS: str = build_qss(LIGHT)


def qss_for(name: str) -> str:
    """Stylesheet by theme name (``"dark"`` or ``"light"``)."""
    return LIGHT_QSS if (name or "").lower() == "light" else DARK_QSS


__all__ = ["build_qss", "DARK_QSS", "LIGHT_QSS", "qss_for"]
