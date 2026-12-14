"""Main window: live image and ROIs on the left, live traces on the right,
camera settings, start/stop buttons and status in the side panel.

The window only shows what the engine reports and sends commands to it.
"""

from PyQt6 import QtCore, QtWidgets

from zapmap.engine.camera import CAMERA_NAMES, create_camera
from zapmap.engine.config import save_config
from zapmap.engine.recording import Recorder
from zapmap.gui.app_settings_dialog import AppSettingsDialog
from zapmap.gui.image_panel import ImagePanel
from zapmap.gui.settings_form import SettingsForm
from zapmap.gui.trace_panel import TracePanel

POLL_INTERVAL_MS = 30


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, config, camera, camera_name):
        super().__init__()
        self.setWindowTitle("zapmap")
        self.config = config
        self.camera = camera
        self.camera_name = camera_name
        self.recorder = Recorder(camera, config)
        self.last_frame = None
        self.is_recording = False

        self.image_panel = ImagePanel()
        self.trace_panel = TracePanel()
        side_panel = self.build_side_panel()

        splitter = QtWidgets.QSplitter()
        splitter.addWidget(self.image_panel)
        splitter.addWidget(self.trace_panel)
        splitter.addWidget(side_panel)
        self.setCentralWidget(splitter)
        self.resize(1500, 800)
        splitter.setSizes([600, 560, 340])  # image, traces, side panel

        self.image_panel.rois_changed.connect(self.on_rois_changed)
        self.refresh_camera_widgets()
        self.update_status()

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.poll_engine)
        self.timer.start(POLL_INTERVAL_MS)

    def build_side_panel(self):
        # Camera choice and settings
        self.camera_combo = QtWidgets.QComboBox()
        self.camera_combo.addItems(CAMERA_NAMES)
        self.camera_combo.setCurrentText(self.camera_name)
        self.camera_combo.activated.connect(self.on_camera_chosen)

        self.settings_form = SettingsForm()
        self.apply_button = QtWidgets.QPushButton("Apply")
        self.apply_button.clicked.connect(self.apply_settings)

        camera_box = QtWidgets.QGroupBox("Camera")
        camera_layout = QtWidgets.QVBoxLayout(camera_box)
        camera_layout.addWidget(self.camera_combo)
        camera_layout.addWidget(self.settings_form)
        camera_layout.addWidget(self.apply_button)

        # Start and stop
        self.preview_button = QtWidgets.QPushButton("Start live view")
        self.record_button = QtWidgets.QPushButton("Start recording")
        self.stop_button = QtWidgets.QPushButton("Stop")
        self.preview_button.clicked.connect(self.start_preview)
        self.record_button.clicked.connect(self.start_recording)
        self.stop_button.clicked.connect(self.stop)

        self.app_settings_button = QtWidgets.QPushButton("App settings...")
        self.app_settings_button.clicked.connect(self.edit_app_settings)
        # A read-only text box, so a long path does not make the panel wider.
        self.save_folder_box = QtWidgets.QLineEdit()
        self.save_folder_box.setReadOnly(True)

        run_box = QtWidgets.QGroupBox("Acquisition")
        run_layout = QtWidgets.QVBoxLayout(run_box)
        run_layout.addWidget(self.preview_button)
        run_layout.addWidget(self.record_button)
        run_layout.addWidget(self.stop_button)
        run_layout.addWidget(QtWidgets.QLabel("Save folder:"))
        run_layout.addWidget(self.save_folder_box)
        run_layout.addWidget(self.app_settings_button)

        # Status
        self.state_label = QtWidgets.QLabel()
        self.stack_name_label = QtWidgets.QLabel()
        self.stack_name_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.frames_saved_label = QtWidgets.QLabel()
        self.frames_dropped_label = QtWidgets.QLabel()
        self.frame_rate_label = QtWidgets.QLabel()
        self.disk_free_label = QtWidgets.QLabel()
        self.error_label = QtWidgets.QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: red;")

        status_box = QtWidgets.QGroupBox("Status")
        status_layout = QtWidgets.QFormLayout(status_box)
        status_layout.addRow("State", self.state_label)
        status_layout.addRow("Stack", self.stack_name_label)
        status_layout.addRow("Frames saved", self.frames_saved_label)
        status_layout.addRow("Dropped frames", self.frames_dropped_label)
        status_layout.addRow("Frame rate", self.frame_rate_label)
        status_layout.addRow("Free disk space", self.disk_free_label)
        status_layout.addRow(self.error_label)

        panel = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(panel)
        layout.addWidget(camera_box)
        layout.addWidget(run_box)
        layout.addWidget(status_box)
        layout.addStretch()

        # The settings form can be long, so let the side panel scroll.
        scroll = QtWidgets.QScrollArea()
        scroll.setWidget(panel)
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(320)
        return scroll

    # ----- camera -----

    def refresh_camera_widgets(self):
        """Rebuild the settings form and the saturation level from the camera."""
        self.settings_form.rebuild(self.camera.list_settings())
        self.image_panel.set_saturation_level(self.camera.max_value)
        self.save_folder_box.setText(str(self.config.save_folder))

    def on_camera_chosen(self):
        new_name = self.camera_combo.currentText()
        if new_name == self.camera_name:
            return

        self.recorder.stop()
        try:
            new_camera = create_camera(new_name)
            new_camera.open()
        except Exception as error:
            # For example the camera driver is not installed. Keep the old camera.
            QtWidgets.QMessageBox.warning(self, "Camera", str(error))
            self.camera_combo.setCurrentText(self.camera_name)
            return

        self.recorder.close()  # also closes the old camera
        self.camera = new_camera
        self.camera_name = new_name
        self.recorder = Recorder(self.camera, self.config)
        self.last_frame = None
        self.image_panel.has_image = False
        self.refresh_camera_widgets()
        self.on_rois_changed()
        self.update_status()

    def apply_settings(self):
        was_running = self.recorder.status()["running"]
        if was_running:
            self.recorder.stop()

        for name, value in self.settings_form.changed_values().items():
            try:
                self.camera.set_setting(name, value)
            except ValueError as error:
                QtWidgets.QMessageBox.warning(self, "Camera settings", str(error))
                break

        # Show what the camera really uses now.
        self.refresh_camera_widgets()
        if was_running:
            self.start_preview()

    # ----- app settings -----

    def edit_app_settings(self):
        dialog = AppSettingsDialog(self.config, self)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        # Keep the same Config object, because the recorder holds it too.
        self.config.save_folder = dialog.save_folder_edit.text()
        self.config.stack_id_file = dialog.stack_id_file_edit.text()
        self.config.default_camera = dialog.camera_combo.currentText()
        try:
            save_config(self.config)
        except OSError as error:
            QtWidgets.QMessageBox.warning(self, "App settings", str(error))
        self.save_folder_box.setText(str(self.config.save_folder))

    # ----- commands -----

    def on_rois_changed(self):
        rois = self.image_panel.get_rois()
        self.recorder.set_rois(rois)
        self.trace_panel.set_rois(rois)

    def start_preview(self):
        try:
            self.recorder.start_preview()
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, "Start live view", str(error))
        self.update_status()

    def start_recording(self):
        try:
            self.recorder.start_recording(self.image_panel.get_rois())
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, "Start recording", str(error))
        self.update_status()

    def stop(self):
        self.recorder.stop()
        self.update_status()

    # ----- polling -----

    def poll_engine(self):
        frame = self.recorder.latest_frame()
        # The display may skip frames. Do nothing if this frame is already shown.
        if frame is not None and frame is not self.last_frame:
            self.last_frame = frame
            # The camera maximum can change with the camera mode (12 or 16 bit).
            self.image_panel.set_saturation_level(self.camera.max_value)
            self.image_panel.show_frame(frame)

        frame_numbers, values = self.recorder.new_trace_samples()
        self.trace_panel.add_samples(frame_numbers, values)

        self.update_status()

    def update_status(self):
        status = self.recorder.status()
        running = status["running"]
        recording = status["recording"]

        if recording:
            self.state_label.setText("RECORDING")
            self.state_label.setStyleSheet(
                "color: white; background-color: red; font-weight: bold; padding: 4px;"
            )
        elif running:
            self.state_label.setText("Live view (not saving)")
            self.state_label.setStyleSheet("")
        else:
            self.state_label.setText("Stopped")
            self.state_label.setStyleSheet("")

        self.stack_name_label.setText(str(status["stack_name"] or "-"))
        self.frames_saved_label.setText(str(status["frames_saved"]))
        dropped = status["frames_dropped"]
        self.frames_dropped_label.setText(str(dropped))
        self.frames_dropped_label.setStyleSheet("color: red;" if dropped else "")
        self.frame_rate_label.setText(self.format_number(status["frame_rate_hz"], "Hz"))
        self.disk_free_label.setText(self.format_number(status["disk_free_gb"], "GB"))
        self.error_label.setText(f"Error: {status['error']}" if status["error"] else "")

        self.preview_button.setEnabled(not running)
        self.record_button.setEnabled(not recording)
        self.stop_button.setEnabled(running or recording)
        self.camera_combo.setEnabled(not recording)
        self.settings_form.setEnabled(not recording)
        self.apply_button.setEnabled(not recording)
        self.app_settings_button.setEnabled(not recording)

        if recording != self.is_recording:
            self.is_recording = recording
            self.image_panel.set_locked(recording)

    def format_number(self, value, unit):
        if value is None:
            return "-"
        return f"{value:.1f} {unit}"

    def closeEvent(self, event):
        self.timer.stop()
        self.recorder.close()  # stops acquisition and closes the camera
        event.accept()
