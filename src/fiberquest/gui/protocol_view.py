"""Protocol mode: write, change and check stimulation protocols.

Left: the table of conditions (one row is one fiber at one power) and a box
that fills the table with every fiber at every power.
Right panel: the protocol (choose, new, copy, save, delete, and the settings
shared by all its trials) and the checks.

The view only edits protocol files (engine/protocol.py). It does not talk to
the camera, the board or the laser.
"""

from PyQt6 import QtCore, QtWidgets

from fiberquest.engine import protocol as protocols
from fiberquest.gui import theme

NEW_PROTOCOL = "(new protocol)"
COLUMNS = ["Fiber", "Power (mW)", ""]  # the last column holds the delete button of the row
FILL_HELP = (
    "A quick way to write the table. Tick the fibers, type the powers, and press the "
    "button: the table gets one condition for every ticked fiber at every power. "
    "For example 4 fibers and 2 powers give 8 conditions. "
    "The table can still be changed by hand afterwards."
)


def parse_numbers(text):
    """Numbers typed with commas or spaces between them, for example "1, 5"."""
    return [float(part) for part in text.replace(",", " ").split()]


class ProtocolView(QtWidgets.QWidget):
    # The list of saved protocols changed (saved, deleted): name of the protocol in use.
    protocols_changed = QtCore.pyqtSignal(str)

    def __init__(self, folder, max_power_mw):
        super().__init__()
        self.folder = folder
        self.max_power_mw = float(max_power_mw)
        self.fibers = {}  # {number: name} of the fiber set in use
        self.protocol_name = ""  # the saved protocol in use, "" for a new one
        self.modified = False
        self.filling = False  # the controls are being filled by the program, not the user

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.ACTIVE_THEME.spacing_px)
        layout.addWidget(self.build_conditions_box(), stretch=1)
        layout.addLayout(self.build_fill_column())
        layout.addWidget(self.build_right_panel())

        self.refresh_combo()
        self.show_protocol(protocols.Protocol())

    # ----- building -----

    def build_conditions_box(self):
        self.table = QtWidgets.QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(2, 44)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        self.table.itemChanged.connect(self.on_edited)
        self.add_row_button = QtWidgets.QPushButton("Add condition")
        self.clear_button = QtWidgets.QPushButton("Delete all")
        theme.set_button_icon(self.add_row_button, "plus")
        theme.set_button_icon(self.clear_button, "trash-2")
        self.add_row_button.clicked.connect(lambda: self.add_row())
        self.clear_button.clicked.connect(self.delete_all_rows)
        buttons = QtWidgets.QHBoxLayout()
        buttons.addWidget(self.add_row_button)
        buttons.addStretch()
        buttons.addWidget(self.clear_button)

        box = QtWidgets.QGroupBox("Conditions: each one is stimulated once per block")
        layout = QtWidgets.QVBoxLayout(box)
        layout.addWidget(self.table)
        layout.addLayout(buttons)
        return box

    def build_fill_column(self):
        help_label = QtWidgets.QLabel(FILL_HELP)
        help_label.setWordWrap(True)
        help_label.setObjectName("dimLabel")
        self.fill_fiber_list = QtWidgets.QListWidget()
        self.fill_fiber_list.itemChanged.connect(self.show_fill_count)
        self.fill_powers_edit = QtWidgets.QLineEdit("1, 5")
        self.fill_powers_edit.setToolTip("Powers in mW with commas between them")
        self.fill_powers_edit.textChanged.connect(self.show_fill_count)
        self.fill_button = QtWidgets.QPushButton()
        self.fill_button.clicked.connect(self.fill_combinations)

        box = QtWidgets.QGroupBox("Fill the table")
        layout = QtWidgets.QVBoxLayout(box)
        layout.addWidget(help_label)
        layout.addWidget(QtWidgets.QLabel("Fibers"))
        layout.addWidget(self.fill_fiber_list)
        layout.addWidget(QtWidgets.QLabel("Powers (mW)"))
        layout.addWidget(self.fill_powers_edit)
        layout.addWidget(self.fill_button)
        box.setFixedWidth(380)
        # The box keeps its own height at the top; the room under it stays free.
        column = QtWidgets.QVBoxLayout()
        column.addWidget(box)
        column.addStretch()
        return column

    def ms_spin(self, tooltip=""):
        spin = QtWidgets.QDoubleSpinBox()
        spin.setRange(0, 3_600_000)
        spin.setDecimals(0)
        spin.setSingleStep(100)
        spin.setSuffix(" ms")
        spin.setToolTip(tooltip)
        spin.valueChanged.connect(self.on_edited)
        return spin

    def build_right_panel(self):
        panel, layout = theme.make_side_panel()

        # Protocol: the dropdown chooses a saved one; the four buttons under it.
        self.combo = QtWidgets.QComboBox()
        self.combo.activated.connect(self.on_protocol_chosen)
        button_row = QtWidgets.QHBoxLayout()
        button_row.setSpacing(4)
        for attribute, text, tooltip, function in (
            ("new_button", "New", "New empty protocol", self.new_protocol),
            ("duplicate_button", "Copy", "Save a copy under a new name", self.save_as),
            ("save_button", "Save", "Save this protocol", self.save),
            ("delete_button", "Delete", "Delete this protocol", self.delete),
        ):
            # Text only: four buttons with icons do not fit the width of the panel.
            button = QtWidgets.QPushButton(text)
            button.setToolTip(tooltip)
            button.clicked.connect(function)
            setattr(self, attribute, button)
            button_row.addWidget(button)
        self.modified_label = QtWidgets.QLabel("Changed, not saved")
        self.modified_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        theme.set_style_flag(self.modified_label, "warning", True)

        # Settings shared by all trials of the protocol. All times in ms.
        self.baseline_before_spin = self.ms_spin("Recording before the first trial")
        self.baseline_after_spin = self.ms_spin("Recording after the last trial")
        self.blocks_spin = QtWidgets.QSpinBox()
        self.blocks_spin.setRange(1, 10000)
        self.blocks_spin.setToolTip("Every block holds each condition once, in shuffled order")
        self.blocks_spin.valueChanged.connect(self.on_edited)
        self.pre_spin = self.ms_spin("Time from the start of a trial to its stimulation")
        self.stim_spin = self.ms_spin(
            "Length of the stimulation: one laser pulse in every frame for this time. "
            "The same in every trial."
        )
        self.post_min_spin = self.ms_spin("Shortest time after the stimulation")
        self.post_max_spin = self.ms_spin(
            "Longest time after the stimulation. Each trial gets a random time between the two."
        )
        self.never_twice_check = QtWidgets.QCheckBox("Never the same fiber twice in a row")
        self.never_twice_check.toggled.connect(self.on_edited)

        protocol_box = QtWidgets.QGroupBox("Protocol")
        protocol_layout = QtWidgets.QVBoxLayout(protocol_box)
        protocol_layout.addWidget(self.combo)
        protocol_layout.addLayout(button_row)
        protocol_layout.addWidget(self.modified_label)
        form = QtWidgets.QFormLayout()
        form.addRow("Baseline before", self.baseline_before_spin)
        form.addRow("Blocks", self.blocks_spin)
        form.addRow("Trial: pre", self.pre_spin)
        form.addRow("Trial: stimulation", self.stim_spin)
        form.addRow("Trial: post, shortest", self.post_min_spin)
        form.addRow("Trial: post, longest", self.post_max_spin)
        form.addRow("Baseline after", self.baseline_after_spin)
        form.addRow(self.never_twice_check)
        protocol_layout.addLayout(form)
        layout.addWidget(protocol_box)

        # Checks: the size of the experiment as a small table, then what is wrong.
        self.conditions_value = QtWidgets.QLabel()
        self.trials_value = QtWidgets.QLabel()
        self.trial_length_value = QtWidgets.QLabel()
        self.length_value = QtWidgets.QLabel()
        self.state_label = QtWidgets.QLabel()
        self.errors_label = QtWidgets.QLabel()
        self.errors_label.setWordWrap(True)
        theme.set_style_flag(self.errors_label, "error", True)
        self.warnings_label = QtWidgets.QLabel()
        self.warnings_label.setWordWrap(True)
        theme.set_style_flag(self.warnings_label, "warning", True)
        self.names_button = QtWidgets.QPushButton("Use the fiber names of the set")
        self.names_button.setToolTip(
            "Write the names the fibers have now into the protocol, after checking that the "
            "numbers still mean the same fibers"
        )
        self.names_button.clicked.connect(self.use_current_names)
        check_box = QtWidgets.QGroupBox("Checks")
        check_layout = QtWidgets.QVBoxLayout(check_box)
        check_form = QtWidgets.QFormLayout()
        check_form.addRow("Conditions", self.conditions_value)
        check_form.addRow("Trials", self.trials_value)
        check_form.addRow("One trial", self.trial_length_value)
        check_form.addRow("Experiment", self.length_value)
        check_layout.addLayout(check_form)
        check_layout.addWidget(self.state_label)
        check_layout.addWidget(self.errors_label)
        check_layout.addWidget(self.warnings_label)
        check_layout.addWidget(self.names_button)
        layout.addWidget(check_box)
        layout.addStretch()
        return panel

    # ----- from outside -----

    def set_folder(self, folder):
        self.folder = folder
        self.refresh_combo()

    def set_max_power(self, max_power_mw):
        self.max_power_mw = float(max_power_mw)
        self.refresh_checks()

    def set_fibers(self, fibers):
        """fibers: {number: name} of the fiber set in use."""
        if fibers == self.fibers:
            return
        protocol = self.read_protocol()
        self.fibers = dict(fibers)
        self.fill_fiber_list.blockSignals(True)
        self.fill_fiber_list.clear()
        for number, name in sorted(self.fibers.items()):
            item = QtWidgets.QListWidgetItem(self.fiber_text(number, name))
            item.setData(QtCore.Qt.ItemDataRole.UserRole, number)
            item.setCheckState(QtCore.Qt.CheckState.Checked)
            self.fill_fiber_list.addItem(item)
        self.fill_fiber_list.blockSignals(False)
        # As high as its rows, up to 12 rows; more fibers scroll.
        row_height = max(self.fill_fiber_list.sizeHintForRow(0), 20)
        rows = min(max(len(self.fibers), 2), 12)
        self.fill_fiber_list.setFixedHeight(rows * row_height + 8)
        self.show_fill_count()
        modified = self.modified
        self.show_protocol(protocol)  # the fiber dropdowns show the new names
        self.set_modified(modified)

    def set_locked(self, locked):
        """No editing while an experiment runs."""
        self.setEnabled(not locked)

    # ----- table -----

    def fiber_text(self, number, name):
        return f"{number}  {name}"

    def add_row(self, condition=None):
        if condition is None:
            number = min(self.fibers) if self.fibers else 1
            condition = protocols.Condition(number, self.fibers.get(number, ""), 1.0)
        was_filling, self.filling = self.filling, True
        row = self.table.rowCount()
        self.table.insertRow(row)
        combo = QtWidgets.QComboBox()
        for number, name in sorted(self.fibers.items()):
            # A fiber the protocol names differently keeps the protocol's name in its data.
            combo.addItem(self.fiber_text(number, name), (number, name))
        index = next(
            (i for i in range(combo.count()) if combo.itemData(i)[0] == condition.fiber), -1
        )
        if index < 0:
            combo.addItem(f"{condition.fiber}  {condition.name}  (not in the fiber set)",
                          (condition.fiber, condition.name))
            index = combo.count() - 1
        elif condition.name != self.fibers[condition.fiber]:
            combo.setItemText(index, f"{condition.fiber}  {self.fibers[condition.fiber]}"
                                     f"  (protocol: {condition.name})")
            combo.setItemData(index, (condition.fiber, condition.name))
        combo.setCurrentIndex(index)
        combo.activated.connect(self.on_fiber_picked)
        self.table.setCellWidget(row, 0, combo)
        self.table.setItem(row, 1, QtWidgets.QTableWidgetItem(f"{condition.power_mw:g}"))
        delete_button = QtWidgets.QToolButton()
        delete_button.setIcon(theme.icon("trash-2"))
        delete_button.setToolTip("Delete this condition")
        delete_button.clicked.connect(self.delete_row_of_button)
        self.table.setCellWidget(row, 2, delete_button)
        self.filling = was_filling
        self.on_edited()

    def on_fiber_picked(self, index):
        """A fiber chosen by hand takes the name it has now."""
        combo = self.sender()
        number = combo.itemData(index)[0]
        if number in self.fibers:
            combo.setItemData(index, (number, self.fibers[number]))
            combo.setItemText(index, self.fiber_text(number, self.fibers[number]))
        self.on_edited()

    def delete_row_of_button(self):
        """The trash button of a row deletes that row."""
        button = self.sender()
        for row in range(self.table.rowCount()):
            if self.table.cellWidget(row, 2) is button:
                self.table.removeRow(row)
                self.on_edited()
                return

    def delete_all_rows(self):
        if self.table.rowCount():
            self.table.setRowCount(0)
            self.on_edited()

    def use_current_names(self):
        protocol = self.read_protocol()
        for condition in protocol.conditions:
            if condition.fiber in self.fibers:
                condition.name = self.fibers[condition.fiber]
        self.show_protocol(protocol)
        self.set_modified(True)

    def fill_choice(self):
        """The ticked fibers as (number, name) and the typed powers. Powers are None if unreadable."""
        fibers = []
        for row in range(self.fill_fiber_list.count()):
            item = self.fill_fiber_list.item(row)
            if item.checkState() == QtCore.Qt.CheckState.Checked:
                number = item.data(QtCore.Qt.ItemDataRole.UserRole)
                fibers.append((number, self.fibers[number]))
        try:
            powers = parse_numbers(self.fill_powers_edit.text())
        except ValueError:
            powers = None
        return fibers, powers

    def show_fill_count(self, *_):
        fibers, powers = self.fill_choice()
        if powers is None:
            self.fill_button.setText("Powers: numbers with commas, like 1, 5")
            self.fill_button.setEnabled(False)
            return
        count = len(fibers) * len(powers)
        self.fill_button.setText(
            f"Fill the table: {len(fibers)} fibers x {len(powers)} powers = {count} conditions"
        )
        self.fill_button.setEnabled(count > 0)

    def fill_combinations(self):
        fibers, powers = self.fill_choice()
        if not fibers or not powers:
            return
        if self.table.rowCount():
            answer = QtWidgets.QMessageBox.question(
                self, "Fill the table", "The conditions in the table are replaced. Go on?"
            )
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        self.set_conditions(protocols.fill_combinations(fibers, powers))
        self.set_modified(True)

    def set_conditions(self, conditions):
        self.filling = True
        self.table.setRowCount(0)
        for condition in conditions:
            self.add_row(condition)
        self.filling = False
        self.refresh_checks()

    # ----- protocol in and out of the controls -----

    def show_protocol(self, protocol):
        self.filling = True
        self.baseline_before_spin.setValue(protocol.baseline_before_ms)
        self.baseline_after_spin.setValue(protocol.baseline_after_ms)
        self.blocks_spin.setValue(protocol.blocks)
        self.pre_spin.setValue(protocol.pre_ms)
        self.stim_spin.setValue(protocol.stim_ms)
        self.post_min_spin.setValue(protocol.post_min_ms)
        self.post_max_spin.setValue(protocol.post_max_ms)
        self.never_twice_check.setChecked(protocol.never_same_fiber_twice)
        self.set_conditions(protocol.conditions)
        self.filling = False
        self.set_modified(False)

    def read_protocol(self):
        """The protocol as the controls show it. A cell that is not a number counts as 0."""

        def number(row, column):
            item = self.table.item(row, column)
            try:
                return float(item.text().replace(",", "."))
            except (AttributeError, ValueError):
                return 0.0

        conditions = []
        for row in range(self.table.rowCount()):
            fiber, name = self.table.cellWidget(row, 0).currentData()
            conditions.append(protocols.Condition(fiber, name, number(row, 1)))
        return protocols.Protocol(
            name=self.protocol_name,
            baseline_before_ms=self.baseline_before_spin.value(),
            baseline_after_ms=self.baseline_after_spin.value(),
            blocks=self.blocks_spin.value(),
            pre_ms=self.pre_spin.value(),
            stim_ms=self.stim_spin.value(),
            post_min_ms=self.post_min_spin.value(),
            post_max_ms=self.post_max_spin.value(),
            never_same_fiber_twice=self.never_twice_check.isChecked(),
            conditions=conditions,
        )

    def on_edited(self, *_):
        if self.filling:
            return
        self.set_modified(True)

    def set_modified(self, modified):
        self.modified = modified
        self.modified_label.setVisible(modified)
        self.refresh_checks()

    # ----- checks -----

    def problems(self):
        return protocols.check_protocol(self.read_protocol(), self.fibers, self.max_power_mw)

    def refresh_checks(self):
        if self.filling:
            return
        protocol = self.read_protocol()
        problems = protocols.check_protocol(protocol, self.fibers, self.max_power_mw)
        errors = [p.text for p in problems if p.is_error]
        warnings = [p.text for p in problems if not p.is_error]

        trials = protocol.blocks * len(protocol.conditions)
        seconds = protocols.expected_frames(protocol) * protocols.DEFAULT_FRAME_MS / 1000
        shortest = (protocol.pre_ms + protocol.stim_ms + protocol.post_min_ms) / 1000
        longest = (protocol.pre_ms + protocol.stim_ms + protocol.post_max_ms) / 1000
        self.conditions_value.setText(str(len(protocol.conditions)))
        self.trials_value.setText(f"{trials}  ({protocol.blocks} blocks)")
        self.trial_length_value.setText(f"{shortest:g} to {longest:g} s")
        self.length_value.setText(f"about {seconds / 60:.1f} min")

        self.state_label.setText("Ready to run" if not errors else "Cannot run yet")
        theme.set_style_flag(self.state_label, "ok", not errors)
        theme.set_style_flag(self.state_label, "error", bool(errors))
        self.errors_label.setText("\n".join(f"\u2022 {text}" for text in errors))
        self.errors_label.setVisible(bool(errors))
        self.warnings_label.setText("\n".join(f"\u2022 {text}" for text in warnings))
        self.warnings_label.setVisible(bool(warnings))
        self.names_button.setVisible(bool(warnings))
        self.save_button.setEnabled(self.modified or self.protocol_name == "")
        self.delete_button.setEnabled(self.protocol_name != "")

    # ----- files -----

    def refresh_combo(self):
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem(NEW_PROTOCOL, "")
        for name in protocols.list_protocols(self.folder):
            self.combo.addItem(name, name)
        self.combo.setCurrentIndex(max(self.combo.findData(self.protocol_name), 0))
        self.combo.blockSignals(False)

    def may_drop_changes(self):
        if not self.modified:
            return True
        answer = QtWidgets.QMessageBox.question(
            self, "Protocol", "The changes to this protocol are not saved. Drop them?"
        )
        return answer == QtWidgets.QMessageBox.StandardButton.Yes

    def on_protocol_chosen(self, index):
        name = self.combo.itemData(index)
        if name == self.protocol_name and name != "":
            return
        if not self.may_drop_changes():
            self.refresh_combo()
            return
        if name == "":
            self.protocol_name = ""
            self.show_protocol(protocols.Protocol())
        else:
            self.open_protocol(name)
        self.refresh_combo()

    def open_protocol(self, name):
        try:
            protocol = protocols.load_protocol(self.folder, name)
        except (OSError, ValueError) as error:
            QtWidgets.QMessageBox.warning(self, "Protocol", f"Could not read '{name}'.\n{error}")
            return False
        self.protocol_name = name
        self.show_protocol(protocol)
        self.refresh_combo()
        return True

    def new_protocol(self):
        if not self.may_drop_changes():
            return
        self.protocol_name = ""
        self.show_protocol(protocols.Protocol())
        self.refresh_combo()

    def save(self):
        if self.protocol_name == "":
            self.save_as()
        else:
            self.write(self.protocol_name)

    def save_as(self):
        name, ok = QtWidgets.QInputDialog.getText(self, "Protocol", "Name of the protocol:")
        if not ok:
            return
        try:
            name = protocols.check_name(name)
        except ValueError as error:
            QtWidgets.QMessageBox.warning(self, "Protocol", str(error))
            return
        if name in protocols.list_protocols(self.folder) and name != self.protocol_name:
            answer = QtWidgets.QMessageBox.question(
                self, "Protocol", f"A protocol '{name}' exists. Replace it?"
            )
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        self.write(name)

    def write(self, name):
        protocol = self.read_protocol()
        protocol.name = name
        try:
            protocols.save_protocol(self.folder, protocol)
        except OSError as error:
            QtWidgets.QMessageBox.warning(self, "Protocol", str(error))
            return
        self.protocol_name = name
        self.set_modified(False)
        self.refresh_combo()
        self.protocols_changed.emit(name)

    def delete(self):
        if self.protocol_name == "":
            return
        answer = QtWidgets.QMessageBox.question(
            self, "Protocol", f"Delete the protocol '{self.protocol_name}'?"
        )
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        protocols.delete_protocol(self.folder, self.protocol_name)
        self.protocol_name = ""
        self.show_protocol(protocols.Protocol())
        self.refresh_combo()
        self.protocols_changed.emit("")
