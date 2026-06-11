# -*- coding: utf-8 -*-
"""
/***************************************************************************
 GeoGenie Theme
                                 A QGIS plugin
 AI-powered GIS workflow automation
                             -------------------
        copyright            : (C) 2026 by kodeezabdullah
        license              : GNU GPL v2 or any later version
 ***************************************************************************/

 The single module owning GeoGenie's visual language: color tokens with dark
 and light variants, the typography scale derived from the QGIS base font,
 the spacing and radius scales, and build_stylesheet which turns one token
 set into the full QSS applied once to the dock. Every rule is scoped to a
 widget type, object name, or dynamic property used only inside GeoGenie
 widgets, so nothing leaks into the rest of QGIS. No network calls, no
 timers, no external assets.
"""

from qgis.PyQt.QtGui import (
    QBrush,
    QColor,
    QGradient,
    QLinearGradient,
    QPalette,
)
from qgis.PyQt.QtWidgets import QApplication

# Spacing scale in pixels. Use these for layout margins and spacing so every
# surface shares the same rhythm.
SPACE_XS = 4
SPACE_SM = 8
SPACE_MD = 12
SPACE_LG = 16
SPACE_XL = 24

# Radius scale in pixels: small controls, cards, chat bubbles.
RADIUS_SM = 6
RADIUS_MD = 10
RADIUS_LG = 14

# The accent identity: a genie-purple to teal gradient pair shared by both
# theme variants. The purple is the primary single-color accent.
ACCENT_START = "#6C5CE7"
ACCENT_END = "#00B8A9"
ACCENT_START_HOVER = "#7D6EF0"
ACCENT_END_HOVER = "#13CCBD"
ACCENT_START_PRESSED = "#5B4CC9"
ACCENT_END_PRESSED = "#00A296"

dark_tokens = {
    "is_dark": True,
    "accent": ACCENT_START,
    "accent_end": ACCENT_END,
    "accent_hover": ACCENT_START_HOVER,
    "accent_end_hover": ACCENT_END_HOVER,
    "accent_pressed": ACCENT_START_PRESSED,
    "accent_end_pressed": ACCENT_END_PRESSED,
    "surface": "#2b2b31",
    "surface_alt": "#36363e",
    "surface_sunken": "#222227",
    "border": "#43434c",
    "border_strong": "#55555f",
    "text_primary": "#f2f2f5",
    "text_secondary": "#9d9da8",
    "text_on_accent": "#ffffff",
    "success": "#5fbf63",
    "success_surface": "#27392a",
    "error": "#ef5350",
    "error_surface": "#3d2729",
    "error_text": "#ff8a85",
    "warning": "#ffb74d",
}

light_tokens = {
    "is_dark": False,
    "accent": ACCENT_START,
    "accent_end": ACCENT_END,
    "accent_hover": ACCENT_START_HOVER,
    "accent_end_hover": ACCENT_END_HOVER,
    "accent_pressed": ACCENT_START_PRESSED,
    "accent_end_pressed": ACCENT_END_PRESSED,
    "surface": "#ffffff",
    "surface_alt": "#f1f1f6",
    "surface_sunken": "#f7f7fa",
    "border": "#dddde4",
    "border_strong": "#c4c4ce",
    "text_primary": "#1e1e26",
    "text_secondary": "#6b6b76",
    "text_on_accent": "#ffffff",
    "success": "#2e7d32",
    "success_surface": "#e8f3e9",
    "error": "#c62828",
    "error_surface": "#fdecea",
    "error_text": "#b71c1c",
    "warning": "#b26a00",
}

# The token set built by the most recent apply_theme call, so widgets created
# later (icons, dialogs) can read the active colors without re-detecting.
_active_tokens = None


def detect_dark_theme(reference_widget=None):
    """Return True when the QGIS UI is running a dark theme.

    Palette detection: the Window background color of the reference widget
    (or the application palette) is converted to perceived luminance with
    the Rec. 601 weights (0.299 R + 0.587 G + 0.114 B). A luminance below
    128 of 255 means the background is dark, so the dark token set is used.
    This tracks whatever QGIS theme (default, Night Mapping, OS dark mode)
    is active when the dock is created.

    :param reference_widget: Optional widget whose palette is sampled.
    :type reference_widget: QWidget

    :returns: True for a dark UI, False for a light UI.
    :rtype: bool
    """
    if reference_widget is not None:
        window_color = reference_widget.palette().color(QPalette.ColorRole.Window)
    else:
        window_color = QApplication.palette().color(QPalette.ColorRole.Window)
    luminance = (0.299 * window_color.red()
                 + 0.587 * window_color.green()
                 + 0.114 * window_color.blue())
    return luminance < 128


def get_tokens(reference_widget=None):
    """Return the token set matching the detected QGIS theme.

    :param reference_widget: Optional widget whose palette is sampled.
    :type reference_widget: QWidget

    :returns: The dark or light token dictionary.
    :rtype: dict
    """
    if detect_dark_theme(reference_widget):
        return dict(dark_tokens)
    return dict(light_tokens)


def get_active_tokens():
    """Return the token set from the last apply_theme call.

    Falls back to detecting from the application palette when apply_theme
    has not run yet (compile checks, isolated dialogs).

    :returns: The active token dictionary.
    :rtype: dict
    """
    if _active_tokens is not None:
        return dict(_active_tokens)
    return get_tokens()


def base_font_point_size():
    """Return the QGIS base font point size, with a safe fallback.

    :returns: The application font point size, or 9 when it is pixel based.
    :rtype: int
    """
    application_point_size = QApplication.font().pointSize()
    if application_point_size <= 0:
        return 9
    return application_point_size


def font_sizes():
    """Return the typography scale derived from the QGIS base font.

    :returns: Point sizes for title, body, and caption text.
    :rtype: dict
    """
    body_size = base_font_point_size()
    return {
        "title": body_size + 3,
        "section": body_size + 1,
        "body": body_size,
        "caption": max(body_size - 1, 7),
    }


def accent_gradient(start_color, end_color):
    """Return the QSS gradient brush text for the accent identity.

    :param start_color: The gradient start hex color.
    :type start_color: str
    :param end_color: The gradient end hex color.
    :type end_color: str

    :returns: A qlineargradient QSS value.
    :rtype: str
    """
    return ("qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 " + start_color
            + ", stop:1 " + end_color + ")")


def apply_wordmark_gradient(wordmark_label, tokens):
    """Paint a label's text with the accent gradient via its palette.

    QSS gradient text color support is inconsistent across Qt builds, so the
    gradient is set as a palette WindowText brush, which QLabel always
    honours. Falls back visually to the accent color at worst.

    :param wordmark_label: The label to paint.
    :type wordmark_label: QLabel
    :param tokens: The active token set.
    :type tokens: dict
    """
    text_gradient = QLinearGradient(0, 0, 1, 0)
    text_gradient.setCoordinateMode(QGradient.CoordinateMode.ObjectBoundingMode)
    text_gradient.setColorAt(0.0, QColor(tokens["accent"]))
    text_gradient.setColorAt(1.0, QColor(tokens["accent_end"]))
    wordmark_palette = wordmark_label.palette()
    wordmark_palette.setBrush(
        QPalette.ColorRole.WindowText, QBrush(text_gradient))
    wordmark_label.setPalette(wordmark_palette)


def build_stylesheet(tokens):
    """Build the full GeoGenie QSS from one token set.

    The stylesheet is applied once to the dock (and to GeoGenie dialogs) and
    cascades to children. Rules are scoped to plain widget types inside the
    dock, GeoGenie object names (#geogenie...), and dynamic properties
    (geogenieCard, cardAccent, buttonStyle, labelStyle) so the styling never
    reaches widgets outside GeoGenie.

    :param tokens: The dark or light token dictionary.
    :type tokens: dict

    :returns: The complete QSS text.
    :rtype: str
    """
    sizes = font_sizes()
    accent_fill = accent_gradient(tokens["accent"], tokens["accent_end"])
    accent_fill_hover = accent_gradient(
        tokens["accent_hover"], tokens["accent_end_hover"])
    accent_fill_pressed = accent_gradient(
        tokens["accent_pressed"], tokens["accent_end_pressed"])
    chunk_fill = ("qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 "
                  + tokens["accent"] + ", stop:1 " + tokens["accent_end"] + ")")

    return """
/* ---- Tabs and chrome ---- */
QTabWidget::pane {
    border: none;
    padding-top: """ + str(SPACE_XS) + """px;
}
QTabBar::tab {
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 6px 14px;
    margin-right: 2px;
    color: """ + tokens["text_secondary"] + """;
}
QTabBar::tab:hover {
    color: """ + tokens["text_primary"] + """;
}
QTabBar::tab:selected {
    color: """ + tokens["text_primary"] + """;
    border-bottom: 2px solid """ + tokens["accent"] + """;
    font-weight: 600;
}

QLabel#geogenieWordmark {
    font-size: """ + str(sizes["title"]) + """pt;
    font-weight: 700;
    background: transparent;
}
QLabel#geogenieVersion {
    color: """ + tokens["text_secondary"] + """;
    font-size: """ + str(sizes["caption"]) + """pt;
    background: transparent;
}

/* ---- Buttons ---- */
QPushButton {
    background: transparent;
    border: 1px solid """ + tokens["border_strong"] + """;
    border-radius: """ + str(RADIUS_SM) + """px;
    padding: 5px 12px;
    color: """ + tokens["text_primary"] + """;
}
QPushButton:hover {
    background: """ + tokens["surface_alt"] + """;
    border-color: """ + tokens["accent"] + """;
}
QPushButton:pressed {
    background: """ + tokens["surface_sunken"] + """;
}
QPushButton:disabled {
    color: """ + tokens["text_secondary"] + """;
    border-color: """ + tokens["border"] + """;
}
QPushButton[buttonStyle="primary"] {
    background: """ + accent_fill + """;
    border: none;
    color: """ + tokens["text_on_accent"] + """;
    font-weight: 600;
    padding: 6px 14px;
}
QPushButton[buttonStyle="primary"]:hover {
    background: """ + accent_fill_hover + """;
}
QPushButton[buttonStyle="primary"]:pressed {
    background: """ + accent_fill_pressed + """;
}
QPushButton[buttonStyle="primary"]:disabled {
    background: """ + tokens["surface_alt"] + """;
    color: """ + tokens["text_secondary"] + """;
}
QToolButton {
    border: none;
    border-radius: """ + str(RADIUS_SM) + """px;
    padding: 4px;
    background: transparent;
    color: """ + tokens["text_primary"] + """;
}
QToolButton:hover {
    background: """ + tokens["surface_alt"] + """;
}
QToolButton:pressed {
    background: """ + tokens["surface_sunken"] + """;
}

/* ---- Inputs ---- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QTimeEdit {
    background: """ + tokens["surface"] + """;
    border: 1px solid """ + tokens["border"] + """;
    border-radius: """ + str(RADIUS_SM) + """px;
    padding: 4px 8px;
    min-height: 20px;
    color: """ + tokens["text_primary"] + """;
    selection-background-color: """ + tokens["accent"] + """;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QDateEdit:focus, QTimeEdit:focus {
    border: 1px solid """ + tokens["accent"] + """;
}
QLineEdit:disabled, QComboBox:disabled {
    color: """ + tokens["text_secondary"] + """;
    background: """ + tokens["surface_alt"] + """;
}
QComboBox::drop-down {
    border: none;
    width: 20px;
}
QComboBox QAbstractItemView {
    background: """ + tokens["surface"] + """;
    border: 1px solid """ + tokens["border"] + """;
    color: """ + tokens["text_primary"] + """;
    selection-background-color: """ + tokens["accent"] + """;
    selection-color: """ + tokens["text_on_accent"] + """;
}

/* ---- Group boxes as sections ---- */
QGroupBox {
    border: 1px solid """ + tokens["border"] + """;
    border-radius: """ + str(RADIUS_MD) + """px;
    margin-top: 14px;
    padding: """ + str(SPACE_SM) + """px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: """ + str(SPACE_SM) + """px;
    padding: 0px 4px;
    color: """ + tokens["text_secondary"] + """;
    font-size: """ + str(sizes["caption"]) + """pt;
    font-weight: 600;
    text-transform: uppercase;
}

/* ---- Progress bars ---- */
QProgressBar {
    background: """ + tokens["surface_alt"] + """;
    border: none;
    border-radius: 3px;
    max-height: 6px;
    min-height: 6px;
    color: transparent;
    text-align: center;
}
QProgressBar::chunk {
    border-radius: 3px;
    background: """ + chunk_fill + """;
}

/* ---- Cards (approval, summary, progress, onboarding, scenes) ---- */
QFrame[geogenieCard="true"] {
    background: """ + tokens["surface"] + """;
    border: 1px solid """ + tokens["border"] + """;
    border-radius: """ + str(RADIUS_MD) + """px;
}
QFrame[cardAccent="accent"] {
    border-left: 3px solid """ + tokens["accent"] + """;
}
QFrame[cardAccent="success"] {
    border-left: 3px solid """ + tokens["success"] + """;
}
QFrame[cardAccent="error"] {
    border-left: 3px solid """ + tokens["error"] + """;
}
QFrame[geogenieCard="true"] QLabel {
    background: transparent;
    border: none;
}
QLabel#geogenieCardTitle {
    font-weight: 600;
    font-size: """ + str(sizes["section"]) + """pt;
}

/* ---- Pipeline list rows ---- */
QFrame#pipelineRow, QFrame#sceneRow {
    background: """ + tokens["surface"] + """;
    border: 1px solid """ + tokens["border"] + """;
    border-radius: """ + str(RADIUS_MD) + """px;
}
QFrame#pipelineRow:hover, QFrame#sceneRow:hover {
    border-color: """ + tokens["accent"] + """;
}
QFrame#pipelineRow QLabel, QFrame#sceneRow QLabel {
    background: transparent;
    border: none;
}
QLabel#pipelineName {
    font-weight: 600;
}
QLabel[labelStyle="caption"] {
    color: """ + tokens["text_secondary"] + """;
    font-size: """ + str(sizes["caption"]) + """pt;
    background: transparent;
}

/* ---- Collapsible manual controls ---- */
QToolButton#manualToggle {
    background: """ + tokens["surface"] + """;
    border: 1px solid """ + tokens["border"] + """;
    border-radius: """ + str(RADIUS_SM + 2) + """px;
    padding: 6px 10px;
    font-weight: 600;
    text-align: left;
}
QToolButton#manualToggle:hover {
    border-color: """ + tokens["accent"] + """;
}

/* ---- Chat bubbles ---- */
QLabel#userBubble {
    background: """ + accent_fill + """;
    color: """ + tokens["text_on_accent"] + """;
    border-radius: """ + str(RADIUS_LG) + """px;
    padding: 8px 12px;
}
QLabel#assistantBubble {
    background: """ + tokens["surface_alt"] + """;
    color: """ + tokens["text_primary"] + """;
    border: 1px solid """ + tokens["border"] + """;
    border-radius: """ + str(RADIUS_LG) + """px;
    padding: 8px 12px;
}
QFrame#checkBubble {
    background: """ + tokens["surface_alt"] + """;
    border: 1px solid """ + tokens["border"] + """;
    border-radius: """ + str(RADIUS_LG) + """px;
}
QFrame#checkBubble QLabel {
    background: transparent;
    border: none;
}
QFrame#errorBubble {
    background: """ + tokens["error_surface"] + """;
    border: 1px solid """ + tokens["error"] + """;
    border-radius: """ + str(RADIUS_LG) + """px;
}
QFrame#errorBubble QLabel {
    background: transparent;
    border: none;
    color: """ + tokens["error_text"] + """;
}
QFrame#typingBubble {
    background: """ + tokens["surface_alt"] + """;
    border: 1px solid """ + tokens["border"] + """;
    border-radius: """ + str(RADIUS_LG) + """px;
}

/* ---- Chat input bar ---- */
QFrame#chatInputBar {
    background: """ + tokens["surface"] + """;
    border: 1px solid """ + tokens["border_strong"] + """;
    border-radius: 18px;
}
QFrame#chatInputBar[focused="true"] {
    border: 1px solid """ + tokens["accent"] + """;
}
QTextEdit#chatInput {
    background: transparent;
    border: none;
    color: """ + tokens["text_primary"] + """;
    selection-background-color: """ + tokens["accent"] + """;
}
QPushButton#chatSendButton {
    background: """ + accent_fill + """;
    border: none;
    border-radius: 16px;
    padding: 0px;
}
QPushButton#chatSendButton:hover {
    background: """ + accent_fill_hover + """;
}
QPushButton#chatSendButton:pressed {
    background: """ + accent_fill_pressed + """;
}
QPushButton#chatSendButton:disabled {
    background: """ + tokens["surface_alt"] + """;
}

/* ---- Chat empty state ---- */
QLabel#emptyStateTitle {
    font-size: """ + str(sizes["title"]) + """pt;
    font-weight: 600;
    color: """ + tokens["text_primary"] + """;
    background: transparent;
}
QPushButton#exampleChip {
    background: """ + tokens["surface"] + """;
    border: 1px solid """ + tokens["border_strong"] + """;
    border-radius: """ + str(RADIUS_LG) + """px;
    padding: 6px 12px;
    color: """ + tokens["text_secondary"] + """;
}
QPushButton#exampleChip:hover {
    border-color: """ + tokens["accent"] + """;
    color: """ + tokens["text_primary"] + """;
}

/* ---- Log view ---- */
QPlainTextEdit#logView {
    background: """ + tokens["surface_sunken"] + """;
    border: 1px solid """ + tokens["border"] + """;
    border-radius: """ + str(RADIUS_SM + 2) + """px;
    color: """ + tokens["text_primary"] + """;
    selection-background-color: """ + tokens["accent"] + """;
}

/* ---- Scroll areas and scrollbars ---- */
QScrollArea {
    background: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 0px;
}
QScrollBar::handle:vertical {
    background: """ + tokens["border_strong"] + """;
    border-radius: 5px;
    min-height: 30px;
}
QScrollBar::handle:vertical:hover {
    background: """ + tokens["text_secondary"] + """;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 0px;
}
QScrollBar::handle:horizontal {
    background: """ + tokens["border_strong"] + """;
    border-radius: 5px;
    min-width: 30px;
}
QScrollBar::handle:horizontal:hover {
    background: """ + tokens["text_secondary"] + """;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}
"""


def apply_theme(target_widget):
    """Detect the QGIS theme, build the QSS once, and apply it to a widget.

    Called once on the dock (children and child dialogs inherit the
    stylesheet) and defensively on standalone GeoGenie dialogs.

    :param target_widget: The widget the stylesheet is set on.
    :type target_widget: QWidget

    :returns: The token set that was applied.
    :rtype: dict
    """
    global _active_tokens
    tokens = get_tokens(target_widget)
    _active_tokens = dict(tokens)
    target_widget.setStyleSheet(build_stylesheet(tokens))
    return tokens
