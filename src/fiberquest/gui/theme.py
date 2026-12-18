"""All colors and style values of the GUI live here, and nowhere else.

To change the look, edit a Theme below. To swap the theme, change ACTIVE_THEME.

Each color means one thing everywhere (decided 18 December 2026):
- blue (laser):    the laser. Anything that makes or can make light: the gate
                   when open, emission on, the ring where the mirrors point.
- red (danger):    stop or danger. A Stop button while something runs, errors,
                   hardware that is not connected. Red never means "on".
- green (ok):      OK or ready. Connected hardware, a Start button that is safe
                   to press. Never for anything that makes light.
- amber (caution): warnings that do not stop the work: dropped frames,
                   saturation, a fiber set that is changed and not saved.
- grey:            idle buttons, chosen tabs and rows, disabled controls,
                   unknown state.
ROI and trace colors are data colors and stand outside this rule.
"""

from dataclasses import dataclass
from pathlib import Path

import pyqtgraph as pg
from PyQt6 import QtCore, QtGui, QtSvg, QtWidgets

# Icons are Lucide icons (https://lucide.dev, ISC license, see icons/LICENSE),
# stored in the repository as SVG files so the app needs no network.
ICON_FOLDER = Path(__file__).parent / "icons"


@dataclass
class Theme:
    # Window
    background: str  # main window background
    panel: str  # side panels
    border: str  # lines around panels, boxes and buttons
    input: str  # background of text boxes, number boxes and lists
    text: str
    text_dim: str  # disabled or less important text
    # Buttons
    button: str
    button_hover: str
    selected: str  # grey: chosen tabs, switched-on buttons, selected list rows
    # The four colors with a meaning (see the top of this file)
    laser: str  # blue: the laser gate when open, emission on, where the mirrors point
    danger: str  # red: Stop buttons, errors, hardware not connected
    ok: str  # green: connected hardware, Live and Experiment (safe to start)
    caution: str  # amber: dropped frames, saturation, other warnings that do not stop the work
    on_color_text: str  # text on top of the laser, danger and ok colors
    # Plots
    plot_background: str
    plot_axis: str
    roi: str  # fiber ROI circles and their labels
    background_roi: str
    selected_roi: str
    trace_colors: list  # one per ROI, used again from the start if there are more ROIs
    # Sizes
    font_size_pt: int = 10
    corner_radius_px: int = 6
    spacing_px: int = 8
    side_panel_width_px: int = 290
    primary_button_height_px: int = 34


DARK = Theme(
    background="#1e2227",
    panel="#272c33",
    border="#3d4550",
    input="#171a1e",
    text="#e6e9ed",
    text_dim="#7d8590",
    button="#343b45",
    button_hover="#414a56",
    selected="#56606d",
    laser="#3d8fe6",
    danger="#d9534f",
    ok="#2e9e6b",
    caution="#f0a83c",
    on_color_text="#ffffff",
    plot_background="#15181c",
    plot_axis="#a9b1bb",
    roi="#4dd0e1",
    background_roi="#c792ea",
    selected_roi="#ffd54f",
    trace_colors=[
        "#4dd0e1",
        "#ffb74d",
        "#81c784",
        "#f06292",
        "#9fa8da",
        "#fff176",
        "#a1887f",
        "#e57373",
    ],
)

LIGHT = Theme(
    background="#f3f4f6",
    panel="#ffffff",
    border="#c9ced6",
    input="#ffffff",
    text="#1f2933",
    text_dim="#8a94a0",
    button="#e4e7eb",
    button_hover="#d5dae0",
    selected="#b9c1cb",
    laser="#2f6fcf",
    danger="#c9403c",
    ok="#23875a",
    caution="#b26a00",
    on_color_text="#ffffff",
    plot_background="#ffffff",
    plot_axis="#4a5560",
    roi="#00acc1",
    background_roi="#ab47bc",
    selected_roi="#ffb300",
    trace_colors=[
        "#0097a7",
        "#ef6c00",
        "#2e7d32",
        "#c2185b",
        "#3949ab",
        "#9e9d24",
        "#6d4c41",
        "#c62828",
    ],
)

# The theme the whole GUI uses. Change this one line to swap it.
ACTIVE_THEME = DARK


def build_stylesheet(theme):
    """Return the Qt stylesheet text for a theme."""
    radius = theme.corner_radius_px
    return f"""
QFrame#sidePanel {{
    background-color: {theme.panel};
    border: 1px solid {theme.border};
    border-radius: {radius}px;
}}
QFrame#divider {{
    color: {theme.border};
    background-color: {theme.border};
    max-height: 1px;
    border: none;
}}
QGroupBox {{
    border: 1px solid {theme.border};
    border-radius: {radius}px;
    margin-top: 10px;
    padding-top: 10px;
    font-weight: bold;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0px 4px;
}}
QPushButton {{
    background-color: {theme.button};
    color: {theme.text};
    border: 1px solid {theme.border};
    border-radius: {radius}px;
    padding: 5px 10px;
}}
QPushButton:hover {{
    background-color: {theme.button_hover};
}}
QPushButton:checked {{
    background-color: {theme.selected};
    border-color: {theme.text_dim};
    font-weight: bold;
}}
QPushButton:disabled {{
    color: {theme.text_dim};
}}
QPushButton#liveButton, QPushButton#experimentButton, QPushButton#stopButton {{
    color: {theme.on_color_text};
    font-size: {theme.font_size_pt + 1}pt;
    font-weight: bold;
    min-height: {theme.primary_button_height_px}px;
}}
QPushButton#liveButton, QPushButton#experimentButton {{ background-color: {theme.ok}; }}
QPushButton#stopButton {{ background-color: {theme.danger}; }}
/* A button that reads "Stop" while something runs. */
QPushButton[running="true"], QPushButton#liveButton[running="true"],
QPushButton#experimentButton[running="true"] {{
    background-color: {theme.danger};
    color: {theme.on_color_text};
    font-weight: bold;
}}
QPushButton#liveButton:disabled, QPushButton#experimentButton:disabled,
QPushButton#stopButton:disabled {{
    background-color: {theme.button};
    color: {theme.text_dim};
}}
QPushButton#laserButton:checked, QPushButton#emissionButton:checked {{
    background-color: {theme.laser};
    border-color: {theme.laser};
    color: {theme.on_color_text};
    font-weight: bold;
}}
/* A power preset above the highest power allowed: it cannot be used. */
QPushButton[outOfRange="true"] {{
    color: {theme.text_dim};
}}
QLabel#stateLabel {{
    font-size: {theme.font_size_pt + 3}pt;
    font-weight: bold;
    border-radius: {radius}px;
    padding: 6px;
}}
QLabel#stateLabel[recording="true"] {{
    background-color: {theme.text};
    color: {theme.background};
}}
QLabel[warning="true"] {{
    color: {theme.caution};
    font-weight: bold;
}}
QLabel[error="true"] {{
    color: {theme.danger};
    font-weight: bold;
}}
QLabel[ok="true"] {{
    color: {theme.ok};
    font-weight: bold;
}}
QCheckBox::indicator {{
    width: 14px;
    height: 14px;
    border: 1px solid {theme.text_dim};
    border-radius: 3px;
    background-color: {theme.input};
}}
QCheckBox::indicator:checked {{
    background-color: {theme.text_dim};
    border-color: {theme.text};
}}
QLabel#dimLabel {{
    color: {theme.text_dim};
}}
QLabel#noticeLabel {{
    color: {theme.text_dim};
    font-size: {theme.font_size_pt + 3}pt;
    padding: 12px;
}}
"""


def build_palette(theme):
    """Colors of the standard widgets (text boxes, lists, menus, check boxes)."""
    roles = QtGui.QPalette.ColorRole
    palette = QtGui.QPalette()
    palette.setColor(roles.Window, QtGui.QColor(theme.background))
    palette.setColor(roles.WindowText, QtGui.QColor(theme.text))
    palette.setColor(roles.Base, QtGui.QColor(theme.input))
    palette.setColor(roles.AlternateBase, QtGui.QColor(theme.panel))
    palette.setColor(roles.Text, QtGui.QColor(theme.text))
    palette.setColor(roles.Button, QtGui.QColor(theme.button))
    palette.setColor(roles.ButtonText, QtGui.QColor(theme.text))
    palette.setColor(roles.Highlight, QtGui.QColor(theme.selected))
    palette.setColor(roles.HighlightedText, QtGui.QColor(theme.text))
    palette.setColor(roles.ToolTipBase, QtGui.QColor(theme.panel))
    palette.setColor(roles.ToolTipText, QtGui.QColor(theme.text))
    palette.setColor(roles.PlaceholderText, QtGui.QColor(theme.text_dim))
    disabled = QtGui.QPalette.ColorGroup.Disabled
    for role in (roles.WindowText, roles.Text, roles.ButtonText):
        palette.setColor(disabled, role, QtGui.QColor(theme.text_dim))
    return palette


def apply_theme(app, theme=None):
    """Apply the theme to the Qt application and to pyqtgraph.

    Call this before any window or plot is made.
    """
    if theme is None:
        theme = ACTIVE_THEME
    app.setStyle("Fusion")  # looks the same on every computer and follows the palette
    app.setPalette(build_palette(theme))
    font = app.font()
    font.setPointSize(theme.font_size_pt)
    app.setFont(font)
    app.setStyleSheet(build_stylesheet(theme))

    pg.setConfigOptions(
        background=theme.plot_background,
        foreground=theme.plot_axis,
        antialias=True,
        imageAxisOrder="row-major",  # images are (height, width): first index is the row
    )


def _icon_pixmap(svg_text, color, size_px):
    """Draw an SVG icon in one color. Lucide icons draw with "currentColor"."""
    renderer = QtSvg.QSvgRenderer(svg_text.replace("currentColor", color).encode("utf-8"))
    pixmap = QtGui.QPixmap(size_px, size_px)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    return pixmap


def icon(name, color=None, theme=None):
    """A Lucide icon from the icons folder, in a theme color.

    name: file name without ".svg", for example "copy".
    color: defaults to the theme's text color. A disabled button shows the
    icon in the dim text color.
    """
    if theme is None:
        theme = ACTIVE_THEME
    if color is None:
        color = theme.text
    svg_text = (ICON_FOLDER / f"{name}.svg").read_text(encoding="utf-8")
    result = QtGui.QIcon()
    result.addPixmap(_icon_pixmap(svg_text, color, 64), QtGui.QIcon.Mode.Normal)
    result.addPixmap(_icon_pixmap(svg_text, theme.text_dim, 64), QtGui.QIcon.Mode.Disabled)
    return result


def set_button_icon(button, name, color=None):
    """Put a Lucide icon in front of the text of a button, with a little room between."""
    button.setIcon(icon(name, color))
    if button.text() and not button.text().startswith(" "):
        button.setText(" " + button.text())


def see_through_brush(color, alpha=50):
    """A brush of this color that lets what is behind it show (alpha 0 to 255)."""
    qcolor = QtGui.QColor(color)
    qcolor.setAlpha(alpha)
    return pg.mkBrush(qcolor)


def trace_color(index, theme=None):
    """Color of the trace of ROI number index."""
    if theme is None:
        theme = ACTIVE_THEME
    return theme.trace_colors[index % len(theme.trace_colors)]


def make_side_panel():
    """An empty side panel frame with the theme's width, and its vertical layout."""
    theme = ACTIVE_THEME
    panel = QtWidgets.QFrame()
    panel.setObjectName("sidePanel")
    panel.setFixedWidth(theme.side_panel_width_px)
    layout = QtWidgets.QVBoxLayout(panel)
    layout.setContentsMargins(
        theme.spacing_px, theme.spacing_px, theme.spacing_px, theme.spacing_px
    )
    layout.setSpacing(theme.spacing_px)
    return panel, layout


def set_style_flag(widget, name, on):
    """Switch a stylesheet flag of a widget on or off.

    The stylesheet uses these flags: QLabel[warning="true"] is drawn in amber,
    QLabel[error="true"] in red, QLabel[ok="true"] in green, QLabel#stateLabel[recording="true"] as the
    recording indicator, QPushButton[running="true"] as a red Stop button.
    """
    value = "true" if on else "false"
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    # Qt reads the stylesheet again for this widget only after these two calls.
    widget.style().unpolish(widget)
    widget.style().polish(widget)
