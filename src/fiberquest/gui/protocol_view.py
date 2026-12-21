"""Experiment setup: what an experiment does.

"No stimulation" only records; its length is set here. A stimulation protocol
is written, changed and checked here.

Left: the table of conditions (one row is one fiber at one power). Rows are
selected by clicking them (Ctrl or Shift for several) and deleted with the
Delete button or the Delete key.
Right panel: the protocol (choose, new, copy, save, delete, and the settings
shared by all its trials) and the checks.

The view only edits protocol files (engine/protocol.py). It does not talk to
the camera, the board or the laser.
"""

from PyQt6 import QtCore, QtGui, QtWidgets

from fiberquest.engine import protocol as protocols
from labstyle import SIZE, Panel, StatusDot, set_kind

from fiberquest.gui.parts import (
    add_readout,
    field,
    icon,
    note_label,
    numbers_label,
    readout_grid,
    side_column,
)

NEW_PROTOCOL = "(new protocol)"
NO_STIMULATION = "No stimulation"
LENGTH_UNITS = (("ms", 1), ("s", 1000), ("min", 60000))  # unit, its length in ms
NO_STIMULATION_KEY = "\x00no stimulation"  # cannot be the name of a protocol file
NO_STIMULATION_HELP = (
    "No stimulation: the experiment only records, for the length set at the right.\n"
    "Press New to write a stimulation protocol."
)
COLUMNS = ["Fiber", "Power (mW)"]


class ProtocolView(QtWidgets.QWidget):
    # The list of saved protocols changed (saved, deleted): name of the protocol in use.
    protocols_changed = QtCore.pyqtSignal(str)
    # The length of the experiment without stimulation was changed, in ms.
    no_stimulation_length_changed = QtCore.pyqtSignal(float)
    # What the next experiment will do has changed: another protocol, an edit, a save.
    experiment_changed = QtCore.pyqtSignal()

    def __init__(self, folder, max_power_mw, no_stimulation_ms=300000.0):
        super().__init__()
        self.folder = folder
        self.max_power_mw = float(max_power_mw)
        self.fibers = {}  # {number: name} of the fiber set in use
        self.protocol_name = ""  # the saved protocol in use, "" for a new one
        self.no_stimulation = True  # "No stimulation" is shown, not a protocol
        self.no_stimulation_ms = float(no_stimulation_ms)
        self.modified = False
        # The controls are being built or filled by the program, not changed by the user.
        self.filling = True

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SIZE["gap"])
        # Left: the conditions of a protocol, or a short text for "No stimulation".
        notice = note_label(NO_STIMULATION_HELP)
        notice.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.left_stack = QtWidgets.QStackedWidget()
        self.left_stack.addWidget(notice)
        self.left_stack.addWidget(self.build_conditions_box())
        layout.addWidget(self.left_stack, stretch=1)
        layout.addWidget(self.build_right_panel())

        self.filling = False
        self.show_no_stimulation()

    # ----- building -----

    def build_conditions_box(self):
        self.table = QtWidgets.QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setDefaultSectionSize(SIZE["control_height"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        # Whole rows are selected, several with Ctrl or Shift.
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.itemChanged.connect(self.on_edited)
        self.table.itemSelectionChanged.connect(self.show_delete_button)
        self.add_row_button = QtWidgets.QPushButton("Add condition")
        self.add_row_button.setIcon(icon("plus"))
        self.delete_rows_button = QtWidgets.QPushButton("Remove")
        self.delete_rows_button.setIcon(icon("trash"))
        self.delete_rows_button.setToolTip("Remove the selected conditions (Delete key)")
        self.add_row_button.clicked.connect(lambda: self.add_row())
        self.delete_rows_button.clicked.connect(self.delete_selected_rows)
        delete_shortcut = QtGui.QShortcut(QtGui.QKeySequence.StandardKey.Delete, self.table)
        delete_shortcut.setContext(QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut)
        delete_shortcut.activated.connect(self.delete_selected_rows)
        buttons = QtWidgets.QHBoxLayout()
        buttons.addWidget(self.add_row_button)
        buttons.addWidget(self.delete_rows_button)
        buttons.addStretch()

        box = Panel("Conditions")
        box.body.addWidget(note_label("Each condition is stimulated once per block."))
        box.body.addWidget(self.table)
        box.body.addLayout(buttons)
        self.show_delete_button()
        return box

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
        panel, layout = side_column()

        # Protocol: the dropdown chooses a saved one; the four buttons under it.
        self.combo = QtWidgets.QComboBox()
        self.combo.activated.connect(self.on_protocol_chosen)
        button_row = QtWidgets.QHBoxLayout()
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
            button_row.addWidget(button, stretch=1)
        set_kind(self.delete_button, "danger")  # a deleted protocol file is gone
        self.modified_label = StatusDot("warning", "Changed, not saved")

        # Settings shared by all trials of the protocol. All times in ms.
        self.baseline_before_spin = self.ms_spin("Recording before the first trial")
        self.baseline_after_spin = self.ms_spin("Recording after the last trial")
        self.blocks_spin = QtWidgets.QSpinBox()
        self.blocks_spin.setRange(1, 10000)
        self.blocks_spin.setSuffix(" blocks")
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

        protocol_box = Panel("Protocol")
        protocol_layout = protocol_box.body
        protocol_layout.addWidget(self.combo)
        protocol_layout.addLayout(button_row)
        protocol_layout.addWidget(self.modified_label)
        # "No stimulation" has one setting: how long to record.
        # A number and its unit. The length itself is kept in ms.
        self.length_spin = QtWidgets.QDoubleSpinBox()
        self.length_spin.setToolTip("Length of the recording")
        self.length_unit = QtWidgets.QComboBox()
        for unit, unit_ms in LENGTH_UNITS:
            self.length_unit.addItem(unit, unit_ms)
        self.length_unit.setToolTip("Unit of the length")
        self.length_unit.setCurrentIndex(self.best_length_unit())
        self.show_length()
        self.length_spin.valueChanged.connect(self.on_length_edited)
        self.length_unit.currentIndexChanged.connect(self.show_length)
        length_row = QtWidgets.QHBoxLayout()
        length_row.addWidget(self.length_spin, stretch=1)
        length_row.addWidget(self.length_unit)
        self.length_widget = QtWidgets.QWidget()
        length_layout = QtWidgets.QVBoxLayout(self.length_widget)
        length_layout.setContentsMargins(0, 0, 0, 0)
        length_layout.addLayout(field("Length", length_row))
        protocol_layout.addWidget(self.length_widget)
        # The settings of a protocol, two in a row, each with its label above it.
        self.trial_widget = QtWidgets.QWidget()
        form = QtWidgets.QGridLayout(self.trial_widget)
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(SIZE["gap"])
        form.setVerticalSpacing(SIZE["gap"])
        for position, (label, spin) in enumerate(
            (
                ("Baseline before", self.baseline_before_spin),
                ("Baseline after", self.baseline_after_spin),
                ("Trial: pre", self.pre_spin),
                ("Trial: stimulation", self.stim_spin),
                ("Trial: post, shortest", self.post_min_spin),
                ("Trial: post, longest", self.post_max_spin),
                ("Blocks", self.blocks_spin),
            )
        ):
            form.addLayout(field(label, spin, spin.toolTip()), position // 2, position % 2)
        form.addWidget(self.never_twice_check, 4, 0, 1, 2)
        protocol_layout.addWidget(self.trial_widget)
        layout.addWidget(protocol_box)

        # Checks: the size of the experiment as a small table, then what is wrong.
        self.conditions_value = numbers_label()
        self.trials_value = numbers_label()
        self.trial_length_value = numbers_label()
        self.length_value = numbers_label()
        # Can the experiment run: a dot with a word. The reasons are listed under it.
        self.state_text = ""
        self.state_dot = StatusDot("idle", "")
        self.errors_label = QtWidgets.QLabel()
        self.errors_label.setWordWrap(True)
        self.warnings_dot = StatusDot("warning", "Needs attention")
        self.warnings_label = QtWidgets.QLabel()
        self.warnings_label.setWordWrap(True)
        self.names_button = QtWidgets.QPushButton("Use the fiber names of the set")
        self.names_button.setToolTip(
            "Write the names the fibers have now into the protocol, after checking that the "
            "numbers still mean the same fibers"
        )
        self.names_button.clicked.connect(self.use_current_names)
        check_box = Panel("Checks")
        check_layout = check_box.body
        check_grid = readout_grid()
        # Conditions, trials and one trial belong to a protocol: hidden for "No stimulation".
        self.protocol_readouts = []
        for label, value in (
            ("Conditions", self.conditions_value),
            ("Trials", self.trials_value),
            ("One trial", self.trial_length_value),
        ):
            self.protocol_readouts += [add_readout(check_grid, label, value), value]
        add_readout(check_grid, "Experiment", self.length_value)
        check_layout.addLayout(check_grid)
        check_layout.addWidget(self.state_dot)
        check_layout.addWidget(self.errors_label)
        check_layout.addWidget(self.warnings_dot)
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
        power_item = QtWidgets.QTableWidgetItem(f"{condition.power_mw:g}")
        # Numbers are right-aligned in a table.
        power_item.setTextAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        self.table.setItem(row, 1, power_item)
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

    def selected_rows(self):
        return sorted({index.row() for index in self.table.selectionModel().selectedRows()})

    def show_delete_button(self):
        self.delete_rows_button.setEnabled(bool(self.selected_rows()))

    def delete_selected_rows(self):
        rows = self.selected_rows()
        for row in reversed(rows):
            self.table.removeRow(row)
        if rows:
            self.on_edited()

    def use_current_names(self):
        protocol = self.read_protocol()
        for condition in protocol.conditions:
            if condition.fiber in self.fibers:
                condition.name = self.fibers[condition.fiber]
        self.show_protocol(protocol)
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
        self.update_checks()
        self.experiment_changed.emit()

    def experiment_name(self):
        """What the next experiment runs, as shown in the left panel."""
        if self.no_stimulation:
            return NO_STIMULATION
        name = self.protocol_name or "new protocol"
        return f"{name} (not saved)" if self.modified or self.protocol_name == "" else name

    def update_checks(self):
        self.save_button.setEnabled(not self.no_stimulation and (self.modified or self.protocol_name == ""))
        self.duplicate_button.setEnabled(not self.no_stimulation)
        self.delete_button.setEnabled(not self.no_stimulation and self.protocol_name != "")
        for widget in self.protocol_readouts:
            widget.setVisible(not self.no_stimulation)
        if self.no_stimulation:
            seconds = self.no_stimulation_ms / 1000
            self.length_value.setText(f"{seconds / 60:.1f} min" if seconds >= 120 else f"{seconds:g} s")
            self.show_state(True)
            for widget in (self.errors_label, self.warnings_dot, self.warnings_label, self.names_button):
                widget.setVisible(False)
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

        self.show_state(not errors)
        self.errors_label.setText("\n".join(f"\u2022 {text}" for text in errors))
        self.errors_label.setVisible(bool(errors))
        self.warnings_label.setText("\n".join(f"\u2022 {text}" for text in warnings))
        self.warnings_dot.setVisible(bool(warnings))
        self.warnings_label.setVisible(bool(warnings))
        self.names_button.setVisible(bool(warnings))

    def show_state(self, ready):
        """Green and "Ready to run", or red and "Cannot run yet"."""
        text = "Ready to run" if ready else "Cannot run yet"
        if text != self.state_text:
            self.state_text = text
            self.state_dot.set_status("ok" if ready else "error", text)

    # ----- files -----

    def refresh_combo(self):
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem(NO_STIMULATION, NO_STIMULATION_KEY)
        for name in protocols.list_protocols(self.folder):
            self.combo.addItem(name, name)
        if self.no_stimulation:
            chosen = NO_STIMULATION_KEY
        else:
            if self.protocol_name == "":
                self.combo.addItem(NEW_PROTOCOL, "")  # a new protocol that is not saved yet
            chosen = self.protocol_name
        self.combo.setCurrentIndex(max(self.combo.findData(chosen), 0))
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
        if name == "" or (name == self.protocol_name and not self.no_stimulation):
            return  # the protocol already shown
        if name == NO_STIMULATION_KEY and self.no_stimulation:
            return
        if not self.may_drop_changes():
            self.refresh_combo()
            return
        if name == NO_STIMULATION_KEY:
            self.show_no_stimulation()
        else:
            self.open_protocol(name)
        self.refresh_combo()

    def show_no_stimulation(self):
        """Show "No stimulation": only the length of the recording can be set."""
        self.no_stimulation = True
        self.protocol_name = ""
        self.show_pages()
        self.set_modified(False)
        self.refresh_combo()

    def show_pages(self):
        """Show the controls of a protocol, or those of "No stimulation"."""
        self.left_stack.setCurrentIndex(0 if self.no_stimulation else 1)
        self.length_widget.setVisible(self.no_stimulation)
        self.trial_widget.setVisible(not self.no_stimulation)

    def best_length_unit(self):
        """Index of the largest unit that shows the length as a whole number."""
        for index in (2, 1):
            if self.no_stimulation_ms % LENGTH_UNITS[index][1] == 0:
                return index
        return 0

    def show_length(self, *_):
        """Show the length in the chosen unit. The length itself does not change."""
        unit_ms = self.length_unit.currentData()
        self.length_spin.blockSignals(True)
        self.length_spin.setDecimals(0 if unit_ms == 1 else 2)
        self.length_spin.setRange(20 / unit_ms, 86_400_000 / unit_ms)  # one frame to one day
        self.length_spin.setSingleStep(1000 if unit_ms == 1 else 1)
        self.length_spin.setValue(self.no_stimulation_ms / unit_ms)
        self.length_spin.blockSignals(False)

    def on_length_edited(self, value):
        self.no_stimulation_ms = float(round(value * self.length_unit.currentData()))
        self.refresh_checks()
        self.no_stimulation_length_changed.emit(self.no_stimulation_ms)

    def open_protocol(self, name):
        try:
            protocol = protocols.load_protocol(self.folder, name)
        except (OSError, ValueError) as error:
            QtWidgets.QMessageBox.warning(self, "Protocol", f"Could not read '{name}'.\n{error}")
            return False
        self.protocol_name = name
        self.no_stimulation = False
        self.show_pages()
        self.show_protocol(protocol)
        self.refresh_combo()
        return True

    def new_protocol(self):
        if not self.may_drop_changes():
            return
        self.protocol_name = ""
        self.no_stimulation = False
        self.show_pages()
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
        self.show_no_stimulation()
        self.protocols_changed.emit("")
