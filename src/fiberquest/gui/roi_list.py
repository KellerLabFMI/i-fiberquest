"""Table of ROIs: one row per ROI with its number, its name and, on the right, a
small colored square that is a button for the color picker. Optionally a
button to show or hide the ROI. Used in image mode (ROI manager) and in trace mode.

With editable names (image mode) a double click on a name lets the user type a
new name in the row itself. The number of an ROI never changes.

The table only shows what it is given and reports clicks; it keeps no ROI data.
"""

from PyQt6 import QtCore, QtGui, QtWidgets

from labstyle import SIZE

from fiberquest.gui.parts import color_square, icon

NUMBER_COLUMN = 0
NAME_COLUMN = 1


class RoiList(QtWidgets.QTableWidget):
    # row, new color (text as QColor.name() gives it)
    color_picked = QtCore.pyqtSignal(int, str)
    # row, visible
    visibility_toggled = QtCore.pyqtSignal(int, bool)
    # row, the name the user typed
    name_edited = QtCore.pyqtSignal(int, str)
    # The row that is selected now, -1 for none.
    current_row_changed = QtCore.pyqtSignal(int)

    def __init__(self, with_visibility=False, editable_names=False):
        # Columns: number, name, (show or hide), color.
        super().__init__(0, 4 if with_visibility else 3)
        self.with_visibility = with_visibility
        self.editable_names = editable_names
        self.filling = False  # the program is writing the cells, not the user
        self.color_buttons = []
        self.eye_buttons = []
        self.colors = []

        self.horizontalHeader().hide()
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(SIZE["control_height"])
        self.setShowGrid(False)
        resize_modes = QtWidgets.QHeaderView.ResizeMode
        for column in range(self.columnCount()):
            self.horizontalHeader().setSectionResizeMode(column, resize_modes.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(NAME_COLUMN, resize_modes.Stretch)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        if with_visibility:
            # Display only: there is nothing to do with a selected row.
            self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        else:
            self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.DoubleClicked)
        self.itemChanged.connect(self.on_item_changed)
        self.currentCellChanged.connect(lambda row, *_: self.current_row_changed.emit(row))

    def set_rows(self, names, colors, visible=None, numbers=None):
        """Show these ROIs. visible: list of True/False, used only with the show/hide buttons.

        numbers: the fixed number of each ROI, shown in front of the name.
        """
        selected_row = self.currentRow()
        self.blockSignals(True)  # rebuilding must not look like the user changing the selection
        self.filling = True
        self.setRowCount(0)
        self.setRowCount(len(names))
        self.color_buttons = []
        self.eye_buttons = []
        self.colors = list(colors)
        flags = QtCore.Qt.ItemFlag

        for row, name in enumerate(names):
            number_item = QtWidgets.QTableWidgetItem("" if numbers is None else str(numbers[row]))
            number_item.setFlags(flags.ItemIsEnabled | flags.ItemIsSelectable)
            number_item.setToolTip("Number of this ROI (fixed)")
            number_item.setTextAlignment(
                QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
            )
            self.setItem(row, NUMBER_COLUMN, number_item)
            self.setItem(row, NAME_COLUMN, QtWidgets.QTableWidgetItem(name))

            column = NAME_COLUMN + 1
            if self.with_visibility:
                eye_button = QtWidgets.QToolButton()
                eye_button.setAutoRaise(True)
                eye_button.setCheckable(True)
                eye_button.setChecked(True if visible is None else bool(visible[row]))
                eye_button.toggled.connect(lambda on, row=row: self.on_eye_toggled(row, on))
                self.show_eye_icon(eye_button)
                self.setCellWidget(row, column, eye_button)
                self.eye_buttons.append(eye_button)
                column += 1
            color_button = QtWidgets.QToolButton()
            color_button.setAutoRaise(True)
            color_button.setIcon(color_square(colors[row]))
            color_button.setToolTip("Change the color of this ROI")
            color_button.clicked.connect(lambda checked, row=row: self.pick_color(row))
            self.setCellWidget(row, column, color_button)
            self.color_buttons.append(color_button)

        self.show_name_flags()
        if 0 <= selected_row < len(names):
            self.setCurrentCell(selected_row, NAME_COLUMN)
        self.filling = False
        self.blockSignals(False)

    def setCurrentRow(self, row):
        """Select this row, -1 for none. (The same name as in a QListWidget.)"""
        if row < 0:
            self.setCurrentCell(-1, -1)
            self.clearSelection()
        else:
            self.setCurrentCell(row, NAME_COLUMN)

    def row_name(self, row):
        return self.item(row, NAME_COLUMN).text()

    def set_row_name(self, row, name):
        self.filling = True
        self.item(row, NAME_COLUMN).setText(name)
        self.filling = False

    def set_editable_names(self, editable):
        """Allow or forbid typing a new name (forbidden while the ROIs are locked)."""
        self.editable_names = editable
        self.filling = True
        self.show_name_flags()
        self.filling = False

    def show_name_flags(self):
        flags = QtCore.Qt.ItemFlag
        name_flags = flags.ItemIsEnabled | flags.ItemIsSelectable
        if self.editable_names:
            name_flags = name_flags | flags.ItemIsEditable
        for row in range(self.rowCount()):
            self.item(row, NAME_COLUMN).setFlags(name_flags)

    def start_editing_name(self, row):
        """Let the user type a new name in this row. Enter or a click elsewhere ends it."""
        if not self.editable_names or not 0 <= row < self.rowCount():
            return
        self.editItem(self.item(row, NAME_COLUMN))

    def on_item_changed(self, item):
        if self.filling or item.column() != NAME_COLUMN:
            return
        self.name_edited.emit(item.row(), item.text().strip())

    def set_row_color(self, row, color):
        self.colors[row] = color
        self.color_buttons[row].setIcon(color_square(color))

    def pick_color(self, row):
        chosen = QtWidgets.QColorDialog.getColor(QtGui.QColor(self.colors[row]), self, "ROI color")
        if chosen.isValid():
            self.set_row_color(row, chosen.name())
            self.color_picked.emit(row, chosen.name())

    def show_eye_icon(self, eye_button):
        """An open eye while the trace is shown, a crossed eye while it is hidden."""
        shown = eye_button.isChecked()
        eye_button.setIcon(icon("eye") if shown else icon("eye-slash", "text_secondary"))
        eye_button.setToolTip(
            ("Shown. Click to hide" if shown else "Hidden. Click to show")
            + " the trace of this ROI. It is still measured and saved."
        )

    def on_eye_toggled(self, row, on):
        self.show_eye_icon(self.eye_buttons[row])
        self.visibility_toggled.emit(row, on)
