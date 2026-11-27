"""Windows 11-inspired dark and light themes (Qt style sheets)."""

from __future__ import annotations

import sys

FONT = {"win32": '"Segoe UI"', "darwin": '"Helvetica Neue"'}.get(sys.platform, "sans-serif")
FONT_SIZE = "13pt" if sys.platform == "darwin" else "10pt"  # macOS points render smaller

PALETTES = {
    "dark": {
        "bg": "#202020", "surface": "#2b2b2b", "surface2": "#323232", "border": "#3d3d3d", "text": "#ffffff",
        "muted": "#a6a6a6", "accent": "#4cc2ff", "accent_text": "#000000", "accent_hover": "#62cdff",
        "danger": "#ff99a4", "success": "#6ccb5f", "warning": "#fce100", "selection": "#2d4a5f",
        "track": "#3a3a3a",
    },
    "light": {
        "bg": "#f3f3f3", "surface": "#ffffff", "surface2": "#f9f9f9", "border": "#e0e0e0", "text": "#1b1b1b",
        "muted": "#616161", "accent": "#0f6cbd", "accent_text": "#ffffff", "accent_hover": "#115ea3",
        "danger": "#c42b1c", "success": "#0f7b0f", "warning": "#9d5d00", "selection": "#cfe4fa",
        "track": "#e6e6e6",
    },
}


def palette(name: str) -> dict[str, str]:
    return PALETTES.get(name, PALETTES["dark"])


def stylesheet(name: str) -> str:
    p = palette(name)
    return f"""
    QWidget {{ background: {p['bg']}; color: {p['text']}; font-family: {FONT};
               font-size: {FONT_SIZE}; }}
    QMainWindow::separator {{ background: {p['border']}; width: 1px; height: 1px; }}
    QSplitter::handle {{ background: {p['border']}; border-radius: 2px; margin: 2px; }}
    QSplitter::handle:hover {{ background: {p['accent']}; }}
    QSplitter::handle:vertical {{ height: 4px; margin: 3px 40%; }}
    QSplitter::handle:horizontal {{ width: 4px; margin: 40% 3px; }}
    #Header {{ background: {p['surface']}; border-bottom: 1px solid {p['border']}; }}
    #Brand {{ font-size: 18pt; font-weight: 600; background: transparent; }}
    #Tagline {{ color: {p['muted']}; background: transparent; }}
    #Card {{ background: {p['surface']}; border: 1px solid {p['border']}; border-radius: 8px; }}
    #CardValue {{ font-size: 15pt; font-weight: 600; background: transparent; }}
    #CardLabel {{ color: {p['muted']}; background: transparent; font-size: 9pt; }}
    #Muted {{ color: {p['muted']}; background: transparent; }}
    #Empty {{ color: {p['muted']}; font-size: 12pt; background: transparent; }}
    QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QDateTimeEdit {{
        background: {p['surface']}; border: 1px solid {p['border']}; border-radius: 6px; padding: 6px 8px;
        selection-background-color: {p['accent']}; selection-color: {p['accent_text']}; }}
    QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-bottom: 2px solid {p['accent']}; }}
    #UrlInput {{ font-size: 11pt; padding: 9px 12px; }}
    QPushButton, QToolButton {{ background: {p['surface2']}; border: 1px solid {p['border']}; border-radius: 6px;
        padding: 6px 14px; }}
    QPushButton:hover, QToolButton:hover {{ background: {p['border']}; }}
    QPushButton:disabled, QToolButton:disabled {{ color: {p['muted']}; }}
    QPushButton#Primary {{ background: {p['accent']}; color: {p['accent_text']}; border: none; font-weight: 600; }}
    QPushButton#Primary:hover {{ background: {p['accent_hover']}; }}
    QToolBar {{ background: {p['bg']}; border: none; spacing: 4px; padding: 4px 8px; }}
    QToolBar QToolButton {{ padding: 5px 10px; }}
    QTableView {{ background: {p['surface']}; border: 1px solid {p['border']}; border-radius: 8px;
        gridline-color: transparent; selection-background-color: {p['selection']}; selection-color: {p['text']};
        alternate-background-color: {p['surface2']}; }}
    QHeaderView::section {{ background: {p['surface']}; color: {p['muted']}; border: none;
        border-bottom: 1px solid {p['border']}; padding: 6px; font-weight: 600; }}
    QListWidget {{ background: {p['bg']}; border: none; }}
    QListWidget::item {{ padding: 7px 10px; border-radius: 6px; }}
    QListWidget::item:selected {{ background: {p['surface2']}; color: {p['text']}; border-left: 3px solid {p['accent']}; }}
    QTabWidget::pane {{ border: 1px solid {p['border']}; border-radius: 8px; background: {p['surface']}; }}
    QTabBar::tab {{ background: transparent; padding: 7px 14px; color: {p['muted']}; }}
    QTabBar::tab:selected {{ color: {p['text']}; border-bottom: 2px solid {p['accent']}; }}
    QProgressBar {{ background: {p['track']}; border: none; border-radius: 3px; height: 6px; text-align: center; }}
    QProgressBar::chunk {{ background: {p['accent']}; border-radius: 3px; }}
    QMenu {{ background: {p['surface']}; border: 1px solid {p['border']}; padding: 4px; }}
    QMenu::item {{ padding: 6px 24px; border-radius: 4px; }}
    QMenu::item:selected {{ background: {p['surface2']}; }}
    QStatusBar {{ background: {p['surface']}; color: {p['muted']}; border-top: 1px solid {p['border']}; }}
    QGroupBox {{ border: 1px solid {p['border']}; border-radius: 8px; margin-top: 14px; padding: 10px; }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {p['muted']}; }}
    QCheckBox, QRadioButton, QLabel {{ background: transparent; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; }}
    QScrollBar::handle:vertical {{ background: {p['border']}; border-radius: 4px; min-height: 30px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
    """
