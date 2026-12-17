"""Dialog with one group of hardware settings: "galvos" (NI board and galvo
mirrors), "laser" (opto laser) or "scan" (fiber scan).

The rows are built from the list the engine reports (daq.list_hardware_settings).
"""

from PyQt6 import QtWidgets

from zapmap.engine.daq import list_hardware_settings
from zapmap.gui.settings_form import SettingsForm


class HardwareSettingsDialog(QtWidgets.QDialog):
    def __init__(self, hardware, group, title, parent=None):
        """hardware: the dictionary from the configuration (missing values get defaults).
        group: "galvos" or "laser"."""
        super().__init__(parent)
        self.setWindowTitle(title)
        self.form = SettingsForm()
        self.form.rebuild(list_hardware_settings(hardware, group))

        text = (
            "OK stops any waveform, switches the laser gate off and connects the board "
            "again with these settings."
        )
        if group == "galvos":
            text += (
                " The limits are enforced for every output: Go to, waveforms and, "
                "later, protocols."
            )
        elif group == "scan":
            text = (
                "The fiber scan steps the mirrors over a square around the centre, "
                "from centre - half width to centre + half width. It needs about "
                "(frames skipped + 1) camera frames per grid point. OK also stops any "
                "waveform and switches the laser gate off."
            )
        else:
            text += (
                " The gate line is a digital output of the NI board, for example "
                "port1/line0. Leave it empty if the laser is not connected."
            )
        note = QtWidgets.QLabel(text)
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
