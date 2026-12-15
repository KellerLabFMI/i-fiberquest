"""Small dialog to edit the app settings: save folder, stackID file, fiber set folder,
default camera."""

from PyQt6 import QtWidgets

from zapmap.engine.camera import CAMERA_NAMES


class AppSettingsDialog(QtWidgets.QDialog):
    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.setWindowTitle("App settings")

        self.save_folder_edit = QtWidgets.QLineEdit(str(config.save_folder))
        self.stack_id_file_edit = QtWidgets.QLineEdit(str(config.stack_id_file))
        self.fiber_set_folder_edit = QtWidgets.QLineEdit(str(config.fiber_set_folder))
        # Paths cannot be typed; they are changed only with the Browse buttons.
        for edit in (self.save_folder_edit, self.stack_id_file_edit, self.fiber_set_folder_edit):
            edit.setReadOnly(True)
            edit.setToolTip(edit.text())
            edit.textChanged.connect(edit.setToolTip)
        self.camera_combo = QtWidgets.QComboBox()
        self.camera_combo.addItems(CAMERA_NAMES)
        self.camera_combo.setCurrentText(config.default_camera)

        browse_folder_button = QtWidgets.QPushButton("Browse")
        browse_folder_button.clicked.connect(self.browse_save_folder)
        browse_file_button = QtWidgets.QPushButton("Browse")
        browse_file_button.clicked.connect(self.browse_stack_id_file)

        folder_row = QtWidgets.QHBoxLayout()
        folder_row.addWidget(self.save_folder_edit)
        folder_row.addWidget(browse_folder_button)
        browse_sets_button = QtWidgets.QPushButton("Browse")
        browse_sets_button.clicked.connect(self.browse_fiber_set_folder)
        sets_row = QtWidgets.QHBoxLayout()
        sets_row.addWidget(self.fiber_set_folder_edit)
        sets_row.addWidget(browse_sets_button)
        file_row = QtWidgets.QHBoxLayout()
        file_row.addWidget(self.stack_id_file_edit)
        file_row.addWidget(browse_file_button)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        form = QtWidgets.QFormLayout(self)
        form.addRow("Save folder", folder_row)
        form.addRow("StackID file", file_row)
        form.addRow("Fiber set folder", sets_row)
        form.addRow("Default camera", self.camera_combo)
        form.addRow(buttons)
        self.setMinimumWidth(500)

    def browse_save_folder(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Save folder", self.save_folder_edit.text()
        )
        if folder:
            self.save_folder_edit.setText(folder)

    def browse_fiber_set_folder(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Fiber set folder", self.fiber_set_folder_edit.text()
        )
        if folder:
            self.fiber_set_folder_edit.setText(folder)

    def browse_stack_id_file(self):
        # The file may not exist yet, so use a save dialog without overwrite question.
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "StackID file",
            self.stack_id_file_edit.text(),
            options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite,
        )
        if path:
            self.stack_id_file_edit.setText(path)
