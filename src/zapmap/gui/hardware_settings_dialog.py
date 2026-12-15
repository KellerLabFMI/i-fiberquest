"""Dialog with the hardware settings: NI board, galvo mirrors, laser gate.

The rows are built from the list the engine reports (daq.list_hardware_settings).
"""

from PyQt6 import QtWidgets

from zapmap.engine.daq import list_hardware_settings
from zapmap.gui.settings_form import SettingsForm


class HardwareSettingsDialog(QtWidgets.QDialog):
    def __init__(self, hardware, parent=None):
        """hardware: the dictionary from the configuration (missing values get defaults)."""
        super().__init__(parent)
        self.setWindowTitle("Hardware settings")
        self.form = SettingsForm()
        self.form.rebuild(list_hardware_settings(hardware))

        note = QtWidgets.QLabel(
            "OK stops any waveform, switches the laser gate off and connects the board "
            "again with these settings. The limits are enforced for every output: "
            "Go to, waveforms and, later, protocols."
        )
        note.setWordWrap(True)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.form)
        layout.addWidget(note)
        layout.addWidget(buttons)
        self.setMinimumWidth(420)

    def changed_values(self):
        return self.form.changed_values()
