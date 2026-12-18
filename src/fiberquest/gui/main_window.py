"""Main window.

Left panel (always there): Acquisition (Live and Experiment, which turn into
Stop while they run, and the experiment length), Laser (gate, Park, and with a
USB link the emission and the power), Hardware, and the status at the bottom.
Right of it: Image mode, Scan mode, Protocol mode or Trace mode, each with its own right panel.
There is no menu bar. The camera, the board and the laser are chosen in the Hardware group
of the left panel; all other settings are behind its Settings button.

The window only shows what the engine reports and sends commands to it.
"""

from datetime import datetime, timedelta

from PyQt6 import QtCore, QtWidgets

from fiberquest.engine import fiber_sets
from fiberquest.engine import protocol as protocols
from fiberquest.engine.calibration import result_for_pii
from fiberquest.engine.camera import CAMERA_NAMES
from fiberquest.engine.config import save_config
from fiberquest.engine.daq import BOARD_NAMES, hardware_values
from fiberquest.engine.engine_process import EngineProcess, emergency_laser_off
from fiberquest.engine.laser import LASER_NAMES
from fiberquest.engine.recipe import camera_values, recipe_from_values, recipe_to_values
from fiberquest.gui import theme
from fiberquest.gui.image_view import ImageView
from fiberquest.gui.path_label import PathLabel
from fiberquest.gui.protocol_view import ProtocolView
from fiberquest.gui.scan_view import ScanView
from fiberquest.gui.settings_dialog import SettingsDialog
from fiberquest.gui.trace_view import TraceView

POLL_INTERVAL_MS = 30
# The board (mirrors, laser gate) is asked for its state every this many polls.
BOARD_POLL_EVERY = 4
# Program the acquisition process shows if this window disappears during an experiment.
RESCUE_WINDOW_MODULE = "fiberquest.gui.rescue_window"

# Names shown in the Hardware group. One not listed here is shown by its engine name.
CAMERA_LABELS = {"simulated": "Simulated", "prime95b": "Prime 95B"}
BOARD_CHOICE_LABELS = {"simulated": "Simulated", "ni": "NI board"}
LASER_CHOICE_LABELS = {"none": "Gate only (no USB)", "simulated": "Simulated", "obis": "OBIS (USB)"}
# Holding a power preset button this long saves the current power in it.
PRESET_HOLD_MS = 1000
# How long a preset button reads "Saved" after its power was saved.
PRESET_NOTE_MS = 1500
# The power slider has this many steps between the lowest and the highest power.
POWER_SLIDER_STEPS = 200
# Hardware settings that belong to the laser's USB link. A change of one of
# these connects the laser again; a change of any other connects the board again.
LASER_USB_SETTINGS = ("laser", "laser_port", "laser_max_power_mw")


NO_STIMULATION = "No stimulation"

class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, config, engine, camera_name):
        """engine: an EngineProcess. The camera and the saving run in that process."""
        super().__init__()
        self.setWindowTitle("FiberQuest")
        self.config = config
        self.engine = engine
        self.camera = engine.camera
        self.camera_name = camera_name
        self.recorder = engine.recorder
        self.board = engine.board
        self.laser = engine.laser
        self.fiber_scan = engine.fiber_scan
        self.protocol_run = engine.protocol_run
        self.board_status = None
        self.laser_status = None
        self.engine_loss_handled = False  # the laser was switched off after the process died
        self.power_spin_filled = False  # the power box shows the laser's setting once after connecting
        self.poll_count = 0
        self.last_frame = None
        self.is_recording = False
        self.experiment_running = False  # an experiment we started and have not tidied up
        self.protocol_running = False  # the experiment that runs has a protocol
        # The ROIs were unlocked after the fiber scan: its laser aim may be wrong now.
        self.scan_out_of_date = False
        self.planned_frames = None  # length of the current or last experiment

        self.image_view = ImageView(config.fiber_set_folder)
        self.trace_view = TraceView()
        self.scan_view = ScanView(self.board, self.fiber_scan)
        self.protocol_view = ProtocolView(
            config.protocol_folder, self.max_laser_power_mw(), config.no_stimulation_ms
        )
        self.protocol_view.no_stimulation_length_changed.connect(self.on_no_stimulation_length)
        self.experiment_end = None  # when the experiment that runs will end
        self.expected_frames = 0  # length of the experiment chosen in the left panel
        self.image_view.rois_changed.connect(self.on_rois_changed)
        self.scan_view.scan_finished.connect(self.on_scan_finished)
        self.image_view.scan_lock_released.connect(self.on_scan_lock_released)
        self.protocol_view.protocols_changed.connect(self.refresh_protocol_combo)
        # A color picked in trace mode goes to the image view, which owns the ROIs.
        self.trace_view.roi_color_picked.connect(self.image_view.set_roi_color)
        self.image_view.roi_colors_changed.connect(self.on_roi_colors_changed)

        spacing = theme.ACTIVE_THEME.spacing_px
        central = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(central)
        layout.setContentsMargins(spacing, spacing, spacing, spacing)
        layout.setSpacing(spacing)
        layout.addWidget(self.build_left_panel())
        layout.addWidget(self.build_mode_area(), stretch=1)
        self.setCentralWidget(central)
        self.resize(1500, 850)
        for widget in self.trace_view.bottom_widgets:
            saved = self.config.online_analysis.get(widget.settings_name, {})
            widget.apply_settings(saved)
            widget.set_on(saved.get("on", True))
            # name=... keeps the name of this turn of the loop.
            widget.on_changed.connect(
                lambda on, name=widget.settings_name: self.save_online_analysis(name, {"on": on})
            )
        self.update_camera_offset()
        self.apply_recipe()
        self.refresh_protocol_combo()

        # Show the fiber set used last, so a shift of the fibers is seen at once.
        if config.fiber_set in fiber_sets.list_fiber_sets(config.fiber_set_folder):
            self.image_view.open_fiber_set(config.fiber_set)
        self.image_view.fiber_set_changed.connect(self.on_fiber_set_changed)

        self.image_view.set_saturation_level(self.camera.max_value)
        self.update_duration_label()
        self.update_status()

        self.update_board_status()
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.poll_engine)
        self.timer.start(POLL_INTERVAL_MS)

    # ----- building the window -----

    def build_left_panel(self):
        # Acquisition: Live and Experiment. Each button starts its mode and then
        # reads "Stop"; while one runs the other is disabled (see update_status).
        self.live_button = QtWidgets.QPushButton("Live")
        self.live_button.setObjectName("liveButton")
        self.experiment_button = QtWidgets.QPushButton("Experiment")
        self.experiment_button.setObjectName("experimentButton")
        for button in (self.live_button, self.experiment_button):
            button.setIconSize(QtCore.QSize(18, 18))
        self.live_button.setToolTip("Show the camera without saving")
        self.experiment_button.setToolTip("Save a recording of the length below")
        self.live_button.clicked.connect(self.toggle_live)
        # Live only: look at the whole sensor, for alignment.
        self.full_frame_button = QtWidgets.QCheckBox("Full frame")
        self.full_frame_button.setToolTip(
            "Live only: show the whole sensor, to align the fibers. "
            "The dashed rectangle is the region an experiment records."
        )
        self.full_frame_button.clicked.connect(self.toggle_full_frame)
        self.experiment_button.clicked.connect(self.toggle_experiment)
        self.button_looks = {}  # button -> what it shows now, to redraw only on a change

        # What the experiment does: only record, or run a saved protocol.
        self.protocol_combo = QtWidgets.QComboBox()
        self.protocol_combo.setToolTip(
            "The stimulation protocol of the experiment. Protocols are written in the Protocol view."
        )
        self.protocol_combo.activated.connect(self.on_protocol_chosen)
        self.trial_label = QtWidgets.QLabel()
        self.trial_label.setWordWrap(True)
        self.trial_label.setVisible(False)

        # How long the chosen experiment is and at what time it ends.
        self.duration_label = QtWidgets.QLabel()
        self.duration_label.setToolTip(
            "Length of the experiment and the time of day it ends. The length of "
            "'No stimulation' is set in Experiment setup."
        )
        # A line between the Live part and the Experiment part.
        divider = QtWidgets.QFrame()
        divider.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        divider.setObjectName("divider")

        acquisition_box = QtWidgets.QGroupBox("Acquisition")
        acquisition_layout = QtWidgets.QVBoxLayout(acquisition_box)
        live_row = QtWidgets.QHBoxLayout()
        live_row.addWidget(self.live_button, stretch=1)
        live_row.addWidget(self.full_frame_button)
        acquisition_layout.addLayout(live_row)
        acquisition_layout.addWidget(divider)
        acquisition_layout.addWidget(self.protocol_combo)
        acquisition_layout.addWidget(self.experiment_button)
        acquisition_layout.addWidget(self.duration_label)
        # How every experiment is recorded (Settings > Experiment acquisition).
        self.recipe_label = QtWidgets.QLabel()
        self.recipe_label.setObjectName("dimLabel")
        self.recipe_label.setToolTip(
            "The experiment recipe: frame rate, exposure, rows x columns. "
            "Change it in Settings > Experiment acquisition."
        )
        acquisition_layout.addWidget(self.recipe_label)
        acquisition_layout.addWidget(self.trial_label)

        # Laser: emission, gate and park on one row, always in reach. Emission
        # and Gate say their state in words and are blue while on.
        self.laser_button = QtWidgets.QPushButton()
        self.laser_button.setObjectName("laserButton")
        self.laser_button.setCheckable(True)
        self.laser_button.setMinimumHeight(46)
        self.laser_button.setToolTip("Open or close the laser gate (the line of the DAQ board)")
        self.laser_button.clicked.connect(self.toggle_laser)
        self.park_button = QtWidgets.QPushButton("Park")
        self.park_button.setMinimumHeight(46)
        self.park_button.setToolTip("Stop any scan and send the mirrors to the park position")
        self.park_button.clicked.connect(self.park_mirrors)
        # Over USB: emission on/off and the power setting.
        self.emission_button = QtWidgets.QPushButton()
        self.emission_button.setObjectName("emissionButton")
        self.emission_button.setCheckable(True)
        self.emission_button.setMinimumHeight(46)
        self.emission_button.setToolTip(
            "Switch the laser emission on or off over USB. Light comes out only while the gate is open."
        )
        self.emission_button.clicked.connect(self.toggle_emission)
        # Power: a slider and a number box that show the same value. The power
        # is sent when the slider is let go or the number is confirmed.
        self.power_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.power_slider.setRange(0, POWER_SLIDER_STEPS)
        self.power_slider.valueChanged.connect(self.on_power_slider_moved)
        self.power_slider.sliderReleased.connect(self.set_laser_power)
        self.power_spin = QtWidgets.QDoubleSpinBox()
        self.power_spin.setDecimals(2)
        self.power_spin.setSingleStep(0.05)
        self.power_spin.setSuffix(" mW")
        self.power_spin.setKeyboardTracking(False)  # typing "2.5" does not send 2 first
        self.power_spin.valueChanged.connect(self.on_power_spin_changed)
        for widget in (self.power_slider, self.power_spin):
            widget.setToolTip(
                "Laser power setting (not the power at the fiber tip). Not allowed while the gate is open."
            )
        # Four presets. A click sets that power; holding a button saves the
        # current power in it, like the station buttons of a car radio.
        self.preset_buttons = []
        self.preset_saved = False  # the button being held has just saved; its click is not a "set"
        self.held_preset = None
        self.preset_hold_timer = QtCore.QTimer(self)
        self.preset_hold_timer.setSingleShot(True)
        self.preset_hold_timer.setInterval(PRESET_HOLD_MS)
        self.preset_hold_timer.timeout.connect(self.save_held_preset)
        self.preset_note_timer = QtCore.QTimer(self)
        self.preset_note_timer.setSingleShot(True)
        self.preset_note_timer.setInterval(PRESET_NOTE_MS)
        self.preset_note_timer.timeout.connect(self.show_preset_values)
        for index in range(len(self.config.laser_power_presets_mw)):
            button = QtWidgets.QPushButton()
            button.setCheckable(True)  # shown as chosen while the laser is set to this power
            # index=... keeps the number of this turn of the loop.
            button.pressed.connect(lambda index=index: self.on_preset_pressed(index))
            button.released.connect(self.preset_hold_timer.stop)
            button.clicked.connect(lambda _checked, index=index: self.on_preset_clicked(index))
            self.preset_buttons.append(button)
        self.show_preset_values()
        self.laser_note = QtWidgets.QLabel()
        self.laser_note.setObjectName("dimLabel")
        self.laser_note.setWordWrap(True)
        # Hardware: is each device connected? Visible in every mode.
        # A dot per device (green: connected), and right of it the device to use.
        self.camera_dot = QtWidgets.QLabel()
        self.board_dot = QtWidgets.QLabel()
        self.obis_dot = QtWidgets.QLabel()
        self.camera_combo = QtWidgets.QComboBox()
        for name in CAMERA_NAMES:
            self.camera_combo.addItem(CAMERA_LABELS.get(name, name), name)
        self.camera_combo.setCurrentIndex(self.camera_combo.findData(self.camera_name))
        self.camera_combo.activated.connect(self.choose_camera)
        self.board_combo = QtWidgets.QComboBox()
        for name in BOARD_NAMES:
            self.board_combo.addItem(BOARD_CHOICE_LABELS.get(name, name), name)
        self.board_combo.setCurrentIndex(
            self.board_combo.findData(hardware_values(self.config.hardware)["board"])
        )
        self.board_combo.activated.connect(self.choose_board)
        self.laser_combo = QtWidgets.QComboBox()
        for name in LASER_NAMES:
            self.laser_combo.addItem(LASER_CHOICE_LABELS.get(name, name), name)
        self.laser_combo.setCurrentIndex(
            self.laser_combo.findData(hardware_values(self.config.hardware)["laser"])
        )
        self.laser_combo.activated.connect(self.choose_laser)
        self.hardware_note = QtWidgets.QLabel()  # why a device is not connected
        self.hardware_note.setWordWrap(True)
        theme.set_style_flag(self.hardware_note, "error", True)
        self.settings_button = QtWidgets.QPushButton("Settings")
        theme.set_button_icon(self.settings_button, "settings")
        self.settings_button.setToolTip("Folders, camera, galvos and board, laser, fiber scan, online analysis")
        self.settings_button.clicked.connect(self.edit_settings)

        hardware_box = QtWidgets.QGroupBox("Hardware")
        hardware_grid = QtWidgets.QGridLayout(hardware_box)
        for row, (label, dot, widget) in enumerate(
            (
                ("Camera", self.camera_dot, self.camera_combo),
                ("DAQ", self.board_dot, self.board_combo),
                ("OBIS", self.obis_dot, self.laser_combo),
            )
        ):
            hardware_grid.addWidget(QtWidgets.QLabel(label), row, 0)
            hardware_grid.addWidget(dot, row, 1)
            hardware_grid.addWidget(widget, row, 2)
        hardware_grid.addWidget(self.hardware_note, 3, 0, 1, 3)
        hardware_grid.addWidget(self.settings_button, 4, 0, 1, 3)
        hardware_grid.setColumnStretch(2, 1)

        laser_box = QtWidgets.QGroupBox("Laser")
        button_row = QtWidgets.QHBoxLayout()
        for button in (self.emission_button, self.laser_button, self.park_button):
            button_row.addWidget(button, stretch=1)
        power_row = QtWidgets.QHBoxLayout()
        power_row.addWidget(self.power_slider, stretch=1)
        power_row.addWidget(self.power_spin)
        preset_row = QtWidgets.QHBoxLayout()
        for button in self.preset_buttons:
            preset_row.addWidget(button, stretch=1)
        laser_layout = QtWidgets.QVBoxLayout(laser_box)
        laser_layout.addLayout(button_row)
        laser_layout.addLayout(power_row)
        laser_layout.addLayout(preset_row)
        laser_layout.addWidget(self.laser_note)

        # Status
        self.state_label = QtWidgets.QLabel()
        self.state_label.setObjectName("stateLabel")
        self.state_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.stack_name_label = QtWidgets.QLabel()
        self.stack_name_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        # Small button right of the stack name: copies the stackID number.
        self.copy_stack_id_button = QtWidgets.QToolButton()
        theme.set_button_icon(self.copy_stack_id_button, "copy")
        self.copy_stack_id_button.setAutoRaise(True)
        self.copy_stack_id_button.setToolTip("Copy the stackID number to the clipboard")
        self.copy_stack_id_button.clicked.connect(self.copy_stack_id)
        stack_row = QtWidgets.QHBoxLayout()
        stack_row.setContentsMargins(0, 0, 0, 0)
        stack_row.addWidget(self.stack_name_label)
        stack_row.addWidget(self.copy_stack_id_button)
        stack_row.addStretch()
        self.frames_saved_label = QtWidgets.QLabel()
        self.frames_dropped_label = QtWidgets.QLabel()
        self.frame_rate_label = QtWidgets.QLabel()
        self.disk_free_label = QtWidgets.QLabel()
        # Display only: the save folder is changed in Settings > General.
        self.save_folder_label = PathLabel()
        self.error_label = QtWidgets.QLabel()
        self.error_label.setWordWrap(True)
        theme.set_style_flag(self.error_label, "error", True)

        status_box = QtWidgets.QGroupBox("Status")
        status_form = QtWidgets.QFormLayout(status_box)
        status_form.addRow(self.state_label)
        status_form.addRow("Stack", stack_row)
        status_form.addRow("Frames saved", self.frames_saved_label)
        status_form.addRow("Dropped frames", self.frames_dropped_label)
        status_form.addRow("Frame rate", self.frame_rate_label)
        status_form.addRow("Free disk space", self.disk_free_label)
        status_form.addRow("Save folder", self.save_folder_label)
        status_form.addRow(self.error_label)

        panel, layout = theme.make_side_panel()
        layout.addWidget(acquisition_box)
        layout.addWidget(laser_box)
        layout.addWidget(hardware_box)
        layout.addStretch()
        layout.addWidget(status_box)
        return panel

    def build_mode_area(self):
        """Image / Scan / Experiment setup / Traces switch on top, the chosen view underneath."""
        self.image_mode_button = QtWidgets.QPushButton("Image")
        self.scan_mode_button = QtWidgets.QPushButton("Scan")
        self.protocol_mode_button = QtWidgets.QPushButton("Experiment setup")
        self.trace_mode_button = QtWidgets.QPushButton("Traces")
        theme.set_button_icon(self.image_mode_button, "image")
        theme.set_button_icon(self.scan_mode_button, "crosshair")
        theme.set_button_icon(self.protocol_mode_button, "zap")
        theme.set_button_icon(self.trace_mode_button, "activity")
        self.mode_buttons = QtWidgets.QButtonGroup(self)  # only one can be checked
        mode_buttons = [
            self.image_mode_button,
            self.scan_mode_button,
            self.protocol_mode_button,
            self.trace_mode_button,
        ]
        for index, button in enumerate(mode_buttons):
            button.setCheckable(True)
            button.setMinimumWidth(120)
            self.mode_buttons.addButton(button, index)
        self.protocol_mode_button.setMinimumWidth(190)  # the longest name, bold while chosen
        self.image_mode_button.setChecked(True)

        self.mode_stack = QtWidgets.QStackedWidget()
        self.mode_stack.addWidget(self.image_view)
        self.mode_stack.addWidget(self.scan_view)
        self.mode_stack.addWidget(self.protocol_view)
        self.mode_stack.addWidget(self.trace_view)
        self.mode_buttons.idClicked.connect(self.mode_stack.setCurrentIndex)
        # The "no ROIs" notice in trace mode has a button that leads to image mode.
        self.trace_view.image_mode_requested.connect(self.image_mode_button.click)

        switch_row = QtWidgets.QHBoxLayout()
        for button in mode_buttons:
            switch_row.addWidget(button)
        switch_row.addStretch()

        area = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(area)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.ACTIVE_THEME.spacing_px)
        layout.addLayout(switch_row)
        layout.addWidget(self.mode_stack)
        return area

    # ----- camera -----

    def choose_camera(self, index):
        """The Camera dropdown in the Hardware group. The choice is also used at the next start."""
        new_name = self.camera_combo.itemData(index)
        if new_name == self.camera_name:
            return

        # The new process needs the laser's COM port: release it first (emission off).
        hardware = hardware_values(self.config.hardware)
        if self.engine.is_alive():
            self.recorder.stop()
            self.release_laser_port(hardware)
        try:
            new_engine = EngineProcess(new_name, self.config, RESCUE_WINDOW_MODULE)
        except Exception as error:
            # For example the camera driver is not installed. Keep the old camera.
            QtWidgets.QMessageBox.warning(self, "Camera", str(error))
            self.camera_combo.setCurrentIndex(self.camera_combo.findData(self.camera_name))
            if self.engine.is_alive():
                self.connect_laser()
                self.update_status()
            return

        self.engine.close()  # also closes the old camera
        self.engine = new_engine
        self.camera = new_engine.camera
        self.camera_name = new_name
        self.config.default_camera = new_name
        self.save_settings()
        self.recorder = new_engine.recorder
        self.board = new_engine.board
        self.laser = new_engine.laser
        self.fiber_scan = new_engine.fiber_scan
        self.engine_loss_handled = False
        self.power_spin_filled = False
        self.set_engine_controls_enabled(True)
        self.scan_view.set_engine(self.board, self.fiber_scan)
        self.protocol_run = new_engine.protocol_run
        self.last_frame = None
        self.apply_recipe()
        self.image_view.set_saturation_level(self.camera.max_value)
        self.update_camera_offset()
        self.update_duration_label()
        self.on_rois_changed()
        self.update_status()

    def apply_camera_settings(self, changed_values):
        """Stop acquisition, change the settings, start live view again if it was on."""
        was_running = self.recorder.status()["running"]
        if was_running:
            self.recorder.stop()

        region_before = self.camera_region()
        for name, value in changed_values.items():
            try:
                self.camera.set_setting(name, value)
            except ValueError as error:
                QtWidgets.QMessageBox.warning(self, "Camera settings", str(error))
                break
        self.keep_rois_on_the_fibers(region_before, self.camera_region())
        self.image_view.set_region(self.camera_region())

        self.image_view.set_saturation_level(self.camera.max_value)
        self.update_camera_offset()
        self.update_duration_label()
        if was_running:
            self.start_live()

    def apply_recipe(self):
        """Send the experiment recipe to the camera: exposure, frame rate and region.

        Live and experiments use the same values, so Live shows what will be recorded.
        """
        self.recipe = recipe_from_values(self.config.experiment_recipe)
        values = camera_values(self.recipe)
        full_frame = self.full_frame_button.isChecked()
        if full_frame:
            # The whole sensor: the largest region the camera offers.
            limits = {s.name: s.maximum for s in self.camera.list_settings()}
            values["roi_width"] = limits["roi_width"]
            values["roi_height"] = limits["roi_height"]
        self.recipe_label.setText(self.recipe.summary())
        read_only = {s.name for s in self.camera.list_settings() if s.read_only}
        changed = {
            name: value
            for name, value in values.items()
            if name not in read_only and self.camera.get_setting(name) != value
        }
        if changed:
            self.apply_camera_settings(changed)
        self.image_view.set_region(self.camera_region())
        self.show_recorded_region()
        self.on_protocol_chosen()  # the length in frames follows the frame rate

    def show_recorded_region(self):
        """In full frame, mark the region of the recipe on the image."""
        if not self.full_frame_button.isChecked():
            self.image_view.show_recorded_region(None)
            return
        binning = self.camera.get_setting("binning")
        width = self.camera.get_setting("roi_width")
        height = self.camera.get_setting("roi_height")
        # The camera region is always cut from the middle of the sensor.
        self.image_view.show_recorded_region(
            (
                (width - self.recipe.columns) / 2 / binning,
                (height - self.recipe.rows) / 2 / binning,
                self.recipe.columns / binning,
                self.recipe.rows / binning,
            )
        )

    def toggle_full_frame(self, on):
        """Live with the whole sensor, or back to the region of the recipe."""
        if self.is_recording:
            self.full_frame_button.setChecked(False)
            return
        self.apply_recipe()

    def leave_full_frame(self):
        """An experiment always records the region of the recipe."""
        if self.full_frame_button.isChecked():
            self.full_frame_button.setChecked(False)
            self.apply_recipe()

    def rois_fit_the_recording(self):
        """True if every ROI is inside the recorded image. Says which one is not."""
        outside = self.image_view.rois_outside(
            self.camera.get_setting("roi_width") // self.camera.get_setting("binning"),
            self.camera.get_setting("roi_height") // self.camera.get_setting("binning"),
        )
        if outside:
            QtWidgets.QMessageBox.warning(
                self, "Experiment",
                "Not started. These ROIs are not fully inside the recorded region: "
                + ", ".join(outside) + ".",
            )
        return not outside

    def on_scan_finished(self):
        """The laser aim of each fiber belongs to the ROIs of the scan: lock them."""
        self.scan_out_of_date = False
        self.image_view.set_scan_locked(True)

    def on_scan_lock_released(self):
        self.scan_out_of_date = True

    def camera_region(self):
        """Corner of the camera ROI on the sensor and the binning: (x, y, binning)."""
        return (
            self.camera.get_setting("roi_x"),
            self.camera.get_setting("roi_y"),
            self.camera.get_setting("binning"),
        )

    def keep_rois_on_the_fibers(self, before, after):
        """Move the fiber ROIs so they stay on the same place of the sensor.

        ROI positions are in pixels of the image. When the camera ROI or the
        binning changes, the same fiber is at another pixel of the image.
        """
        if before == after:
            return
        old_x, old_y, old_binning = before
        new_x, new_y, new_binning = after
        rois = self.image_view.get_rois()
        for roi in rois:
            roi.x = (old_x + roi.x * old_binning - new_x) / new_binning
            roi.y = (old_y + roi.y * old_binning - new_y) / new_binning
            roi.radius = roi.radius * old_binning / new_binning
        self.image_view.move_rois(rois)

    # ----- settings -----

    def edit_settings(self):
        """The one settings window. Its changes come back through apply_settings."""
        dialog = SettingsDialog(
            self.config, self.camera, self.trace_view.bottom_widgets, self.apply_settings, self
        )
        dialog.exec()

    def apply_settings(self, changes):
        """Apply what was changed in the settings window (see SettingsDialog.changes)."""
        if changes["general"]:
            # Keep the same Config object, because the recorder holds it too.
            for name, value in changes["general"].items():
                setattr(self.config, name, value)
            self.image_view.set_fiber_set_folder(self.config.fiber_set_folder)
            self.protocol_view.set_folder(self.config.protocol_folder)
            self.refresh_protocol_combo()
            self.save_settings()
        if changes["camera"]:
            self.apply_camera_settings(changes["camera"])
        if changes["recipe"]:
            new_values = {**self.config.experiment_recipe, **changes["recipe"]}
            try:
                recipe_from_values(new_values).check()
            except ValueError as error:
                QtWidgets.QMessageBox.warning(self, "Experiment acquisition", f"Not changed. {error}")
            else:
                self.config.experiment_recipe = new_values
                self.save_settings()
                self.apply_recipe()
        if changes["hardware"]:
            self.config.hardware.update(changes["hardware"])
            self.protocol_view.set_max_power(self.max_laser_power_mw())
            self.save_settings()
            if any(name not in LASER_USB_SETTINGS for name in changes["hardware"]):
                self.connect_board()
            if any(name in LASER_USB_SETTINGS for name in changes["hardware"]):
                self.connect_laser()
        for widget in self.trace_view.bottom_widgets:
            values = changes["online_analysis"].get(widget.settings_name)
            if values:
                widget.apply_settings(values)
                self.save_online_analysis(widget.settings_name, values)
        self.update_board_status()
        self.update_status()

    def save_settings(self):
        try:
            save_config(self.config)
        except OSError as error:
            QtWidgets.QMessageBox.warning(self, "Settings", str(error))

    def connect_board(self):
        """Close the board (laser off, mirrors parked) and open it with the settings as they are now."""
        try:
            self.board.configure(hardware_values(self.config.hardware))
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, "DAQ board", str(error))

    def connect_laser(self):
        """Close the gate, switch the emission off and connect the laser with the settings as they are now."""
        try:
            self.laser.configure(hardware_values(self.config.hardware))
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, "Laser", str(error))

    def release_laser_port(self, hardware):
        """Emission off and the COM port closed, so that another process can open it."""
        if hardware["laser"] == "none":
            return
        try:
            self.laser.configure(dict(hardware, laser="none"))
        except Exception:
            pass  # the process may be gone; the port is then free anyway

    def choose_laser(self, index):
        """The OBIS dropdown in the Hardware group: gate only, simulated or OBIS over USB."""
        name = self.laser_combo.itemData(index)
        if name == hardware_values(self.config.hardware)["laser"]:
            return
        self.config.hardware["laser"] = name
        self.save_settings()
        self.connect_laser()
        self.update_board_status()

    def choose_board(self, index):
        """The DAQ dropdown in the Hardware group: simulated board or NI board."""
        name = self.board_combo.itemData(index)
        if name == hardware_values(self.config.hardware)["board"]:
            return
        self.config.hardware["board"] = name
        self.save_settings()
        self.connect_board()
        self.update_board_status()

    def save_online_analysis(self, settings_name, values):
        """Keep settings of one online analysis panel in the configuration file."""
        self.config.online_analysis.setdefault(settings_name, {}).update(values)
        try:
            save_config(self.config)
        except OSError as error:
            QtWidgets.QMessageBox.warning(self, "Online analysis", str(error))

    def update_camera_offset(self):
        # Used only by the online display (dF/F). The saved data stay raw.
        self.trace_view.set_camera_offset(self.camera.get_setting("offset_counts"))

    # ----- commands -----

    def on_rois_changed(self):
        rois = self.image_view.get_rois()
        self.recorder.set_rois(rois)
        self.trace_view.set_rois(rois)
        self.protocol_view.set_fibers(
            {roi.number: roi.name for roi in rois if not roi.is_background}
        )

    def max_laser_power_mw(self):
        return float(hardware_values(self.config.hardware)["laser_max_power_mw"])

    def on_fiber_set_changed(self, name):
        """Remember the fiber set in use, so it is loaded at the next start."""
        self.config.fiber_set = name
        try:
            save_config(self.config)
        except OSError as error:
            QtWidgets.QMessageBox.warning(self, "Fiber set", str(error))

    def on_roi_colors_changed(self):
        # Only the colors changed: nothing is recomputed and no trace is reset.
        self.trace_view.set_roi_colors([roi.color for roi in self.image_view.get_rois()])

    def toggle_live(self):
        """The Live button: start the live view, or stop it if it runs."""
        if self.recorder.status()["running"]:
            self.stop()
        else:
            self.start_live()

    def toggle_experiment(self):
        """The Experiment button: start a recording, or stop the one that runs."""
        if self.recorder.status()["recording"]:
            self.stop()
        else:
            self.start_experiment()

    def toggle_laser(self, on):
        try:
            self.board.set_laser(on)
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, "Laser", str(error))
        self.update_board_status()

    def toggle_emission(self, on):
        try:
            self.laser.set_emission(on)
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, "Laser", str(error))
        self.update_board_status()

    def set_laser_power(self):
        """Send the power in the number box to the laser, then show what the laser took."""
        try:
            self.laser.set_power_mw(self.power_spin.value())
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, "Laser power", str(error))
        self.power_spin_filled = False  # show the laser's own setting again
        self.update_board_status()

    def show_power(self, power_mw):
        """Put a power in the number box and the slider without sending it."""
        for widget in (self.power_spin, self.power_slider):
            widget.blockSignals(True)
        self.power_spin.setValue(power_mw)
        low, high = self.power_spin.minimum(), self.power_spin.maximum()
        fraction = (self.power_spin.value() - low) / (high - low) if high > low else 0.0
        self.power_slider.setValue(round(fraction * POWER_SLIDER_STEPS))
        for widget in (self.power_spin, self.power_slider):
            widget.blockSignals(False)

    def on_power_slider_moved(self, step):
        """The slider moves the number; the power is sent when the slider is let go."""
        low, high = self.power_spin.minimum(), self.power_spin.maximum()
        self.power_spin.blockSignals(True)
        self.power_spin.setValue(low + (high - low) * step / POWER_SLIDER_STEPS)
        self.power_spin.blockSignals(False)
        if not self.power_slider.isSliderDown():
            self.set_laser_power()  # a click on the slider bar or an arrow key

    def on_power_spin_changed(self, power_mw):
        self.show_power(power_mw)
        self.set_laser_power()

    def show_preset_values(self):
        for button, power_mw in zip(self.preset_buttons, self.config.laser_power_presets_mw):
            button.setText(f"{power_mw:g}")

    def on_preset_pressed(self, index):
        self.preset_saved = False
        self.held_preset = index
        self.preset_hold_timer.start()

    def save_held_preset(self):
        """The preset button was held long enough: keep the current power in it."""
        power_mw = round(self.power_spin.value(), 2)
        self.config.laser_power_presets_mw[self.held_preset] = power_mw
        self.preset_saved = True
        self.save_settings()
        self.show_preset_values()
        self.preset_buttons[self.held_preset].setText("Saved")
        self.preset_note_timer.start()  # then the button shows its power again

    def on_preset_clicked(self, index):
        if self.preset_saved:
            self.preset_saved = False  # this click was the end of a long hold
            return
        power_mw = self.config.laser_power_presets_mw[index]
        # Refused, not clipped: the number box would silently cut the value to its range.
        if not self.power_spin.minimum() <= power_mw <= self.power_spin.maximum():
            QtWidgets.QMessageBox.warning(
                self,
                "Laser power",
                f"The preset {power_mw:g} mW is outside the allowed range "
                f"({self.power_spin.minimum():g} to {self.power_spin.maximum():g} mW). The highest power "
                "is laser_max_power_mw in config/fiberquest.yaml; change it while FiberQuest is closed.",
            )
            self.update_board_status()
            return
        self.show_power(power_mw)
        self.set_laser_power()

    def park_mirrors(self):
        try:
            self.board.park()
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, "Park", str(error))
        self.update_board_status()

    def start_live(self):
        self.planned_frames = None
        try:
            self.recorder.start_preview()
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, "Live", str(error))
        self.update_status()

    # ----- protocol of the experiment -----

    def chosen_protocol(self):
        """Name of the protocol the experiment will run, "" for no stimulation."""
        return self.protocol_combo.currentData() or ""

    def refresh_protocol_combo(self, *_):
        """Fill the dropdown with the saved protocols. The choice is kept if it still exists."""
        chosen = self.chosen_protocol()
        self.protocol_combo.blockSignals(True)
        self.protocol_combo.clear()
        self.protocol_combo.addItem(NO_STIMULATION, "")
        for name in protocols.list_protocols(self.config.protocol_folder):
            self.protocol_combo.addItem(name, name)
        self.protocol_combo.setCurrentIndex(max(self.protocol_combo.findData(chosen), 0))
        self.protocol_combo.blockSignals(False)
        self.on_protocol_chosen()

    def on_protocol_chosen(self, *_):
        """Work out how long the chosen experiment is."""
        if not hasattr(self, "protocol_combo") or not hasattr(self, "recipe"):
            return  # the window is still being built
        name = self.chosen_protocol()
        frame_ms = self.recipe.frame_ms
        self.expected_frames = protocols.to_frames(self.config.no_stimulation_ms, frame_ms)
        if name:
            try:
                protocol = protocols.load_protocol(self.config.protocol_folder, name)
                # The real length is known at the start, when the post times are drawn.
                self.expected_frames = protocols.expected_frames(protocol, frame_ms)
            except (OSError, ValueError):
                self.expected_frames = 0
        self.experiment_button.setToolTip(
            f"Record and run the protocol '{name}'" if name
            else "Record without stimulation (length: see Experiment setup)"
        )
        self.update_duration_label()

    def on_no_stimulation_length(self, length_ms):
        """The length of "No stimulation" was changed in Experiment setup."""
        self.config.no_stimulation_ms = float(length_ms)
        self.save_settings()
        self.on_protocol_chosen()

    def start_protocol(self, name):
        """Start an experiment that runs this saved protocol. Returns True if it started."""
        if self.scan_out_of_date:
            QtWidgets.QMessageBox.warning(
                self, "Experiment",
                "The ROIs were unlocked after the fiber scan, so the laser aim may be wrong. "
                "Run 'Find fibers' again.",
            )
            return False
        if self.protocol_view.protocol_name == name and self.protocol_view.modified:
            QtWidgets.QMessageBox.warning(
                self, "Experiment",
                f"The protocol '{name}' has changes that are not saved. Save it first.",
            )
            return False
        rois = self.image_view.get_rois()
        protocol = protocols.load_protocol(self.config.protocol_folder, name)
        fibers = {roi.number: roi.name for roi in rois if not roi.is_background}
        problems = protocols.check_protocol(
            protocol, fibers, self.max_laser_power_mw(), self.recipe.frame_ms
        )
        warnings = [problem.text for problem in problems if not problem.is_error]
        if warnings and not protocols.has_errors(problems):
            answer = QtWidgets.QMessageBox.question(
                self, "Experiment", "\n".join(warnings) + "\n\nStart anyway?"
            )
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                return False
        started = self.protocol_run.start(
            protocols.protocol_to_dict(protocol),
            rois,
            recipe_values=recipe_to_values(self.recipe),
            fiber_set=self.image_view.fiber_set_label(),
            pii_sections={"galvo_calibration": result_for_pii(self.scan_view.calibration_result)},
        )
        self.planned_frames = started["total_frames"]
        self.experiment_running = True
        self.set_experiment_end()
        return True

    def show_trial(self, recording):
        """Under the recipe line: which trial of the protocol runs now."""
        if not (recording and self.protocol_running):
            self.trial_label.setVisible(False)
            return
        status = self.protocol_run.status()
        if status["error"]:
            text = status["error"]
        elif status["trial"] == 0:
            text = f"Baseline, then {status['n_trials']} trials"
        else:
            text = (
                f"Trial {status['trial']} of {status['n_trials']}: fiber {status['fiber']} "
                f"{status['name']}, {status['power_mw']:g} mW"
            )
        theme.set_style_flag(self.trial_label, "error", bool(status["error"]))
        self.trial_label.setText(text)
        self.trial_label.setVisible(True)

    def start_experiment(self):
        n_frames = max(protocols.to_frames(self.config.no_stimulation_ms, self.recipe.frame_ms), 1)
        self.protocol_running = False
        self.leave_full_frame()
        if not self.rois_fit_the_recording():
            return
        name = self.chosen_protocol()
        if name:
            try:
                self.protocol_running = self.start_protocol(name)
            except Exception as error:
                QtWidgets.QMessageBox.warning(self, "Experiment", str(error))
            self.update_status()
            return
        try:
            self.recipe.check()  # exposure + readout + laser pulse must fit in the frame
            self.recorder.start_recording(
                self.image_view.get_rois(),
                n_frames=n_frames,
                fiber_set=self.image_view.fiber_set_label(),
                # The fiber positions found by the last fiber scan, if there was one.
                pii_sections={
                    "galvo_calibration": result_for_pii(self.scan_view.calibration_result)
                },
            )
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, "Experiment", str(error))
        else:
            self.planned_frames = n_frames
            self.experiment_running = True
            self.set_experiment_end()
        self.update_status()

    def stop(self):
        """Stop everything: fiber scan, laser gate off, mirrors parked, camera stopped."""
        self.experiment_running = False
        try:
            self.board.make_safe()  # first, so the laser is off as early as possible
        finally:
            self.recorder.stop()
        self.update_board_status()
        self.update_status()

    def stack_id_number(self):
        """The stackID of the current or last recording as text, "" if there is none.

        The stack name is the file prefix followed by the number ("S1-T123" -> "123").
        """
        stack_name = self.stack_name_label.text()
        if stack_name in ("", "-"):
            return ""
        return stack_name.removeprefix(self.config.file_prefix)

    def copy_stack_id(self):
        number = self.stack_id_number()
        if number == "":
            return
        QtWidgets.QApplication.clipboard().setText(number)
        # Short confirmation next to the button.
        position = self.copy_stack_id_button.mapToGlobal(self.copy_stack_id_button.rect().center())
        QtWidgets.QToolTip.showText(position, f"Copied {number}", self.copy_stack_id_button)

    # ----- experiment length -----

    def set_experiment_end(self):
        """Remember when the experiment that just started will end."""
        seconds = self.planned_frames / self.recipe.frame_rate_hz
        self.experiment_end = datetime.now() + timedelta(seconds=seconds)

    def update_duration_label(self):
        """How long the experiment is and at what time of day it ends."""
        if self.is_recording and self.experiment_end is not None:
            frames, end, word = self.planned_frames, self.experiment_end, "ends"
        else:
            frames = self.expected_frames
            end = datetime.now() + timedelta(seconds=frames / self.recipe.frame_rate_hz)
            word = "would end"
        if not frames:
            self.duration_label.setText("")
            return
        seconds = frames / self.recipe.frame_rate_hz
        duration = f"{seconds:.1f} s" if seconds < 120 else f"{seconds / 60:.1f} min"
        about = "about " if self.chosen_protocol() and not self.is_recording else ""
        self.duration_label.setText(f"{about}{duration}, {word} at {end:%H:%M}")

    # ----- polling -----

    def poll_engine(self):
        if not self.engine.is_alive():
            self.on_engine_lost()
            return
        frame = self.recorder.latest_frame()
        # The display may skip frames. Do nothing if this frame is already shown.
        if frame is not None and frame is not self.last_frame:
            self.last_frame = frame
            # The camera maximum can change with the camera mode (12 or 16 bit).
            self.image_view.set_saturation_level(self.camera.max_value)
            self.image_view.show_frame(frame)
            if self.mode_stack.currentWidget() is self.scan_view:
                levels = (self.image_view.min_spin.value(), self.image_view.max_spin.value())
                self.scan_view.show_frame(frame, levels)

        # The trace buffers fill in both modes.
        frame_numbers, values = self.recorder.new_trace_samples()
        self.trace_view.add_samples(frame_numbers, values)
        self.trace_view.add_stim_events(self.recorder.new_stim_events())

        self.poll_count += 1
        if self.poll_count % BOARD_POLL_EVERY == 0:
            self.update_board_status()
        self.update_status()

    def on_engine_lost(self):
        """The acquisition process has ended without being asked. It can no
        longer switch the laser off, so do it from here, once."""
        if self.engine_loss_handled:
            return
        self.engine_loss_handled = True
        note = emergency_laser_off(self.config.hardware)
        self.show_connection(self.camera_dot, False, CAMERA_LABELS.get(self.camera_name, self.camera_name))
        # Every control that talks to the process would now fail. Only the
        # camera dropdown stays: choosing a camera starts a new process.
        self.set_engine_controls_enabled(False)
        QtWidgets.QMessageBox.critical(
            self,
            "Acquisition process ended",
            "The acquisition process has ended unexpectedly. " + (note or "")
            + " Choose the camera again in the Hardware group, or restart FiberQuest.",
        )

    def set_engine_controls_enabled(self, enabled):
        """Enable or disable every control that sends a command to the acquisition process."""
        for widget in (
            self.live_button, self.experiment_button, self.laser_button, self.park_button,
            self.emission_button, self.power_spin, self.power_slider, *self.preset_buttons,
            self.settings_button, self.board_combo, self.laser_combo,
        ):
            widget.setEnabled(enabled)

    def update_board_status(self):
        """Show what the board and the laser report: in scan mode, and in the left panel."""
        self.board_status = self.board.status()
        self.laser_status = self.laser.status()
        self.scan_view.show_status(self.board_status)
        self.scan_view.show_fiber_scan(self.fiber_scan.status())
        status = self.board_status
        laser_on = status["laser_on"]
        self.laser_button.setChecked(laser_on)
        self.laser_button.setEnabled(status["open"] and (status["has_laser_gate"] or laser_on))
        self.park_button.setEnabled(status["open"])
        laser = self.laser_status
        notes = []
        if not status["open"]:
            notes.append("The board is not connected.")
        elif not status["has_laser_gate"]:
            notes.append("No gate line set (Settings > Opto laser).")
        if laser["connected"] and laser["gate_problem"]:
            notes.append(f"Gate stays closed: {laser['gate_problem']}")
        if laser["connected"] and laser["auto_start"]:
            notes.append("The laser has auto-start ON: it emits at power-up without FiberQuest.")
        self.laser_note.setText("\n".join(notes))
        self.laser_note.setVisible(self.laser_note.text() != "")
        self.show_laser_controls(laser, status["laser_on"])

        self.show_connection(self.board_dot, status["open"], status["board"])
        self.show_connection(
            self.camera_dot, self.engine.is_alive(), CAMERA_LABELS.get(self.camera_name, self.camera_name)
        )
        if laser["laser"] == "none":
            self.show_connection(
                self.obis_dot, None,
                "No USB link to the laser: only the gate line is switched, through the DAQ board",
            )
        else:
            self.show_connection(self.obis_dot, laser["connected"], laser["identity"] or laser["label"])
        hardware_notes = []
        if not status["open"]:
            hardware_notes.append(f"DAQ not connected: {status['error']}")
        if laser["laser"] != "none" and not laser["connected"]:
            hardware_notes.append(f"Laser not connected: {laser['error']}")
        note = "\n".join(hardware_notes)
        if self.hardware_note.text() != note:
            self.hardware_note.setText(note)
            self.hardware_note.setVisible(note != "")

    def show_laser_controls(self, laser, gate_open):
        """The Emission and Gate buttons say their state; the power controls show
        the laser's setting. With "Gate only" (no USB link) the emission button
        and the power controls are hidden."""
        self.laser_button.setText("Gate\nOPEN" if gate_open else "Gate\nclosed")
        usb = laser["laser"] != "none"
        for widget in (self.emission_button, self.power_slider, self.power_spin, *self.preset_buttons):
            widget.setVisible(usb)
        if not usb:
            return
        connected = laser["connected"]
        if not connected:
            emission = "no link"
        elif laser["emission_on"]:
            emission = "ON"
        elif laser["starting"]:
            emission = "starting"
        else:
            emission = "off"
        self.emission_button.setText(f"Emission\n{emission}")
        self.emission_button.setChecked(connected and (laser["emission_on"] or laser["starting"]))
        self.emission_button.setEnabled(connected)
        # The number box and the slider run from the laser's lowest power to the max.
        if (self.power_spin.minimum(), self.power_spin.maximum()) != (laser["min_power_mw"], laser["max_power_mw"]):
            self.power_spin.blockSignals(True)
            self.power_spin.setRange(laser["min_power_mw"], laser["max_power_mw"])
            self.power_spin.blockSignals(False)
            self.power_spin_filled = False
        # Show the laser's own setting after connecting and after every change.
        if not connected:
            self.power_spin_filled = False
        elif not self.power_spin_filled:
            self.show_power(laser["power_setpoint_mw"])
            self.power_spin_filled = True
        # Power changes only between trials: not while the gate is open.
        can_set = connected and not gate_open
        for widget in (self.power_slider, self.power_spin):
            widget.setEnabled(can_set)
            widget.setToolTip(
                f"Laser power setting, up to {laser['max_power_mw']:g} mW (not the power at the fiber tip). "
                f"The laser measures {laser['power_output_mw']:.2f} mW now (about 0 while the gate is closed). "
                "The power cannot be changed while the gate is open."
            )
        for button, power_mw in zip(self.preset_buttons, self.config.laser_power_presets_mw):
            in_range = laser["min_power_mw"] <= power_mw <= laser["max_power_mw"]
            # A preset outside the range is drawn dim, but it can still be held
            # to save a new power in it.
            theme.set_style_flag(button, "outOfRange", not in_range)
            button.setEnabled(can_set)
            button.setChecked(connected and abs(laser["power_setpoint_mw"] - power_mw) < 0.005)
            button.setToolTip(
                "Click: set this power. Hold for 1 s: save the current power here."
                if in_range
                else f"Above the highest power allowed ({laser['max_power_mw']:g} mW, laser_max_power_mw in "
                "config/fiberquest.yaml). Hold for 1 s to save the current power here."
            )

    def show_connection(self, dot, connected, tooltip=""):
        """One dot of the Hardware group: green (connected), red (not connected)
        or grey (FiberQuest has no link to this device, so it cannot tell)."""
        colors = theme.ACTIVE_THEME
        if connected is None:
            color = colors.text_dim
        else:
            color = colors.ok if connected else colors.danger
            tooltip = f"{tooltip}: {'connected' if connected else 'not connected'}"
        text = f'<span style="color: {color};">●</span>'
        if dot.text() != text:
            dot.setText(text)
        dot.setToolTip(tooltip)

    def update_status(self):
        status = self.recorder.status()
        running = status["running"]
        recording = status["recording"]

        # An experiment with a fixed length ends by itself. Tidy up once.
        if self.experiment_running and not recording:
            self.experiment_running = False
            self.board.make_safe()  # the laser goes off when a recording ends
            self.recorder.stop()
            status = self.recorder.status()
            running = status["running"]

        if recording:
            self.state_label.setText("RECORDING")
        elif running:
            self.state_label.setText("Live (not saving)")
        else:
            self.state_label.setText("Stopped")
        theme.set_style_flag(self.state_label, "recording", recording)

        self.stack_name_label.setText(str(status["stack_name"] or "-"))
        self.copy_stack_id_button.setEnabled(bool(status["stack_name"]))
        if self.planned_frames is None:
            self.frames_saved_label.setText(str(status["frames_saved"]))
        else:
            self.frames_saved_label.setText(f"{status['frames_saved']} / {self.planned_frames}")
        dropped = status["frames_dropped"]
        self.frames_dropped_label.setText(str(dropped))
        theme.set_style_flag(self.frames_dropped_label, "warning", dropped > 0)
        self.frame_rate_label.setText(f"{status['frame_rate_hz']:.1f} Hz")
        self.disk_free_label.setText(f"{status['disk_free_gb']:.1f} GB")
        if self.save_folder_label.full_text != str(self.config.save_folder):
            self.save_folder_label.set_path(self.config.save_folder)
        self.error_label.setText(f"Error: {status['error']}" if status["error"] else "")

        # The button of the mode that runs reads "Stop"; the other one is disabled.
        live = running and not recording
        self.show_button(self.live_button, "Stop" if live else "Live", "square" if live else "play", live)
        self.show_button(
            self.experiment_button,
            "Stop" if recording else "Experiment",
            "square" if recording else "circle",
            recording,
        )
        self.live_button.setEnabled(not recording)
        self.experiment_button.setEnabled(recording or not running)
        self.show_trial(recording)
        for widget in (
            self.settings_button, self.camera_combo, self.board_combo, self.laser_combo,
            self.protocol_combo, self.full_frame_button,
        ):
            widget.setEnabled(not recording)

        if recording != self.is_recording:
            self.is_recording = recording
            self.image_view.set_locked(recording)
            self.protocol_view.set_locked(recording)
        self.update_duration_label()

    def show_button(self, button, text, icon_name, running):
        """Text, icon and color of the Live or Experiment button (red while it runs)."""
        look = (text, icon_name, running)
        if self.button_looks.get(button) == look:
            return
        self.button_looks[button] = look
        button.setText(text)
        theme.set_button_icon(button, icon_name, theme.ACTIVE_THEME.on_color_text)
        theme.set_style_flag(button, "running", running)

    def closeEvent(self, event):
        self.timer.stop()
        self.engine.close()  # stops acquisition, closes the files and the camera
        event.accept()
