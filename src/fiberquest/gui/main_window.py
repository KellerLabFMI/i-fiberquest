"""Main window.

Top bar: what the program is doing, in words ("Idle", "Live, not saving",
"Recording" with the stack name and the frames saved, "Saved").
Under it the problem strip: errors that appear by themselves stay there until
the user acknowledges them.
Left panel (always there): Acquisition (Live and Experiment, which turn into
Stop while they run, and the experiment length), Laser (gate, Park, and with a
USB link the emission and the power), Hardware, and the status at the bottom.
Right of it the tabs Image, Scan, Experiment setup and Traces, each with its own right panel.
There is no menu bar. The camera, the board and the laser are chosen in the Hardware group
of the left panel; all other settings are behind its Settings button.

The window only shows what the engine reports and sends commands to it.
The look comes from labstyle (lab GUI guidelines); see gui/parts.py.
"""

from datetime import datetime, timedelta

from PyQt6 import QtCore, QtGui, QtWidgets

from labstyle import SIZE, Panel, ProblemStrip, StatusDot, set_kind

from fiberquest.engine import fiber_sets
from fiberquest.engine import protocol as protocols
from fiberquest.engine.calibration import result_for_config
from fiberquest.engine.camera import CAMERA_NAMES
from fiberquest.engine.config import save_config
from fiberquest.engine.daq import BOARD_NAMES, hardware_values
from fiberquest.engine.engine_process import EngineProcess, emergency_laser_off
from fiberquest.engine.laser import LASER_NAMES
from fiberquest.engine.recipe import camera_values, recipe_from_values, recipe_to_values
from fiberquest.gui.image_view import ImageView
from fiberquest.gui.parts import (
    icon,
    add_readout,
    Divider,
    field,
    note_label,
    numbers_label,
    readout_grid,
    scrolling,
    secondary_label,
    side_column,
)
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
# Width of the power number box, the same as the box of labstyle's SliderWithBox.
POWER_BOX_WIDTH = 96
# Hardware settings that belong to the laser's USB link. A change of one of
# these connects the laser again; a change of any other connects the board again.
LASER_USB_SETTINGS = ("laser", "laser_port", "laser_max_power_mw")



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
        # What the top bar and the problem strip have shown, to report each thing once.
        self.shown_state = None
        self.shown_lost = None
        self.last_recording = None  # stack name, frames saved and lost of the last recording
        self.loss_reported = False  # lost frames of this recording are in the problem strip
        self.reported_error = None
        self.reported_protocol_error = ""
        # Errors that appear by themselves are shown here until acknowledged.
        self.problems = ProblemStrip()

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
        self.scan_view.problem.connect(self.problems.add)
        self.image_view.scan_lock_released.connect(self.on_scan_lock_released)
        self.protocol_view.experiment_changed.connect(self.on_protocol_chosen)
        # A color picked in trace mode goes to the image view, which owns the ROIs.
        self.trace_view.roi_color_picked.connect(self.image_view.set_roi_color)
        self.image_view.roi_colors_changed.connect(self.on_roi_colors_changed)

        # From top to bottom: top bar, problem strip, then the left panel and the tabs.
        gap = SIZE["gap"]
        panels = QtWidgets.QHBoxLayout()
        panels.setSpacing(gap)
        panels.addWidget(self.build_left_panel())
        panels.addWidget(self.build_mode_area(), stretch=1)
        content = QtWidgets.QVBoxLayout()
        content.setContentsMargins(gap, gap, gap, gap)
        content.setSpacing(gap)
        content.addWidget(self.problems)
        content.addLayout(panels, stretch=1)
        central = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.build_top_bar())
        layout.addLayout(content, stretch=1)
        self.setCentralWidget(central)
        self.resize(1500, 940)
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
        self.on_protocol_chosen()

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

    def build_top_bar(self):
        """What the program is doing, in words: idle, live without saving, or recording."""
        self.state_text = ""  # the words the bar shows now
        self.state_dot = StatusDot("idle", "Idle")
        # While recording and after it: the stack name and how many frames are saved.
        self.bar_file_label = numbers_label()
        bar = QtWidgets.QFrame()
        set_kind(bar, "bar")
        layout = QtWidgets.QHBoxLayout(bar)
        layout.setContentsMargins(SIZE["padding"], SIZE["gap"], SIZE["padding"], SIZE["gap"])
        layout.setSpacing(2 * SIZE["padding"])
        layout.addWidget(self.state_dot)
        layout.addWidget(self.bar_file_label)
        layout.addStretch()
        return bar

    def build_left_panel(self):
        column, layout = side_column()
        layout.addWidget(self.build_acquisition_panel())
        layout.addWidget(self.build_laser_panel())
        layout.addWidget(self.build_hardware_panel())
        layout.addStretch()
        layout.addWidget(self.build_status_panel())
        # On a low screen the panel can be scrolled, so the window always fits.
        return scrolling(column)

    def build_acquisition_panel(self):
        # Live and Experiment. Each button starts its mode and then reads "Stop";
        # while one runs the other is disabled (see update_status). Experiment
        # is the main action of the window.
        self.live_button = QtWidgets.QPushButton("Live")
        self.experiment_button = QtWidgets.QPushButton("Experiment")
        self.live_button.setToolTip("Show the camera without saving")
        self.experiment_button.setToolTip("Save a recording of the length below")
        self.live_button.clicked.connect(self.toggle_live)
        self.experiment_button.clicked.connect(self.toggle_experiment)
        self.button_looks = {}  # button -> what it shows now, to redraw only on a change
        # Live only: look at the whole sensor, for alignment.
        self.full_frame_button = QtWidgets.QCheckBox("Full frame")
        self.full_frame_button.setToolTip(
            "Live only: show the whole sensor, to align the fibers. "
            "The dashed rectangle is the region an experiment records."
        )
        self.full_frame_button.clicked.connect(self.toggle_full_frame)

        # What the experiment does and how long it is: display only. It is
        # chosen in Experiment setup.
        self.protocol_label = QtWidgets.QLabel()
        self.duration_label = numbers_label()
        self.trial_label = QtWidgets.QLabel()
        self.trial_label.setWordWrap(True)
        self.trial_label.setVisible(False)
        readouts = readout_grid()
        add_readout(
            readouts, "Protocol", self.protocol_label,
            "What the Experiment button runs. Choose it in Experiment setup.",
        )
        add_readout(
            readouts, "Duration", self.duration_label,
            "Length of the experiment and the time of day it ends. A protocol's length "
            "is known exactly at the start, when its post times are drawn.",
        )

        live_row = QtWidgets.QHBoxLayout()
        live_row.addWidget(self.live_button, stretch=1)
        live_row.addWidget(self.full_frame_button)
        panel = Panel("Acquisition")
        panel.body.addLayout(live_row)
        panel.body.addWidget(Divider())  # between the Live part and the Experiment part
        panel.body.addWidget(self.experiment_button)
        panel.body.addLayout(readouts)
        panel.body.addWidget(self.trial_label)
        return panel

    def build_laser_panel(self):
        # The state of the laser is always shown in words, with a dot. The
        # buttons under it say what a click does.
        self.emission_dot = StatusDot("idle", "Emission off")
        self.gate_dot = StatusDot("idle", "Gate closed")
        self.emission_button = QtWidgets.QPushButton("Start emission")
        self.emission_button.setCheckable(True)
        self.emission_button.setToolTip(
            "Switch the laser emission on or off over USB. Light comes out only while the gate is open."
        )
        self.emission_button.clicked.connect(self.toggle_emission)
        self.laser_button = QtWidgets.QPushButton("Open gate")
        self.laser_button.setCheckable(True)
        self.laser_button.setToolTip("Open or close the laser gate (the line of the DAQ board)")
        self.laser_button.clicked.connect(self.toggle_laser)
        self.park_button = QtWidgets.QPushButton("Park")
        self.park_button.setIcon(icon("letter-circle-p"))
        self.park_button.setToolTip("Stop any scan and send the mirrors to the park position")
        self.park_button.clicked.connect(self.park_mirrors)

        # Power: a slider and a number box that show the same value. The power
        # is sent when the slider is let go or the number is confirmed.
        # Not SliderWithBox from labstyle: the range follows the laser, and the
        # laser's own setting is shown here without sending it back, which
        # SliderWithBox (v1.0.0) cannot do.
        self.power_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.power_slider.setRange(0, POWER_SLIDER_STEPS)
        self.power_slider.valueChanged.connect(self.on_power_slider_moved)
        self.power_slider.sliderReleased.connect(self.set_laser_power)
        self.power_spin = QtWidgets.QDoubleSpinBox()
        self.power_spin.setDecimals(2)
        self.power_spin.setSingleStep(0.05)
        self.power_spin.setSuffix(" mW")
        self.power_spin.setFixedWidth(POWER_BOX_WIDTH)
        self.power_spin.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.power_spin.setKeyboardTracking(False)  # typing "2.5" does not send 2 first
        self.power_spin.valueChanged.connect(self.on_power_spin_changed)
        for widget in (self.power_slider, self.power_spin):
            widget.setToolTip(
                "Laser power setting (not the power at the fiber tip). Not allowed while the gate is open."
            )
        # Four presets. A click sets that power; holding a button saves the
        # current power in it, like the station buttons of a car radio.
        self.preset_buttons = []
        self.preset_looks = {}  # button -> the icon it shows now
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
            button.setCheckable(True)  # checked while the laser is set to this power
            # index=... keeps the number of this turn of the loop.
            button.pressed.connect(lambda index=index: self.on_preset_pressed(index))
            button.released.connect(self.preset_hold_timer.stop)
            button.clicked.connect(lambda _checked, index=index: self.on_preset_clicked(index))
            self.preset_buttons.append(button)
        self.show_preset_values()
        self.laser_note = note_label()

        state_row = QtWidgets.QHBoxLayout()
        state_row.setSpacing(2 * SIZE["padding"])
        state_row.addWidget(self.emission_dot)
        state_row.addWidget(self.gate_dot)
        state_row.addStretch()
        button_row = QtWidgets.QHBoxLayout()
        for button in (self.emission_button, self.laser_button, self.park_button):
            button_row.addWidget(button, stretch=1)
        power_row = QtWidgets.QHBoxLayout()
        power_row.addWidget(self.power_slider, stretch=1)
        power_row.addWidget(self.power_spin)
        preset_row = QtWidgets.QHBoxLayout()
        for button in self.preset_buttons:
            preset_row.addWidget(button, stretch=1)
        # The power controls exist only with a USB link to the laser.
        self.power_box = QtWidgets.QWidget()
        power_layout = QtWidgets.QVBoxLayout(self.power_box)
        power_layout.setContentsMargins(0, 0, 0, 0)
        power_layout.setSpacing(SIZE["gap"])
        power_layout.addLayout(field("Power", power_row))
        power_layout.addLayout(field("Power presets (mW)", preset_row))

        panel = Panel("Laser")
        panel.body.addLayout(state_row)
        panel.body.addLayout(button_row)
        panel.body.addWidget(self.power_box)
        panel.body.addWidget(self.laser_note)
        return panel

    def build_hardware_panel(self):
        # Is each device connected? Visible in every mode. Per device: the
        # device to use, and a dot with a word for its connection.
        self.camera_dot = StatusDot()
        self.board_dot = StatusDot()
        self.obis_dot = StatusDot()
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
        self.hardware_note = note_label()  # why a device is not connected
        self.hardware_note.setVisible(False)
        self.settings_button = QtWidgets.QPushButton("Settings")
        self.settings_button.setIcon(icon("gear"))
        self.settings_button.setToolTip("Folders, camera, galvos and board, laser, fiber scan, online analysis")
        self.settings_button.clicked.connect(self.edit_settings)

        # The label is left of its field here, not above it: three more lines
        # would make the left panel too tall for the screen of the rig.
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(SIZE["gap"])
        grid.setVerticalSpacing(SIZE["gap"])
        for row, (label, dot, combo) in enumerate(
            (
                ("Camera", self.camera_dot, self.camera_combo),
                ("DAQ", self.board_dot, self.board_combo),
                ("OBIS", self.obis_dot, self.laser_combo),
            )
        ):
            grid.addWidget(secondary_label(label), row, 0)
            grid.addWidget(combo, row, 1)
            grid.addWidget(dot, row, 2)
        grid.setColumnStretch(1, 1)
        panel = Panel("Hardware")
        panel.body.addLayout(grid)
        panel.body.addWidget(self.hardware_note)
        panel.body.addWidget(self.settings_button)
        return panel

    def build_status_panel(self):
        self.stack_name_label = numbers_label()
        self.stack_name_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        # Right of the stack name: copies the stackID number.
        self.copy_stack_id_button = QtWidgets.QPushButton("Copy")
        set_kind(self.copy_stack_id_button, "quiet")
        self.copy_stack_id_button.setIcon(icon("copy"))
        self.copy_stack_id_button.setToolTip("Copy the stackID number to the clipboard")
        self.copy_stack_id_button.clicked.connect(self.copy_stack_id)
        stack_row = QtWidgets.QHBoxLayout()
        stack_row.setContentsMargins(0, 0, 0, 0)
        stack_row.addWidget(self.stack_name_label)
        stack_row.addStretch()
        stack_row.addWidget(self.copy_stack_id_button)
        self.frames_saved_label = numbers_label()
        self.frames_lost_dot = StatusDot("idle", "0")
        self.frame_rate_label = numbers_label()
        self.disk_free_label = numbers_label()
        # Display only: the save folder is changed in Settings > General.
        self.save_folder_label = PathLabel()

        readouts = readout_grid()
        add_readout(readouts, "Stack", stack_row)
        add_readout(readouts, "Frames saved", self.frames_saved_label)
        add_readout(readouts, "Frames lost", self.frames_lost_dot)
        add_readout(readouts, "Frame rate", self.frame_rate_label)
        add_readout(readouts, "Free disk space", self.disk_free_label)
        add_readout(readouts, "Save folder", self.save_folder_label)
        panel = Panel("Status")
        panel.body.addLayout(readouts)
        return panel

    def build_mode_area(self):
        """Tabs: Image, Scan, Experiment setup and Traces, each with its own right panel."""
        self.mode_tabs = QtWidgets.QTabWidget()
        self.mode_tabs.addTab(self.image_view, icon("image"), "Image")
        self.mode_tabs.addTab(self.scan_view, icon("crosshair"), "Scan")
        self.mode_tabs.addTab(self.protocol_view, icon("lightning"), "Experiment setup")
        self.mode_tabs.addTab(self.trace_view, icon("pulse"), "Traces")
        # The "no ROIs" notice in trace mode has a button that leads to image mode.
        self.trace_view.image_mode_requested.connect(
            lambda: self.mode_tabs.setCurrentWidget(self.image_view)
        )
        return self.mode_tabs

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
            self.on_protocol_chosen()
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
        self.last_recording = None  # the top bar no longer says "Saved"
        try:
            self.recorder.start_preview()
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, "Live", str(error))
        self.update_status()

    # ----- protocol of the experiment -----

    def chosen_protocol(self):
        """Name of the protocol the experiment will run, "" for no stimulation.

        It is the one shown in Experiment setup.
        """
        view = self.protocol_view
        return "" if view.no_stimulation else (view.protocol_name or view.experiment_name())

    def on_protocol_chosen(self, *_):
        """Show what the experiment will run and work out how long it is."""
        if not hasattr(self, "protocol_label") or not hasattr(self, "recipe"):
            return  # the window is still being built
        view = self.protocol_view
        frame_ms = self.recipe.frame_ms
        if view.no_stimulation:
            self.expected_frames = protocols.to_frames(self.config.no_stimulation_ms, frame_ms)
        else:
            # As shown in Experiment setup, also before it is saved. The real length
            # is known at the start, when the post times are drawn.
            self.expected_frames = protocols.expected_frames(view.read_protocol(), frame_ms)
        self.protocol_label.setText(view.experiment_name())
        self.experiment_button.setToolTip(
            f"Record with the experiment recipe ({self.recipe.summary()}). "
            "Change the recipe in Settings > Experiment acquisition."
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
        if self.protocol_view.protocol_name != name or self.protocol_view.modified:
            QtWidgets.QMessageBox.warning(
                self, "Experiment",
                "The protocol has changes that are not saved. Save it in Experiment setup first.",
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
            config_sections={"galvo_calibration": result_for_config(self.scan_view.calibration_result)},
        )
        self.planned_frames = started["total_frames"]
        self.experiment_running = True
        self.loss_reported = False
        self.last_recording = None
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
        # An error of the protocol appeared by itself: it stays in the problem strip.
        if status["error"] and status["error"] != self.reported_protocol_error:
            self.problems.add(f"Protocol: {status['error']}")
        self.reported_protocol_error = status["error"]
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
                config_sections={
                    "galvo_calibration": result_for_config(self.scan_view.calibration_result),
                    "experiment_recipe": recipe_to_values(self.recipe),
                },
                fps=self.recipe.frame_rate_hz,
            )
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, "Experiment", str(error))
        else:
            self.planned_frames = n_frames
            self.experiment_running = True
            self.loss_reported = False
            self.last_recording = None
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
        # Short confirmation next to the button. Not an error, so it may go away by itself.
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
            frames, end, word = self.planned_frames, self.experiment_end, "ends at"
        else:
            frames = self.expected_frames
            end = datetime.now() + timedelta(seconds=frames / self.recipe.frame_rate_hz)
            word = "until"
        if not frames:
            self.duration_label.setText("-")
            return
        seconds = frames / self.recipe.frame_rate_hz
        duration = f"{seconds:.1f} s" if seconds < 120 else f"{seconds / 60:.1f} min"
        about = "about " if self.chosen_protocol() and not self.is_recording else ""
        self.duration_label.setText(f"{about}{duration}, {word} {end:%H:%M}")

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
            if self.mode_tabs.currentWidget() is self.scan_view:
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
        self.camera_dot.set_status("error", "Not connected")
        self.show_state("error", "Acquisition process ended")
        # Every control that talks to the process would now fail. Only the
        # camera dropdown stays: choosing a camera starts a new process.
        self.set_engine_controls_enabled(False)
        self.problems.add(
            "The acquisition process has ended unexpectedly. " + (note or "")
            + " Choose the camera again in the Hardware group, or restart FiberQuest."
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
        notes = []  # only what needs attention; the rest is a tooltip
        gate_tip = "Open or close the laser gate (the line of the DAQ board)"
        if not status["open"]:
            gate_tip = "The board is not connected."
        elif not status["has_laser_gate"]:
            gate_tip = "No gate line set (Settings > Opto laser)."
        self.laser_button.setToolTip(gate_tip)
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
            if note:
                self.problems.add(note)  # stays until acknowledged

    def show_laser_controls(self, laser, gate_open):
        """The dots say the state of the emission and of the gate, the buttons
        what a click does; the power controls show the laser's setting. With
        "Gate only" (no USB link) the emission and the power controls are hidden."""
        self.gate_dot.set_status("active" if gate_open else "idle", "Gate open" if gate_open else "Gate closed")
        self.laser_button.setText("Close gate" if gate_open else "Open gate")
        usb = laser["laser"] != "none"
        for widget in (self.emission_dot, self.emission_button, self.power_box):
            widget.setVisible(usb)
        if not usb:
            return
        connected = laser["connected"]
        if not connected:
            self.emission_dot.set_status("error", "Emission: no link")
        elif laser["emission_on"]:
            self.emission_dot.set_status("active", "Emission on")
        elif laser["starting"]:
            self.emission_dot.set_status("active", "Emission starting")
        else:
            self.emission_dot.set_status("idle", "Emission off")
        emitting = connected and (laser["emission_on"] or laser["starting"])
        self.emission_button.setText("Stop emission" if emitting else "Start emission")
        self.emission_button.setChecked(emitting)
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
            chosen = connected and abs(laser["power_setpoint_mw"] - power_mw) < 0.005
            # A preset outside the range has a warning sign, but it can still
            # be held to save a new power in it. The preset in use has a check mark.
            if not in_range:
                self.show_preset_icon(button, "warning")
            elif chosen:
                self.show_preset_icon(button, "check")
            else:
                self.show_preset_icon(button, "")
            button.setEnabled(can_set)
            button.setChecked(chosen)
            button.setToolTip(
                "Click: set this power. Hold for 1 s: save the current power here."
                if in_range
                else f"Above the highest power allowed ({laser['max_power_mw']:g} mW, laser_max_power_mw in "
                "config/fiberquest.yaml). Hold for 1 s to save the current power here."
            )

    def show_preset_icon(self, button, icon_name):
        """The sign on a power preset button: "check", "warning" or "" for none."""
        if self.preset_looks.get(button) == icon_name:
            return
        self.preset_looks[button] = icon_name
        if icon_name == "warning":
            button.setIcon(icon("warning", "warning"))
        elif icon_name == "check":
            button.setIcon(icon("check"))
        else:
            button.setIcon(QtGui.QIcon())

    def show_connection(self, dot, connected, tooltip=""):
        """One dot of the Hardware group: green and "Connected", red and "Not
        connected", or grey (FiberQuest has no link to this device, so it cannot tell)."""
        if connected is None:
            dot.set_status("idle", "No USB link")
        elif connected:
            dot.set_status("ok", "Connected")
        else:
            dot.set_status("error", "Not connected")
        dot.setToolTip(tooltip)

    def show_state(self, status, text):
        """The top bar: what the program is doing, as a dot and words."""
        if (status, text) != self.shown_state:
            self.shown_state = (status, text)
            self.state_text = text
            self.state_dot.set_status(status, text)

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

        lost = status["frames_dropped"]
        if recording:
            # Kept for the top bar after the recording has ended.
            self.last_recording = {
                "stack_name": status["stack_name"],
                "frames_saved": status["frames_saved"],
                "frames_lost": max(lost, (self.last_recording or {}).get("frames_lost", 0)),
                "error": status["error"],
            }
            if lost > 0 and not self.loss_reported:
                self.loss_reported = True
                self.problems.add(
                    f"Frames are being lost in {status['stack_name']}. The count is in the Status group."
                )
        elif self.is_recording:
            # The recording has just ended.
            last = self.last_recording
            last["frames_saved"] = status["frames_saved"]
            last["error"] = last["error"] or status["error"]
            if last["frames_lost"] > 0:
                self.problems.add(
                    f"{last['stack_name']} was saved with {last['frames_lost']} frames lost."
                )
        if status["error"] and status["error"] != self.reported_error:
            self.problems.add(f"Acquisition error: {status['error']}")
        self.reported_error = status["error"]

        last = self.last_recording
        if recording:
            self.show_state("active", "Recording")
        elif running:
            self.show_state("idle", "Live, not saving")
        elif last is None:
            self.show_state("idle", "Idle")
        elif last["frames_lost"] > 0:
            self.show_state("error", f"Saved with {last['frames_lost']} frames lost")
        elif last["error"]:
            self.show_state("error", "Stopped with an error")
        else:
            self.show_state("ok", "Saved")

        if self.planned_frames is None:
            frames_text = str(status["frames_saved"])
        else:
            frames_text = f"{status['frames_saved']} / {self.planned_frames}"
        if recording or (last is not None and not running):
            self.bar_file_label.setText(f"{last['stack_name']}   {frames_text} frames saved")
        else:
            self.bar_file_label.setText("")

        self.stack_name_label.setText(str(status["stack_name"] or "-"))
        self.copy_stack_id_button.setEnabled(bool(status["stack_name"]))
        self.frames_saved_label.setText(frames_text)
        if lost != self.shown_lost:
            self.shown_lost = lost
            # Frames lost in Live were never going to be saved: grey, not red.
            if lost == 0:
                self.frames_lost_dot.set_status("ok" if recording else "idle", "0")
            else:
                self.frames_lost_dot.set_status("error" if recording else "idle", str(lost))
        self.frame_rate_label.setText(f"{status['frame_rate_hz']:.1f} Hz")
        self.disk_free_label.setText(f"{status['disk_free_gb']:.1f} GB")
        if self.save_folder_label.full_text != str(self.config.save_folder):
            self.save_folder_label.set_path(self.config.save_folder)

        # The button of the mode that runs reads "Stop"; the other one is disabled.
        live = running and not recording
        self.show_button(self.live_button, "Stop" if live else "Live", "stop" if live else "play", live)
        self.show_button(
            self.experiment_button,
            "Stop" if recording else "Experiment",
            "stop" if recording else "record",
            recording,
        )
        self.live_button.setEnabled(not recording)
        self.experiment_button.setEnabled(recording or not running)
        self.show_trial(recording)
        for widget in (
            self.settings_button, self.camera_combo, self.board_combo, self.laser_combo,
            self.full_frame_button,
        ):
            widget.setEnabled(not recording)

        if recording != self.is_recording:
            self.is_recording = recording
            self.shown_lost = None  # the dot of the lost frames is red only while recording
            self.image_view.set_locked(recording)
            self.protocol_view.set_locked(recording)
        self.update_duration_label()

    def show_button(self, button, text, icon_name, running):
        """Text and icon of the Live or Experiment button.

        Experiment is the main action of the window (the one accent button)
        while it can start a recording. A button that reads "Stop" is a normal
        button: red is kept for errors and for actions that destroy something.
        """
        look = (text, icon_name, running)
        if self.button_looks.get(button) == look:
            return
        self.button_looks[button] = look
        button.setText(text)
        is_main_action = button is self.experiment_button and not running
        set_kind(button, "primary" if is_main_action else "")
        button.setIcon(icon(icon_name, "on_accent" if is_main_action else "text"))

    def closeEvent(self, event):
        if self.engine.is_alive() and self.recorder.status()["recording"]:
            answer = QtWidgets.QMessageBox.question(
                self, "Stop recording?", "A recording is running. Stop it and close?"
            )
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.timer.stop()
        self.engine.close()  # stops acquisition, closes the files and the camera
        event.accept()
