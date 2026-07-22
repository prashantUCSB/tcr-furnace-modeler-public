"""
Dark theme for TCR Furnace Modeler.
Consistent with TCR Keithley IV Suite aesthetic.
"""
import os as _os

from PyQt6.QtGui import QPalette, QColor
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import Qt

# Resolve resource paths at import time so they can be embedded in the stylesheet
_RESOURCES_DIR = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "resources")
_UP_ARROW   = _os.path.join(_RESOURCES_DIR, "up_arrow.svg").replace("\\", "/")
_DOWN_ARROW = _os.path.join(_RESOURCES_DIR, "down_arrow.svg").replace("\\", "/")

# Color palette
COLORS = {
    "bg_primary":    "#1a1a2e",
    "bg_secondary":  "#16213e",
    "bg_card":       "#0f3460",
    "bg_input":      "#1e2a45",
    "accent_blue":   "#5ba3e8",
    "accent_green":  "#2ecc71",
    "accent_orange": "#e67e22",
    "accent_red":    "#e74c3c",
    "accent_purple": "#9b59b6",
    "accent_teal":   "#1abc9c",
    "text_primary":  "#f0f2ff",
    "text_secondary":"#a8c0cc",
    "text_dim":      "#6a8090",
    "border":        "#3a5070",
    "hover":         "#263550",
    "selected":      "#1a5276",
    "highlight":     "#f39c12",
    # Process-specific
    "ox_wet":        "#1a9de9",
    "ox_dry":        "#e8a838",
    "doping_n":      "#e74c3c",
    "doping_p":      "#3498db",
}

STYLESHEET = f"""
QMainWindow, QDialog, QWidget {{
    background-color: {COLORS['bg_primary']};
    color: {COLORS['text_primary']};
    font-family: 'Segoe UI', 'IBM Plex Sans', sans-serif;
    font-size: 12px;
}}

QTabWidget::pane {{
    border: 1px solid {COLORS['border']};
    background-color: {COLORS['bg_secondary']};
    border-radius: 4px;
}}

QTabBar::tab {{
    background-color: {COLORS['bg_card']};
    color: {COLORS['text_secondary']};
    padding: 8px 20px;
    margin-right: 2px;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
    border: 1px solid {COLORS['border']};
    border-bottom: none;
    font-size: 12px;
    font-weight: 500;
}}

QTabBar::tab:selected {{
    background-color: {COLORS['bg_secondary']};
    color: {COLORS['accent_blue']};
    border-bottom: 2px solid {COLORS['accent_blue']};
}}

QTabBar::tab:hover:!selected {{
    background-color: {COLORS['hover']};
    color: {COLORS['text_primary']};
}}

QGroupBox {{
    border: 1px solid {COLORS['border']};
    border-radius: 7px;
    margin-top: 16px;
    padding: 10px 8px 8px 8px;
    background-color: {COLORS['bg_secondary']};
    color: {COLORS['text_primary']};
    font-weight: 600;
    font-size: 12px;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    padding: 0 8px;
    color: {COLORS['accent_blue']};
    font-size: 12px;
    font-weight: 700;
}}

QLabel {{
    color: {COLORS['text_primary']};
    background: transparent;
}}

QLabel[class="dim"] {{
    color: {COLORS['text_secondary']};
    font-size: 11px;
}}

QLabel[class="result"] {{
    color: {COLORS['accent_green']};
    font-weight: bold;
    font-size: 14px;
}}

QLabel[class="warning"] {{
    color: {COLORS['accent_orange']};
    font-weight: bold;
}}

QLabel[class="error"] {{
    color: {COLORS['accent_red']};
    font-weight: bold;
}}

QLineEdit, QSpinBox, QDoubleSpinBox {{
    background-color: {COLORS['bg_input']};
    color: {COLORS['text_primary']};
    border: 1px solid {COLORS['border']};
    border-radius: 4px;
    padding: 5px 24px 5px 8px;
    min-height: 28px;
    selection-background-color: {COLORS['accent_blue']};
    font-size: 12px;
}}

QSpinBox, QDoubleSpinBox {{
    min-width: 100px;
}}

QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 1px solid {COLORS['accent_blue']};
}}

QAbstractSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 22px;
    height: 17px;
    border-left: 1px solid {COLORS['border']};
    border-bottom: 1px solid {COLORS['border']};
    border-top-right-radius: 4px;
    background-color: {COLORS['bg_card']};
}}

QAbstractSpinBox::up-button:hover {{
    background-color: {COLORS['hover']};
}}

QAbstractSpinBox::up-button:pressed {{
    background-color: {COLORS['selected']};
}}

QAbstractSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 22px;
    height: 17px;
    border-left: 1px solid {COLORS['border']};
    border-top: 1px solid {COLORS['border']};
    border-bottom-right-radius: 4px;
    background-color: {COLORS['bg_card']};
}}

QAbstractSpinBox::down-button:hover {{
    background-color: {COLORS['hover']};
}}

QAbstractSpinBox::down-button:pressed {{
    background-color: {COLORS['selected']};
}}

QAbstractSpinBox::up-arrow {{
    image: url("{_UP_ARROW}");
    width: 10px;
    height: 8px;
}}

QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {{
    image: url("{_UP_ARROW}");
    width: 10px;
    height: 8px;
    opacity: 0.4;
}}

QAbstractSpinBox::down-arrow {{
    image: url("{_DOWN_ARROW}");
    width: 10px;
    height: 8px;
}}

QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{
    image: url("{_DOWN_ARROW}");
    width: 10px;
    height: 8px;
    opacity: 0.4;
}}

QComboBox {{
    background-color: {COLORS['bg_input']};
    color: {COLORS['text_primary']};
    border: 1px solid {COLORS['border']};
    border-radius: 4px;
    padding: 5px 8px;
    min-height: 28px;
    min-width: 120px;
    font-size: 12px;
}}

QComboBox::drop-down {{
    border: none;
    width: 22px;
}}

QComboBox QAbstractItemView {{
    background-color: {COLORS['bg_card']};
    color: {COLORS['text_primary']};
    border: 1px solid {COLORS['border']};
    selection-background-color: {COLORS['selected']};
    font-size: 12px;
}}

QPushButton {{
    background-color: {COLORS['bg_card']};
    color: {COLORS['text_primary']};
    border: 1px solid {COLORS['border']};
    border-radius: 4px;
    padding: 6px 16px;
    font-weight: 500;
    font-size: 12px;
    min-height: 28px;
}}

QPushButton:hover {{
    background-color: {COLORS['hover']};
    border-color: {COLORS['accent_blue']};
    color: {COLORS['accent_blue']};
}}

QPushButton:pressed {{
    background-color: {COLORS['selected']};
}}

QPushButton[class="primary"] {{
    background-color: {COLORS['accent_blue']};
    color: white;
    border: none;
    font-weight: 600;
}}

QPushButton[class="primary"]:hover {{
    background-color: #6fb5f0;
    color: white;
}}

QPushButton[class="success"] {{
    background-color: {COLORS['accent_green']};
    color: white;
    border: none;
    font-weight: 600;
}}

QPushButton[class="danger"] {{
    background-color: {COLORS['accent_red']};
    color: white;
    border: none;
}}

QSlider::groove:horizontal {{
    background-color: {COLORS['bg_input']};
    height: 5px;
    border-radius: 3px;
}}

QSlider::handle:horizontal {{
    background-color: {COLORS['accent_blue']};
    width: 16px;
    height: 16px;
    margin: -6px 0;
    border-radius: 8px;
}}

QSlider::sub-page:horizontal {{
    background-color: {COLORS['accent_blue']};
    border-radius: 3px;
}}

QScrollBar:vertical {{
    background-color: {COLORS['bg_primary']};
    width: 10px;
}}

QScrollBar::handle:vertical {{
    background-color: {COLORS['border']};
    border-radius: 5px;
    min-height: 20px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: {COLORS['accent_blue']};
}}

QScrollBar::add-line, QScrollBar::sub-line {{
    height: 0;
}}

QStatusBar {{
    background-color: {COLORS['bg_card']};
    color: {COLORS['text_secondary']};
    border-top: 1px solid {COLORS['border']};
    font-size: 11px;
}}

QMenuBar {{
    background-color: {COLORS['bg_secondary']};
    color: {COLORS['text_primary']};
    border-bottom: 1px solid {COLORS['border']};
    font-size: 12px;
}}

QMenuBar::item:selected {{
    background-color: {COLORS['hover']};
}}

QMenu {{
    background-color: {COLORS['bg_card']};
    color: {COLORS['text_primary']};
    border: 1px solid {COLORS['border']};
    font-size: 12px;
}}

QMenu::item:selected {{
    background-color: {COLORS['selected']};
}}

QSplitter::handle {{
    background-color: {COLORS['border']};
}}

QSplitter::handle:horizontal {{
    width: 6px;
    background-color: {COLORS['border']};
    border-radius: 3px;
    margin: 6px 0px;
    image: none;
}}

QSplitter::handle:horizontal:hover {{
    background-color: {COLORS['accent_blue']};
}}

QSplitter::handle:vertical {{
    height: 6px;
    background-color: {COLORS['border']};
    border-radius: 3px;
    margin: 0px 6px;
}}

QSplitter::handle:vertical:hover {{
    background-color: {COLORS['accent_blue']};
}}

QToolTip {{
    background-color: {COLORS['bg_card']};
    color: {COLORS['text_primary']};
    border: 1px solid {COLORS['accent_blue']};
    padding: 5px;
    border-radius: 4px;
    font-size: 11px;
}}

QProgressBar {{
    background-color: {COLORS['bg_input']};
    border: 1px solid {COLORS['border']};
    border-radius: 4px;
    text-align: center;
    color: {COLORS['text_primary']};
    font-size: 11px;
}}

QProgressBar::chunk {{
    background-color: {COLORS['accent_blue']};
    border-radius: 3px;
}}

QTableWidget {{
    background-color: {COLORS['bg_secondary']};
    alternate-background-color: {COLORS['bg_card']};
    color: {COLORS['text_primary']};
    gridline-color: {COLORS['border']};
    border: 1px solid {COLORS['border']};
    border-radius: 4px;
    font-size: 12px;
}}

QTableWidget::item:selected {{
    background-color: {COLORS['selected']};
}}

QHeaderView::section {{
    background-color: {COLORS['bg_card']};
    color: {COLORS['text_secondary']};
    border: none;
    padding: 7px;
    font-weight: 600;
    border-bottom: 1px solid {COLORS['border']};
    font-size: 11px;
}}

QCheckBox {{
    color: {COLORS['text_primary']};
    spacing: 6px;
    font-size: 12px;
}}

QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border: 1px solid {COLORS['border']};
    border-radius: 3px;
    background-color: {COLORS['bg_input']};
}}

QCheckBox::indicator:checked {{
    background-color: {COLORS['accent_blue']};
    border-color: {COLORS['accent_blue']};
}}

QRadioButton {{
    color: {COLORS['text_primary']};
    spacing: 6px;
    font-size: 12px;
}}

QRadioButton::indicator {{
    width: 15px;
    height: 15px;
    border: 1px solid {COLORS['border']};
    border-radius: 8px;
    background-color: {COLORS['bg_input']};
}}

QRadioButton::indicator:checked {{
    background-color: {COLORS['accent_blue']};
    border-color: {COLORS['accent_blue']};
}}

QToolButton {{
    background: transparent;
    border: none;
    color: {COLORS['text_secondary']};
    font-size: 11px;
    padding: 2px 4px;
}}

QToolButton:hover {{
    color: {COLORS['accent_blue']};
}}
"""


def apply_theme(app: QApplication) -> None:
    """Apply dark theme to the application."""
    import matplotlib

    # Set matplotlib rendering quality — 120 DPI is the sweet spot for standard monitors:
    # large enough to render crisp lines/text without the text-shrinkage that occurs at
    # very high DPI (e.g., 400 DPI with a 900-px-wide widget would scale fonts down 3×).
    matplotlib.rcParams.update({
        "figure.dpi":      120,
        "savefig.dpi":     200,
        "axes.titlesize":  10,
        "axes.labelsize":  9,
        "xtick.labelsize": 8,
        "ytick.labelsize": 8,
        "legend.fontsize": 8,
        # IEEE publication-quality fonts — Computer Modern via mathtext
        # (no external LaTeX binary required; $...$ in labels renders with CM)
        "font.family":     "serif",
        "font.serif":      ["DejaVu Serif", "STIXGeneral", "Times New Roman", "serif"],
        "mathtext.fontset": "cm",
        "mathtext.rm":     "serif",
        "axes.formatter.use_mathtext": True,
    })

    app.setStyleSheet(STYLESHEET)
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(COLORS["bg_primary"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(COLORS["text_primary"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(COLORS["bg_input"]))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(COLORS["bg_card"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(COLORS["text_primary"]))
    palette.setColor(QPalette.ColorRole.Button, QColor(COLORS["bg_card"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(COLORS["text_primary"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(COLORS["accent_blue"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    app.setPalette(palette)
