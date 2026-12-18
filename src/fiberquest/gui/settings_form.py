"""Camera settings form.

The form is built only from the list that camera.list_settings() returns,
so a new camera needs no change here.
"""

from PyQt6 import QtWidgets


class SettingsForm(QtWidgets.QWidget):
    """One row per camera setting. The widget type follows the setting type."""

    def __init__(self):
        super().__init__()
        self.form_layout = QtWidgets.QFormLayout(self)
        self.form_layout.setContentsMargins(0, 0, 0, 0)
        # name -> (setting, widget), in the order the camera reports them
        self.rows = {}

    def rebuild(self, settings):
        """Throw away the old rows and make new ones from a list of Setting."""
        while self.form_layout.rowCount() > 0:
            self.form_layout.removeRow(0)
        self.rows = {}

        for setting in settings:
            if setting.hidden:
                continue  # fixed or computed; only written to the .pii
            widget = self.make_widget(setting)
            widget.setEnabled(not setting.read_only)
            self.form_layout.addRow(setting.label, widget)
            self.rows[setting.name] = (setting, widget)

    def make_widget(self, setting):
        unit_suffix = f" {setting.unit}" if setting.unit else ""

        if setting.type == "int":
            widget = QtWidgets.QSpinBox()
            # QSpinBox is limited to 32 bit integers.
            low = -(2**31) if setting.minimum is None else int(setting.minimum)
            high = 2**31 - 1 if setting.maximum is None else int(setting.maximum)
            widget.setRange(low, high)
            widget.setValue(int(setting.value))
            widget.setSuffix(unit_suffix)

        elif setting.type == "float":
            widget = QtWidgets.QDoubleSpinBox()
            widget.setDecimals(3)
            low = -1e9 if setting.minimum is None else float(setting.minimum)
            high = 1e9 if setting.maximum is None else float(setting.maximum)
            widget.setRange(low, high)
            widget.setValue(float(setting.value))
            widget.setSuffix(unit_suffix)

        elif setting.type == "choice":
            widget = QtWidgets.QComboBox()
            for choice in setting.choices:
                # Show the choice as text, keep the original value as item data.
                widget.addItem(f"{choice}{unit_suffix}", choice)
            if setting.value in setting.choices:
                widget.setCurrentIndex(setting.choices.index(setting.value))

        elif setting.type == "bool":
            widget = QtWidgets.QCheckBox()
            widget.setChecked(bool(setting.value))

        elif setting.type == "string":
            widget = QtWidgets.QLineEdit(str(setting.value))

        else:
            # Unknown type: show the value, but do not let the user edit it.
            widget = QtWidgets.QLabel(f"{setting.value}{unit_suffix}")

        return widget

    def read_widget(self, widget):
        if isinstance(widget, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)):
            return widget.value()
        if isinstance(widget, QtWidgets.QComboBox):
            return widget.currentData()
        if isinstance(widget, QtWidgets.QCheckBox):
            return widget.isChecked()
        if isinstance(widget, QtWidgets.QLineEdit):
            return widget.text().strip()
        return None

    def changed_values(self):
        """Return {name: new value} for the settings the user has changed."""
        changed = {}
        for name, (setting, widget) in self.rows.items():
            if setting.read_only:
                continue
            value = self.read_widget(widget)
            if value is None:
                continue
            if value != setting.value:
                changed[name] = value
        return changed
