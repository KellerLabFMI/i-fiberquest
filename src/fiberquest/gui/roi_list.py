"""List of ROIs: one row per ROI with its number, its name and, on the right, a
small colored square that is a button for the color picker. Optionally an eye
button to show or hide the ROI. Used in image mode (ROI manager) and in trace mode.

With editable_names (image mode) a double click on a row lets the user type a
new name in the row itself. The number of an ROI never changes.

The list only shows what it is given and reports clicks; it keeps no ROI data.
"""

from PyQt6 import QtCore, QtGui, QtWidgets

from fiberquest.gui import theme

COLOR_BUTTON_SIZE = 16


def color_square(color):
    """An icon that is just a filled square of this color."""
    pixmap = QtGui.QPixmap(COLOR_BUTTON_SIZE, COLOR_BUTTON_SIZE)
    pixmap.fill(QtGui.QColor(color))
    return QtGui.QIcon(pixmap)


class RoiList(QtWidgets.QListWidget):
    # row, new color (text like "#4dd0e1")
    color_picked = QtCore.pyqtSignal(int, str)
    # row, visible
    visibility_toggled = QtCore.pyqtSignal(int, bool)
    # row, the name the user typed
    name_edited = QtCore.pyqtSignal(int, str)

    def __init__(self, with_visibility=False, editable_names=False):
        super().__init__()
        self.with_visibility = with_visibility
        self.editable_names = editable_names
        if editable_names:
            self.itemDoubleClicked.connect(lambda item: self.start_editing_name(self.row(item)))
        self.name_labels = []
        self.color_buttons = []
        self.eye_buttons = []
        self.colors = []

    def set_rows(self, names, colors, visible=None, numbers=None):
        """Show these ROIs. visible: list of True/False, used only with the eye buttons.

        numbers: the fixed number of each ROI, shown in front of the name.
        """
        selected_row = self.currentRow()
        self.blockSignals(True)  # rebuilding must not look like the user changing the selection
        self.clear()
        self.name_labels = []
        self.color_buttons = []
        self.eye_buttons = []
        self.colors = list(colors)

        for row, name in enumerate(names):
            # The name is a line edit that looks and behaves like a label until
            # start_editing_name() opens it for typing.
            name_label = QtWidgets.QLineEdit(name)
            name_label.setFrame(False)
            name_label.setStyleSheet("QLineEdit:read-only { background: transparent; }")
            self.close_name_edit(name_label)
            name_label.editingFinished.connect(lambda row=row: self.on_name_typed(row))
            color_button = QtWidgets.QToolButton()
            color_button.setAutoRaise(True)
            color_button.setIcon(color_square(colors[row]))
            color_button.setToolTip("Change the color of this ROI")
            color_button.clicked.connect(lambda checked, row=row: self.pick_color(row))

            row_widget = QtWidgets.QWidget()
            row_layout = QtWidgets.QHBoxLayout(row_widget)
            row_layout.setContentsMargins(4, 1, 4, 1)
            if numbers is not None:
                number_label = QtWidgets.QLabel(str(numbers[row]))
                number_label.setMinimumWidth(18)
                number_label.setToolTip("Number of this ROI (fixed)")
                row_layout.addWidget(number_label)
            row_layout.addWidget(name_label, stretch=1)
            if self.with_visibility:
                eye_button = QtWidgets.QToolButton()
                eye_button.setAutoRaise(True)
                eye_button.setCheckable(True)
                eye_button.setChecked(True if visible is None else bool(visible[row]))
                eye_button.setToolTip("Show or hide the trace of this ROI")
                eye_button.toggled.connect(lambda on, row=row: self.on_eye_toggled(row, on))
                self.show_eye_icon(eye_button)
                row_layout.addWidget(eye_button)
                self.eye_buttons.append(eye_button)
            row_layout.addWidget(color_button)

            item = QtWidgets.QListWidgetItem()
            item.setSizeHint(row_widget.sizeHint())
            self.addItem(item)
            self.setItemWidget(item, row_widget)
            self.name_labels.append(name_label)
            self.color_buttons.append(color_button)

        if 0 <= selected_row < len(names):
            self.setCurrentRow(selected_row)
        self.blockSignals(False)

    def row_name(self, row):
        return self.name_labels[row].text()

    def set_row_name(self, row, name):
        self.name_labels[row].setText(name)

    def close_name_edit(self, name_label):
        """Back to looking like a label: no typing, and clicks go to the list row."""
        name_label.setReadOnly(True)
        name_label.deselect()
        name_label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        name_label.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)

    def start_editing_name(self, row):
        """Let the user type a new name in this row. Enter or a click elsewhere ends it."""
        if not self.editable_names or not 0 <= row < len(self.name_labels):
            return
        name_label = self.name_labels[row]
        name_label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        name_label.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        name_label.setReadOnly(False)
        name_label.setFocus()
        name_label.selectAll()

    def on_name_typed(self, row):
        name_label = self.name_labels[row]
        if name_label.isReadOnly():
            return
        self.close_name_edit(name_label)
        self.name_edited.emit(row, name_label.text().strip())

    def set_row_color(self, row, color):
        self.colors[row] = color
        self.color_buttons[row].setIcon(color_square(color))

    def pick_color(self, row):
        chosen = QtWidgets.QColorDialog.getColor(QtGui.QColor(self.colors[row]), self, "ROI color")
        if chosen.isValid():
            self.set_row_color(row, chosen.name())
            self.color_picked.emit(row, chosen.name())

    def show_eye_icon(self, eye_button):
        eye_button.setIcon(theme.icon("eye" if eye_button.isChecked() else "eye-off"))

    def on_eye_toggled(self, row, on):
        self.show_eye_icon(self.eye_buttons[row])
        self.visibility_toggled.emit(row, on)
