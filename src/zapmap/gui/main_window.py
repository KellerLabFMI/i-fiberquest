"""Main window.

Left panel (always there): Acquisition (Live and Experiment, which turn into
Stop while they run, and the experiment length), Laser (gate and Park), and the
status at the bottom.
Right of it: Image mode, Scan mode or Trace mode, each with its own right panel.
Menu bar: app settings, galvo and board settings, opto laser settings, camera choice
and camera settings.

The window only shows what the engine reports and sends commands to it.
"""

from PyQt6 import QtCore, QtGui, QtWidgets

from zapmap.engine import fiber_sets
from zapmap.engine.calibration import result_for_pii
from zapmap.engine.camera import CAMERA_NAMES
from zapmap.engine.config import save_config
from zapmap.engine.daq import hardware_values
from zapmap.engine.engine_process import EngineProcess
from zapmap.gui import theme
from zapmap.gui.app_settings_dialog import AppSettingsDialog
from zapmap.gui.camera_settings_dialog import CameraSettingsDialog
from zapmap.gui.hardware_settings_dialog import HardwareSettingsDialog
from zapmap.gui.image_view import ImageView
from zapmap.gui.online_analysis_dialog import OnlineAnalysisDialog
from zapmap.gui.path_label import PathLabel
from zapmap.gui.scan_view import ScanView
from zapmap.gui.trace_view import TraceView

POLL_INTERVAL_MS = 30
# The board (mirrors, laser gate) is asked for its state every this many polls.
BOARD_POLL_EVERY = 4
# Program the acquisition process shows if this window disappears during an experiment.
RESCUE_WINDOW_MODULE = "zapmap.gui.rescue_window"
DEFAULT_EXPERIMENT_FRAMES = 15000

# Names shown in the Camera menu. A camera not listed here is shown by its engine name.
CAMERA_LABELS = {"simulated": "Simulated", "prime95b": "Prime 95B"}


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, config, engine, camera_name):
        """engine: an EngineProcess. The camera and the saving run in that process."""
        super().__init__()
        self.setWindowTitle("zapmap")
        self.config = config
        self.engine = engine
        self.camera = engine.camera
        self.camera_name = camera_name
        self.recorder = engine.recorder
        self.board = engine.board
        self.fiber_scan = engine.fiber_scan
        self.board_status = None
        self.poll_count = 0
        self.last_frame = None
        self.is_recording = False
        self.experiment_running = False  # an experiment we started and have not tidied up
        self.planned_frames = None  # length of the current or last experiment

        self.image_view = ImageView(config.fiber_set_folder)
        self.trace_view = TraceView()
        self.scan_view = ScanView(self.board, self.fiber_scan)
        self.image_view.rois_changed.connect(self.on_rois_changed)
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
        self.build_menus()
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
            button.setIconSize(QtCore.QSize(22, 22))
        self.live_button.setToolTip("Show the camera without saving")
        self.experiment_button.setToolTip("Save a recording of the length below")
        self.live_button.clicked.connect(self.toggle_live)
        self.experiment_button.clicked.connect(self.toggle_experiment)
        self.button_looks = {}  # button -> what it shows now, to redraw only on a change

        self.frames_spin = QtWidgets.QSpinBox()
        self.frames_spin.setRange(1, 10_000_000)
        self.frames_spin.setSingleStep(500)
        self.frames_spin.setValue(DEFAULT_EXPERIMENT_FRAMES)
        self.frames_spin.setSuffix(" frames")
        self.frames_spin.setToolTip("Length of an experiment")
        self.frames_spin.valueChanged.connect(self.update_duration_label)
        self.duration_label = QtWidgets.QLabel()
        self.duration_label.setObjectName("dimLabel")
        length_row = QtWidgets.QHBoxLayout()
        length_row.addWidget(self.frames_spin)
        length_row.addWidget(self.duration_label, stretch=1)

        acquisition_box = QtWidgets.QGroupBox("Acquisition")
        acquisition_layout = QtWidgets.QVBoxLayout(acquisition_box)
        acquisition_layout.addWidget(self.live_button)
        acquisition_layout.addWidget(self.experiment_button)
        acquisition_layout.addLayout(length_row)

        # Laser: the gate and the park position, always in reach.
        self.laser_button = QtWidgets.QPushButton()
        self.laser_button.setObjectName("laserButton")
        self.laser_button.setCheckable(True)
        self.laser_button.setMinimumHeight(40)
        theme.set_button_icon(self.laser_button, "zap")
        self.laser_button.clicked.connect(self.toggle_laser)
        self.park_button = QtWidgets.QPushButton("Park")
        theme.set_button_icon(self.park_button, "circle-parking")
        self.park_button.setMinimumHeight(40)
        self.park_button.setToolTip("Stop any scan and send the mirrors to the park position")
        self.park_button.clicked.connect(self.park_mirrors)
        self.laser_note = QtWidgets.QLabel()
        self.laser_note.setObjectName("dimLabel")
        self.laser_note.setWordWrap(True)
        # Hardware: is each device connected? Visible in every mode.
        self.camera_status_label = QtWidgets.QLabel()
        self.board_status_label = QtWidgets.QLabel()
        self.obis_status_label = QtWidgets.QLabel()
        hardware_box = QtWidgets.QGroupBox("Hardware")
        hardware_form = QtWidgets.QFormLayout(hardware_box)
        hardware_form.addRow("Camera", self.camera_status_label)
        hardware_form.addRow("DAQ", self.board_status_label)
        hardware_form.addRow("OBIS", self.obis_status_label)
        # zapmap does not talk to the laser itself yet; it only switches its gate.
        self.show_connection(
            self.obis_status_label, None, "not linked to zapmap yet",
            "zapmap does not control the OBIS over USB yet. Only the gate line is switched, "
            "through the DAQ board.",
        )

        laser_box = QtWidgets.QGroupBox("Laser")
        laser_layout = QtWidgets.QGridLayout(laser_box)
        laser_layout.addWidget(self.laser_button, 0, 0)
        laser_layout.addWidget(self.park_button, 0, 1)
        laser_layout.addWidget(self.laser_note, 1, 0, 1, 2)
        laser_layout.setColumnStretch(0, 2)
        laser_layout.setColumnStretch(1, 1)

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
        # Display only: the save folder is changed in Settings > App settings.
        self.save_folder_label = PathLabel()
        self.error_label = QtWidgets.QLabel()
        self.error_label.setWordWrap(True)
        theme.set_style_flag(self.error_label, "warning", True)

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
        """Image / Scan / Traces switch on top, the chosen view underneath."""
        self.image_mode_button = QtWidgets.QPushButton("Image")
        self.scan_mode_button = QtWidgets.QPushButton("Scan")
        self.trace_mode_button = QtWidgets.QPushButton("Traces")
        theme.set_button_icon(self.image_mode_button, "image")
        theme.set_button_icon(self.scan_mode_button, "crosshair")
        theme.set_button_icon(self.trace_mode_button, "activity")
        self.mode_buttons = QtWidgets.QButtonGroup(self)  # only one can be checked
        mode_buttons = [self.image_mode_button, self.scan_mode_button, self.trace_mode_button]
        for index, button in enumerate(mode_buttons):
            button.setCheckable(True)
            button.setMinimumWidth(120)
            self.mode_buttons.addButton(button, index)
        self.image_mode_button.setChecked(True)

        self.mode_stack = QtWidgets.QStackedWidget()
        self.mode_stack.addWidget(self.image_view)
        self.mode_stack.addWidget(self.scan_view)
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

    def build_menus(self):
        self.settings_menu = self.menuBar().addMenu("Settings")
        self.settings_menu.addAction(
            theme.icon("settings"), "App settings...", self.edit_app_settings
        )
        self.settings_menu.addAction(
            theme.icon("activity"), "Online analysis...", self.edit_online_analysis
        )
        self.settings_menu.addAction(
            theme.icon("crosshair"), "Galvos and board...", self.edit_galvo_settings
        )
        self.settings_menu.addAction(theme.icon("zap"), "Opto laser...", self.edit_laser_settings)
        self.settings_menu.addAction(
            theme.icon("crosshair"), "Fiber scan...", self.edit_scan_settings
        )

        self.camera_menu = self.menuBar().addMenu("Camera")
        camera_group = QtGui.QActionGroup(self)  # only one can be checked
        self.camera_actions = {}
        for name in CAMERA_NAMES:
            action = self.camera_menu.addAction(CAMERA_LABELS.get(name, name))
            action.setCheckable(True)
            action.setChecked(name == self.camera_name)
            # name=name keeps the name of this turn of the loop.
            action.triggered.connect(lambda checked, name=name: self.choose_camera(name))
            camera_group.addAction(action)
            self.camera_actions[name] = action
        self.camera_menu.addSeparator()
        self.camera_menu.addAction(
            theme.icon("camera"), "Camera settings...", self.edit_camera_settings
        )

    # ----- camera -----

    def choose_camera(self, new_name):
        if new_name == self.camera_name:
            return

        self.recorder.stop()
        try:
            new_engine = EngineProcess(new_name, self.config, RESCUE_WINDOW_MODULE)
        except Exception as error:
            # For example the camera driver is not installed. Keep the old camera.
            QtWidgets.QMessageBox.warning(self, "Camera", str(error))
            self.camera_actions[self.camera_name].setChecked(True)
            self.update_status()
            return

        self.engine.close()  # also closes the old camera
        self.engine = new_engine
        self.camera = new_engine.camera
        self.camera_name = new_name
        self.recorder = new_engine.recorder
        self.board = new_engine.board
        self.fiber_scan = new_engine.fiber_scan
        self.scan_view.set_engine(self.board, self.fiber_scan)
        self.last_frame = None
        self.image_view.set_saturation_level(self.camera.max_value)
        self.update_camera_offset()
        self.update_duration_label()
        self.on_rois_changed()
        self.update_status()

    def edit_camera_settings(self):
        dialog = CameraSettingsDialog(self.camera, self.apply_camera_settings, self)
        dialog.exec()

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

        self.image_view.set_saturation_level(self.camera.max_value)
        self.update_camera_offset()
        self.update_duration_label()
        if was_running:
            self.start_live()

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
        self.image_view.set_rois(rois)

    # ----- app settings -----

    def edit_app_settings(self):
        dialog = AppSettingsDialog(self.config, self)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        # Keep the same Config object, because the recorder holds it too.
        self.config.save_folder = dialog.save_folder_edit.text()
        self.config.stack_id_file = dialog.stack_id_file_edit.text()
        self.config.fiber_set_folder = dialog.fiber_set_folder_edit.text()
        self.image_view.set_fiber_set_folder(self.config.fiber_set_folder)
        self.config.default_camera = dialog.camera_combo.currentText()
        try:
            save_config(self.config)
        except OSError as error:
            QtWidgets.QMessageBox.warning(self, "App settings", str(error))
        self.update_status()

    def edit_galvo_settings(self):
        self.edit_hardware_settings("galvos", "Galvos and board")

    def edit_laser_settings(self):
        self.edit_hardware_settings("laser", "Opto laser")

    def edit_scan_settings(self):
        self.edit_hardware_settings("scan", "Fiber scan")

    def edit_hardware_settings(self, group, title):
        """One group of board settings, kept in the block "hardware" of the configuration file."""
        dialog = HardwareSettingsDialog(self.config.hardware, group, title, self)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        changed = dialog.changed_values()
        if not changed:
            return
        self.config.hardware.update(changed)
        try:
            save_config(self.config)
        except OSError as error:
            QtWidgets.QMessageBox.warning(self, title, str(error))
        try:
            # Closes the board (laser off, mirrors parked) and opens it with the new settings.
            self.board.configure(hardware_values(self.config.hardware))
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, title, str(error))
        self.update_board_status()

    def edit_online_analysis(self):
        """Settings of the online analysis widgets, kept in the configuration file."""
        widgets = self.trace_view.bottom_widgets
        dialog = OnlineAnalysisDialog(widgets, self)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        for widget in widgets:
            values = dialog.changed_values().get(widget.settings_name)
            if values:
                widget.apply_settings(values)
                self.save_online_analysis(widget.settings_name, values)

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

    def start_experiment(self):
        n_frames = self.frames_spin.value()
        try:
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

    def update_duration_label(self):
        """Show the experiment length in seconds or minutes, next to the number of frames."""
        try:
            frame_rate = float(self.camera.get_setting("frame_rate_hz"))
        except ValueError:
            frame_rate = 0.0  # this camera has no frame rate setting
        if frame_rate <= 0:
            self.duration_label.setText("")
            return
        seconds = self.frames_spin.value() / frame_rate
        if seconds < 120:
            duration = f"{seconds:.1f} s"
        else:
            duration = f"{seconds / 60:.1f} min"
        self.duration_label.setText(f"= {duration} at {frame_rate:.0f} Hz")

    # ----- polling -----

    def poll_engine(self):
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

    def update_board_status(self):
        """Show what the board reports: in scan mode, and the laser state in the left panel."""
        self.board_status = self.board.status()
        self.scan_view.show_status(self.board_status)
        self.scan_view.show_fiber_scan(self.fiber_scan.status())
        status = self.board_status
        laser_on = status["laser_on"]
        self.laser_button.setChecked(laser_on)
        self.laser_button.setText("Laser gate ON" if laser_on else "Laser gate off")
        self.laser_button.setEnabled(status["open"] and (status["has_laser_gate"] or laser_on))
        self.park_button.setEnabled(status["open"])
        if not status["open"]:
            self.laser_note.setText("The board is not connected.")
        elif not status["has_laser_gate"]:
            self.laser_note.setText("No gate line set (Settings > Opto laser).")
        else:
            self.laser_note.setText("")
        self.laser_note.setVisible(self.laser_note.text() != "")

        self.show_connection(
            self.board_status_label, status["open"], status["board"],
            status["error"] or "Settings > Galvos and board",
        )
        self.show_connection(
            self.camera_status_label, self.engine.is_alive(),
            CAMERA_LABELS.get(self.camera_name, self.camera_name),
            "Chosen in the Camera menu",
        )

    def show_connection(self, label, connected, name, tooltip=""):
        """One line of the Hardware group: a colored dot and the device.

        connected: True (green dot), False (red dot, "not connected") or None
        (grey dot: zapmap has no link to this device, so it cannot tell).
        """
        colors = theme.ACTIVE_THEME
        if connected is None:
            dot_color = colors.text_dim
        else:
            dot_color = colors.live if connected else colors.warning
        text = f'<span style="color: {dot_color};">●</span> {name}'
        if connected is False:
            text += ": not connected"
        if label.text() != text:
            label.setText(text)
        label.setToolTip(tooltip)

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
        self.frames_spin.setEnabled(not recording)
        self.settings_menu.setEnabled(not recording)
        self.camera_menu.setEnabled(not recording)

        if recording != self.is_recording:
            self.is_recording = recording
            self.image_view.set_locked(recording)

    def show_button(self, button, text, icon_name, running):
        """Text, icon and color of the Live or Experiment button (red while it runs)."""
        look = (text, icon_name, running)
        if self.button_looks.get(button) == look:
            return
        self.button_looks[button] = look
        button.setText(text)
        theme.set_button_icon(button, icon_name, theme.ACTIVE_THEME.accent_text)
        theme.set_style_flag(button, "running", running)

    def closeEvent(self, event):
        self.timer.stop()
        self.engine.close()  # stops acquisition, closes the files and the camera
        event.accept()
