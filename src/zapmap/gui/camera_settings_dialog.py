"""Dialog with the camera settings form and Apply / Close buttons."""

from PyQt6 import QtWidgets

from zapmap.gui.settings_form import SettingsForm


class CameraSettingsDialog(QtWidgets.QDialog):
    def __init__(self, camera, apply_function, parent=None):
        """apply_function(changed_values) sends the changes to the camera.

        The main window gives this function, because acquisition has to be
        stopped and started again around the change.
        """
        super().__init__(parent)
        self.setWindowTitle(f"Camera settings ({camera.model})")
        self.camera = camera
        self.apply_function = apply_function

        self.form = SettingsForm()
        self.form.rebuild(camera.list_settings())

        apply_button = QtWidgets.QPushButton("Apply")
        close_button = QtWidgets.QPushButton("Close")
        apply_button.clicked.connect(self.apply)
        close_button.clicked.connect(self.close)
        button_row = QtWidgets.QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(apply_button)
        button_row.addWidget(close_button)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.form)
        layout.addLayout(button_row)
        self.setMinimumWidth(360)

    def apply(self):
        self.apply_function(self.form.changed_values())
        # Show what the camera really uses now.
        self.form.rebuild(self.camera.list_settings())
