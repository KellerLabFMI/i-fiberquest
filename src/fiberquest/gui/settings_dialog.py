"""The one settings window, with one tab per subject.

Tabs: General (folders), Camera, Galvos and board, Opto laser, Fiber scan, and
one tab per online analysis panel. Which camera and which board are used is
not here: that is chosen in the Hardware group of the left panel.

The window only collects what was changed. The main window applies it
(apply_function), because acquisition has to be stopped around some changes.
"""

from PyQt6 import QtWidgets

from fiberquest.engine.daq import list_hardware_settings
from fiberquest.engine.recipe import (
    CAMERA_SETTINGS_OF_THE_RECIPE,
    budget_text,
    list_recipe_settings,
    recipe_from_values,
)
from fiberquest.gui.settings_form import SettingsForm

# Tabs with board settings: (group in daq.list_hardware_settings, tab title, note).
HARDWARE_TABS = [
    (
        "galvos",
        "Galvos and board",
        "The limits are enforced for every mirror movement. Changing these settings "
        "switches the laser gate off, parks the mirrors and connects the board again.",
    ),
    (
        "laser",
        "Opto laser",
        "The gate line is a digital output of the NI board, for example port0/line0. "
        "Leave it empty if the laser is not connected. The COM port is the one of the "
        "OBIS USB cable (Device Manager > Ports); close OBIS Connection, which would hold it. "
        "The max power setting can only be changed in config/fiberquest.yaml, while FiberQuest is closed. "
        "Changing the port connects the laser again with the emission off.",
    ),
    (
        "scan",
        "Fiber scan",
        "The fiber scan steps the mirrors over a square around the centre, from "
        "centre - half width to centre + half width. It needs about "
        "(frames skipped + 1) camera frames per grid point.",
    ),
]


def make_page(form, note=""):
    """A tab page: the form at the top, a note under it."""
    page = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(page)
    layout.addWidget(form)
    if note:
        label = QtWidgets.QLabel(note)
        label.setWordWrap(True)
        label.setObjectName("dimLabel")
        layout.addWidget(label)
    layout.addStretch()
    return page


class SettingsDialog(QtWidgets.QDialog):
    def __init__(self, config, camera, analysis_widgets, apply_function, parent=None):
        """apply_function(changes) applies what was changed. changes has the keys
        "general", "camera", "recipe", "hardware" and "online_analysis"; each holds only
        the values that are different now (see changes())."""
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.config = config
        self.camera = camera
        self.analysis_widgets = analysis_widgets
        self.apply_function = apply_function

        self.tabs = QtWidgets.QTabWidget()
        self.tabs.addTab(self.build_general_page(), "General")
        self.camera_form = SettingsForm()
        self.tabs.addTab(make_page(self.camera_form), "Camera")
        self.recipe_form = SettingsForm()
        self.recipe_budget_label = QtWidgets.QLabel()
        self.recipe_budget_label.setWordWrap(True)
        recipe_page = make_page(
            self.recipe_form,
            "How every experiment is recorded. Set it once on the rig and leave it, so that "
            "recordings stay comparable. Live uses the same region and exposure. Each frame "
            "holds the exposure, the readout, one laser pulse and the margin.",
        )
        recipe_page.layout().insertWidget(recipe_page.layout().count() - 1, self.recipe_budget_label)
        self.tabs.addTab(recipe_page, "Experiment acquisition")
        self.hardware_forms = []
        for group, title, note in HARDWARE_TABS:
            form = SettingsForm()
            self.hardware_forms.append((group, form))
            self.tabs.addTab(make_page(form, note), title)
        self.analysis_forms = []
        for widget in analysis_widgets:
            form = SettingsForm()
            self.analysis_forms.append(form)
            note = "Changing these settings clears the trials collected so far."
            self.tabs.addTab(make_page(form, note), widget.title)
        self.fill()

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Apply
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Apply).clicked.connect(self.apply)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.tabs)
        layout.addWidget(buttons)
        self.setMinimumWidth(760)

    # ----- building -----

    def build_general_page(self):
        # Paths cannot be typed; they are changed only with the Browse buttons.
        self.path_edits = {}
        form = QtWidgets.QFormLayout()
        for name, label, is_folder in (
            ("save_folder", "Save folder", True),
            ("stack_id_file", "StackID file", False),
            ("fiber_set_folder", "Fiber set folder", True),
            ("protocol_folder", "Protocol folder", True),
        ):
            edit = QtWidgets.QLineEdit()
            edit.setReadOnly(True)
            edit.textChanged.connect(edit.setToolTip)
            browse_button = QtWidgets.QPushButton("Browse")
            # The default values keep the name, label and kind of this turn of the loop.
            browse_button.clicked.connect(
                lambda checked, name=name, label=label, is_folder=is_folder: self.browse(
                    name, label, is_folder
                )
            )
            row = QtWidgets.QHBoxLayout()
            row.addWidget(edit)
            row.addWidget(browse_button)
            form.addRow(label, row)
            self.path_edits[name] = edit
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.addLayout(form)
        layout.addStretch()
        return page

    def browse(self, name, label, is_folder):
        edit = self.path_edits[name]
        if is_folder:
            path = QtWidgets.QFileDialog.getExistingDirectory(self, label, edit.text())
        else:
            # The file may not exist yet, so use a save dialog without overwrite question.
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, label, edit.text(),
                options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite,
            )
        if path:
            edit.setText(path)

    def fill(self):
        """Show the values as they are now in every tab."""
        for name, edit in self.path_edits.items():
            edit.setText(str(getattr(self.config, name)))
        # Exposure, frame rate and region belong to the experiment recipe.
        self.camera_form.rebuild(
            [
                setting
                for setting in self.camera.list_settings()
                if setting.name not in CAMERA_SETTINGS_OF_THE_RECIPE
            ]
        )
        recipe = recipe_from_values(self.config.experiment_recipe)
        self.recipe_form.rebuild(list_recipe_settings(recipe))
        self.recipe_budget_label.setText(budget_text(recipe))
        for group, form in self.hardware_forms:
            settings = list_hardware_settings(self.config.hardware, group)
            # Which board is used is chosen in the left panel, not here.
            form.rebuild([setting for setting in settings if setting.name != "board"])
        for widget, form in zip(self.analysis_widgets, self.analysis_forms):
            form.rebuild(widget.list_settings())

    # ----- result -----

    def changes(self):
        """What is different from the current settings, per subject."""
        general = {
            name: edit.text()
            for name, edit in self.path_edits.items()
            if edit.text() != str(getattr(self.config, name))
        }
        hardware = {}
        for group, form in self.hardware_forms:
            hardware.update(form.changed_values())
        online_analysis = {}
        for widget, form in zip(self.analysis_widgets, self.analysis_forms):
            values = form.changed_values()
            if values:
                online_analysis[widget.settings_name] = values
        return {
            "general": general,
            "camera": self.camera_form.changed_values(),
            "recipe": self.recipe_form.changed_values(),
            "hardware": hardware,
            "online_analysis": online_analysis,
        }

    def apply(self):
        """Apply the changes and show what is really used now (the camera may adjust values)."""
        self.apply_function(self.changes())
        self.fill()

    def accept(self):
        self.apply_function(self.changes())
        super().accept()
