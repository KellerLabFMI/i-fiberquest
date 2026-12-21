"""Small building blocks shared by the views.

The look itself (colors, fonts, sizes) comes from the folder labstyle, which is
an unchanged copy from the lab GUI guidelines. Nothing here sets a color code,
a font or a style sheet; the helpers only ask labstyle for a role.
"""

from PyQt6 import QtCore, QtGui, QtWidgets

from pathlib import Path

from labstyle import COLOR, SIZE, set_kind
from labstyle import icon as style_icon
from labstyle.tokens import PLOT_LINES

# Width of the left panel and of the right panel of each view.
SIDE_PANEL_WIDTH = 310
COLOR_SQUARE_SIZE = 16
# Phosphor icons that the lab style does not bring (see icon below).
OWN_ICON_FOLDER = Path(__file__).parent / "icons"
# Width of a scroll bar in the lab style (labstyle/style.qss).
SCROLL_BAR_WIDTH = 10


def side_column():
    """An empty column of fixed width for panels, and its vertical layout."""
    column = QtWidgets.QWidget()
    column.setFixedWidth(SIDE_PANEL_WIDTH)
    layout = QtWidgets.QVBoxLayout(column)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(SIZE["gap"])
    return column, layout


def icon(name, color_role="text"):
    """An icon in the color of a role, for a button or a tab.

    The lab style brings a small set of Phosphor icons. The ones FiberQuest
    needs on top of it are in gui/icons: the same icon set (Phosphor, regular
    weight), so both look alike. The style folder itself is never changed.
    """
    path = OWN_ICON_FOLDER / f"{name}.svg"
    if not path.exists():
        return style_icon(name, color_role)
    svg = path.read_text(encoding="utf-8").replace("currentColor", COLOR[color_role])
    pixmap = QtGui.QPixmap()
    pixmap.loadFromData(svg.encode("utf-8"), "SVG")
    return QtGui.QIcon(pixmap)


def scrolling(column):
    """Put a side column in a scroll area: a scroll bar appears only if the window is too low."""
    area = QtWidgets.QScrollArea()
    area.setWidget(column)
    area.setWidgetResizable(True)
    area.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    # Room for the scroll bar next to the column, so it never covers the panels.
    area.setFixedWidth(SIDE_PANEL_WIDTH + SCROLL_BAR_WIDTH)
    # The same background as the window, not that of an input.
    area.viewport().setAutoFillBackground(False)
    column.setAutoFillBackground(False)
    return area


def secondary_label(text=""):
    """The label of a field, a unit, or other less important text."""
    label = QtWidgets.QLabel(text)
    set_kind(label, "secondary")
    return label


def numbers_label(text=""):
    """A label for a number, an ID, a file name or a path."""
    label = QtWidgets.QLabel(text)
    set_kind(label, "numbers")
    return label


def note_label(text=""):
    """A longer text in the secondary look that wraps over several lines."""
    label = secondary_label(text)
    label.setWordWrap(True)
    return label


def field(label_text, content, tooltip=""):
    """A field with its label above it. content is a widget or a layout."""
    label = secondary_label(label_text)
    if tooltip:
        label.setToolTip(tooltip)
    layout = QtWidgets.QVBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(2)
    layout.addWidget(label)
    if isinstance(content, QtWidgets.QLayout):
        layout.addLayout(content)
    else:
        layout.addWidget(content)
    return layout


def readout_grid():
    """A grid for values that are only shown: the name at the left, the value at the right."""
    grid = QtWidgets.QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(SIZE["padding"])
    grid.setVerticalSpacing(SIZE["gap"])
    grid.setColumnStretch(1, 1)
    return grid


def add_readout(grid, label_text, content, tooltip=""):
    """Add one row to a readout grid. content is a widget or a layout. Returns the label."""
    row = grid.rowCount()
    label = secondary_label(label_text)
    if tooltip:
        label.setToolTip(tooltip)
    grid.addWidget(label, row, 0)
    if isinstance(content, QtWidgets.QLayout):
        grid.addLayout(content, row, 1)
    else:
        grid.addWidget(content, row, 1)
    return label


class Divider(QtWidgets.QWidget):
    """A thin horizontal line between two parts of a panel, in the border color of the style."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(1)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), QtGui.QColor(COLOR["border"]))


def default_roi_color(index):
    """Color of ROI number index (0, 1, 2, ...) until the user picks another one.

    These are the plot line colors of the lab style. They carry no meaning.
    """
    return PLOT_LINES[index % len(PLOT_LINES)]


def color_square(color):
    """An icon that is a filled square in the color of an ROI."""
    pixmap = QtGui.QPixmap(COLOR_SQUARE_SIZE, COLOR_SQUARE_SIZE)
    pixmap.fill(QtGui.QColor(color))
    return QtGui.QIcon(pixmap)


def color_square_label(color):
    """A small label that shows only the color of an ROI."""
    label = QtWidgets.QLabel()
    label.setPixmap(color_square(color).pixmap(COLOR_SQUARE_SIZE, COLOR_SQUARE_SIZE))
    return label


def see_through(color_role, alpha=50):
    """A style color that lets what is behind it show (alpha 0 to 255)."""
    color = QtGui.QColor(COLOR[color_role])
    color.setAlpha(alpha)
    return color


def dashed_pen(color_role="text_secondary"):
    """A thin dashed line in a style color, for marks drawn over an image."""
    pen = QtGui.QPen(QtGui.QColor(COLOR[color_role]))
    pen.setWidth(1)
    pen.setCosmetic(True)  # 1 pixel on screen at every zoom
    pen.setStyle(QtCore.Qt.PenStyle.DashLine)
    return pen


def solid_pen(color_role="text_secondary", width=1):
    """A solid line in a style color."""
    pen = QtGui.QPen(QtGui.QColor(COLOR[color_role]))
    pen.setWidth(width)
    pen.setCosmetic(True)
    return pen
