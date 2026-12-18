"""Protocol mode: write, change and check stimulation protocols.

Left: the table of conditions and a plot of one possible timeline.
Right panel: the protocol in use (choose, new, duplicate, save, delete), the
settings shared by all trials, and the checks.

The view only edits protocol files (engine/protocol.py). It does not talk to
the camera, the board or the laser.
"""

import pyqtgraph as pg
from PyQt6 import QtCore, QtWidgets

from fiberquest.engine import protocol as protocols
from fiberquest.gui import theme

NEW_PROTOCOL = "(new protocol)"
COLUMNS = ["Fiber", "Power (mW)", "Stimulation (ms)"]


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

        # Conditions table
        self.table = QtWidgets.QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.horizontalHeader().setSectionResizeMode(
            QtWidgets.QHeaderView.ResizeMode.Stretch
        )
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.itemChanged.connect(self.on_edited)
        self.add_row_button = QtWidgets.QPushButton("Add condition")
        self.delete_row_button = QtWidgets.QPushButton("Delete condition")
        self.fill_button = QtWidgets.QPushButton("Fill combinations")
        self.names_button = QtWidgets.QPushButton("Use the fiber names of the set")
        self.names_button.setToolTip(
            "Write the names the fibers have now into the protocol, after checking that the "
            "numbers still mean the same fibers"
        )
        theme.set_button_icon(self.add_row_button, "plus")
        theme.set_button_icon(self.delete_row_button, "trash-2")
        self.add_row_button.clicked.connect(lambda: self.add_row())
        self.delete_row_button.clicked.connect(self.delete_selected_rows)
        self.fill_button.clicked.connect(self.fill_combinations)
        self.names_button.clicked.connect(self.use_current_names)
        table_buttons = QtWidgets.QHBoxLayout()
        table_buttons.addWidget(self.add_row_button)
        table_buttons.addWidget(self.delete_row_button)
        table_buttons.addWidget(self.fill_button)
        table_buttons.addStretch()
        table_buttons.addWidget(self.names_button)

        # Timeline: one bar per stimulation, at the height of its fiber number.
        self.timeline = pg.PlotWidget()
        self.timeline.setLabel("bottom", "Time (s)")
        self.timeline.setLabel("left", "Fiber")
        self.timeline.setTitle("One possible trial order")
        self.timeline.setMouseEnabled(x=True, y=False)
        self.timeline_bars = self.timeline.plot(
            [], [], connect="pairs", pen=pg.mkPen(theme.ACTIVE_THEME.laser, width=6)
        )
        self.timeline.setMinimumHeight(160)

        main = QtWidgets.QVBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.addWidget(self.table, stretch=2)
        main.addLayout(table_buttons)
        main.addWidget(self.timeline, stretch=1)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(main, stretch=1)
        layout.addWidget(self.build_right_panel())

        self.refresh_combo()
        self.show_protocol(protocols.Protocol())

    # ----- building -----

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

        # Protocol: the dropdown chooses a saved one; four small buttons next to it.
        self.combo = QtWidgets.QComboBox()
        self.combo.activated.connect(self.on_protocol_chosen)
        set_row = QtWidgets.QHBoxLayout()
        set_row.setSpacing(4)
        set_row.addWidget(self.combo, stretch=1)
        for attribute, icon_name, tooltip, function in (
            ("new_button", "plus", "New empty protocol", self.new_protocol),
            ("duplicate_button", "copy", "Save a copy under a new name", self.save_as),
            ("save_button", "save", "Save this protocol", self.save),
            ("delete_button", "trash-2", "Delete this protocol", self.delete),
        ):
            button = QtWidgets.QToolButton()
            button.setIcon(theme.icon(icon_name))
            button.setToolTip(tooltip)
            button.clicked.connect(function)
            setattr(self, attribute, button)
            set_row.addWidget(button)
        self.modified_label = QtWidgets.QLabel("Changed, not saved")
        self.modified_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        theme.set_style_flag(self.modified_label, "warning", True)
        protocol_box = QtWidgets.QGroupBox("Protocol")
        protocol_layout = QtWidgets.QVBoxLayout(protocol_box)
        protocol_layout.addLayout(set_row)
        protocol_layout.addWidget(self.modified_label)
        layout.addWidget(protocol_box)

        # Settings shared by all trials. All times in ms.
        self.baseline_before_spin = self.ms_spin("Recording before the first trial")
        self.baseline_after_spin = self.ms_spin("Recording after the last trial")
        self.blocks_spin = QtWidgets.QSpinBox()
        self.blocks_spin.setRange(1, 10000)
        self.blocks_spin.setToolTip("Every block holds each condition once, in shuffled order")
        self.blocks_spin.valueChanged.connect(self.on_edited)
        self.pre_spin = self.ms_spin("Time from the start of a trial to its stimulation")
        self.post_min_spin = self.ms_spin("Shortest time after the stimulation")
        self.post_max_spin = self.ms_spin(
            "Longest time after the stimulation. Each trial gets a random time between the two."
        )
        self.never_twice_check = QtWidgets.QCheckBox("Never the same fiber twice in a row")
        self.never_twice_check.toggled.connect(self.on_edited)
        trial_box = QtWidgets.QGroupBox("Trials")
        form = QtWidgets.QFormLayout(trial_box)
        form.addRow("Baseline before", self.baseline_before_spin)
        form.addRow("Baseline after", self.baseline_after_spin)
        form.addRow("Blocks", self.blocks_spin)
        form.addRow("Pre", self.pre_spin)
        form.addRow("Post, shortest", self.post_min_spin)
        form.addRow("Post, longest", self.post_max_spin)
        form.addRow(self.never_twice_check)
        layout.addWidget(trial_box)

        # Checks and length
        self.summary_label = QtWidgets.QLabel()
        self.summary_label.setWordWrap(True)
        self.checks_label = QtWidgets.QLabel()
        self.checks_label.setWordWrap(True)
        self.warnings_label = QtWidgets.QLabel()
        self.warnings_label.setWordWrap(True)
        theme.set_style_flag(self.warnings_label, "warning", True)
        check_box = QtWidgets.QGroupBox("Checks")
        check_layout = QtWidgets.QVBoxLayout(check_box)
        check_layout.addWidget(self.summary_label)
        check_layout.addWidget(self.checks_label)
        check_layout.addWidget(self.warnings_label)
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
            condition = protocols.Condition(number, self.fibers.get(number, ""), 1.0, 1000.0)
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
        self.table.setItem(row, 2, QtWidgets.QTableWidgetItem(f"{condition.stim_ms:g}"))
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

    def delete_selected_rows(self):
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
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

    def fill_combinations(self):
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Fill combinations")
        fiber_list = QtWidgets.QListWidget()
        for number, name in sorted(self.fibers.items()):
            item = QtWidgets.QListWidgetItem(self.fiber_text(number, name))
            item.setData(QtCore.Qt.ItemDataRole.UserRole, number)
            item.setCheckState(QtCore.Qt.CheckState.Checked)
            fiber_list.addItem(item)
        powers_edit = QtWidgets.QLineEdit("1, 5")
        stims_edit = QtWidgets.QLineEdit("1000")
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form = QtWidgets.QFormLayout(dialog)
        form.addRow("Fibers", fiber_list)
        form.addRow("Powers (mW)", powers_edit)
        form.addRow("Stimulation (ms)", stims_edit)
        form.addRow(QtWidgets.QLabel("One condition per combination. The table is replaced."))
        form.addRow(buttons)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        fibers = []
        for row in range(fiber_list.count()):
            item = fiber_list.item(row)
            if item.checkState() == QtCore.Qt.CheckState.Checked:
                number = item.data(QtCore.Qt.ItemDataRole.UserRole)
                fibers.append((number, self.fibers[number]))
        try:
            conditions = protocols.fill_combinations(
                fibers, parse_numbers(powers_edit.text()), parse_numbers(stims_edit.text())
            )
        except ValueError:
            QtWidgets.QMessageBox.warning(
                self, "Fill combinations", "Type numbers with commas between them, like 1, 5."
            )
            return
        self.set_conditions(conditions)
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
            conditions.append(protocols.Condition(fiber, name, number(row, 1), number(row, 2)))
        return protocols.Protocol(
            name=self.protocol_name,
            baseline_before_ms=self.baseline_before_spin.value(),
            baseline_after_ms=self.baseline_after_spin.value(),
            blocks=self.blocks_spin.value(),
            pre_ms=self.pre_spin.value(),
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

    # ----- checks and timeline -----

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
        self.summary_label.setText(
            f"{len(protocol.conditions)} conditions x {protocol.blocks} blocks = {trials} trials\n"
            f"About {seconds / 60:.1f} min ({seconds:.0f} s)"
        )
        self.checks_label.setText("\n".join(errors) if errors else "Ready to run.")
        theme.set_style_flag(self.checks_label, "error", bool(errors))
        self.warnings_label.setText("\n".join(warnings))
        self.warnings_label.setVisible(bool(warnings))
        self.names_button.setVisible(bool(warnings))
        self.save_button.setEnabled(self.modified or self.protocol_name == "")
        self.delete_button.setEnabled(self.protocol_name != "")

        x, y = [], []
        if not errors:
            try:
                schedule = protocols.make_schedule(protocol, seed=0)
            except ValueError:
                schedule = None
            if schedule is not None:
                frame_s = schedule.frame_ms / 1000
                for trial in schedule.trials:
                    x += [trial.stim_frame * frame_s, (trial.stim_frame + trial.stim_frames) * frame_s]
                    y += [trial.condition.fiber, trial.condition.fiber]
                self.timeline.setXRange(0, schedule.total_frames * frame_s)
        self.timeline_bars.setData(x, y)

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
