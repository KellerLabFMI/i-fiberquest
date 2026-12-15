"""Scan mode: move the galvo mirrors by hand and play standard waveforms.

Left: the live camera image, to see the laser spot move.
Right panel: board state, "Go to" and Park, waveforms with Start and Stop, a
small plot of the mirror voltages, and the laser gate switch.

This view only sends commands to the board in the engine and shows what the
board reports. The voltage limits and the laser safety are in the engine
(engine/daq.py), not here.
"""

import numpy as np
import pyqtgraph as pg
from PyQt6 import QtCore, QtWidgets

from zapmap.engine.waveforms import WAVEFORM_KINDS, make_waveform
from zapmap.gui import theme

# Points used to draw the waveform in the small plot (not what is sent to the board).
PREVIEW_RATE_FACTOR = 200


class ScanView(QtWidgets.QWidget):
    # Sent when the user wants to open the hardware settings.
    hardware_settings_requested = QtCore.pyqtSignal()

    def __init__(self, board):
        """board: the engine's board (EngineProcess.board)."""
        super().__init__()
        self.board = board
        self.last_status = None

        # Live image
        self.graphics = pg.GraphicsLayoutWidget()
        self.image_plot = self.graphics.addPlot()
        self.image_plot.setAspectLocked(True)
        self.image_plot.invertY(True)  # row 0 at the top
        self.image_item = pg.ImageItem(axisOrder="row-major")
        self.image_item.setPos(-0.5, -0.5)
        self.image_plot.addItem(self.image_item)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.graphics)
        layout.addWidget(self.build_right_panel())
        self.update_preview()

    def set_board(self, board):
        """Use the board of a new engine (after the camera was changed)."""
        self.board = board

    # ----- building -----

    def volt_spin(self, value=0.0):
        spin = QtWidgets.QDoubleSpinBox()
        spin.setRange(-10.0, 10.0)
        spin.setDecimals(3)
        spin.setSingleStep(0.05)
        spin.setSuffix(" V")
        spin.setValue(value)
        return spin

    def build_right_panel(self):
        colors = theme.ACTIVE_THEME

        # Board
        self.board_label = QtWidgets.QLabel()
        self.board_label.setWordWrap(True)
        self.board_error_label = QtWidgets.QLabel()
        self.board_error_label.setWordWrap(True)
        theme.set_style_flag(self.board_error_label, "warning", True)
        self.hardware_button = QtWidgets.QPushButton("Hardware settings...")
        theme.set_button_icon(self.hardware_button, "settings")
        self.hardware_button.clicked.connect(self.hardware_settings_requested)
        board_box = QtWidgets.QGroupBox("Board")
        board_layout = QtWidgets.QVBoxLayout(board_box)
        board_layout.addWidget(self.board_label)
        board_layout.addWidget(self.board_error_label)
        board_layout.addWidget(self.hardware_button)

        # Mirrors: go to a position, park
        self.x_spin = self.volt_spin()
        self.y_spin = self.volt_spin()
        self.go_button = QtWidgets.QPushButton("Go to")
        self.park_button = QtWidgets.QPushButton("Park")
        self.go_button.clicked.connect(self.go_to)
        self.park_button.clicked.connect(self.park)
        self.position_label = QtWidgets.QLabel()
        mirror_box = QtWidgets.QGroupBox("Mirrors")
        mirror_layout = QtWidgets.QGridLayout(mirror_box)
        mirror_layout.addWidget(QtWidgets.QLabel("X"), 0, 0)
        mirror_layout.addWidget(self.x_spin, 0, 1)
        mirror_layout.addWidget(QtWidgets.QLabel("Y"), 0, 2)
        mirror_layout.addWidget(self.y_spin, 0, 3)
        mirror_layout.addWidget(self.go_button, 1, 0, 1, 2)
        mirror_layout.addWidget(self.park_button, 1, 2, 1, 2)
        mirror_layout.addWidget(self.position_label, 2, 0, 1, 4)

        # Waveform
        self.kind_combo = QtWidgets.QComboBox()
        for kind, label in WAVEFORM_KINDS.items():
            self.kind_combo.addItem(label, kind)
        self.frequency_spin = QtWidgets.QDoubleSpinBox()
        self.frequency_spin.setRange(0.1, 5000.0)
        self.frequency_spin.setDecimals(1)
        self.frequency_spin.setSuffix(" Hz")
        self.frequency_spin.setValue(10.0)
        self.x_amplitude_spin = self.volt_spin(0.5)
        self.y_amplitude_spin = self.volt_spin(0.5)
        self.x_amplitude_spin.setMinimum(0.0)
        self.y_amplitude_spin.setMinimum(0.0)
        self.x_offset_spin = self.volt_spin()
        self.y_offset_spin = self.volt_spin()
        self.lines_spin = QtWidgets.QSpinBox()
        self.lines_spin.setRange(2, 500)
        self.lines_spin.setValue(10)
        self.lines_label = QtWidgets.QLabel("Lines")
        self.start_button = QtWidgets.QPushButton("Start scan")
        self.stop_button = QtWidgets.QPushButton("Stop scan")
        theme.set_button_icon(self.stop_button, "square")
        self.start_button.clicked.connect(self.start_scan)
        self.stop_button.clicked.connect(self.stop_scan)
        self.waveform_message = QtWidgets.QLabel()
        self.waveform_message.setWordWrap(True)
        theme.set_style_flag(self.waveform_message, "warning", True)
        for widget in (
            self.frequency_spin, self.x_amplitude_spin, self.y_amplitude_spin,
            self.x_offset_spin, self.y_offset_spin, self.lines_spin,
        ):
            widget.valueChanged.connect(self.update_preview)
        self.kind_combo.currentIndexChanged.connect(self.update_preview)

        waveform_box = QtWidgets.QGroupBox("Waveform")
        waveform_layout = QtWidgets.QGridLayout(waveform_box)
        waveform_layout.addWidget(self.kind_combo, 0, 0, 1, 4)
        waveform_layout.addWidget(QtWidgets.QLabel("Frequency"), 1, 0, 1, 2)
        waveform_layout.addWidget(self.frequency_spin, 1, 2, 1, 2)
        waveform_layout.addWidget(QtWidgets.QLabel("Amplitude (±)"), 2, 0, 1, 4)
        waveform_layout.addWidget(QtWidgets.QLabel("X"), 3, 0)
        waveform_layout.addWidget(self.x_amplitude_spin, 3, 1)
        waveform_layout.addWidget(QtWidgets.QLabel("Y"), 3, 2)
        waveform_layout.addWidget(self.y_amplitude_spin, 3, 3)
        waveform_layout.addWidget(QtWidgets.QLabel("Offset (centre)"), 4, 0, 1, 4)
        waveform_layout.addWidget(QtWidgets.QLabel("X"), 5, 0)
        waveform_layout.addWidget(self.x_offset_spin, 5, 1)
        waveform_layout.addWidget(QtWidgets.QLabel("Y"), 5, 2)
        waveform_layout.addWidget(self.y_offset_spin, 5, 3)
        waveform_layout.addWidget(self.lines_label, 6, 0, 1, 2)
        waveform_layout.addWidget(self.lines_spin, 6, 2, 1, 2)
        waveform_layout.addWidget(self.start_button, 7, 0, 1, 2)
        waveform_layout.addWidget(self.stop_button, 7, 2, 1, 2)
        waveform_layout.addWidget(self.waveform_message, 8, 0, 1, 4)

        # Small plot of the mirror voltages: limits, waveform, where the mirrors are now
        self.volt_plot = pg.PlotWidget()
        self.volt_plot.setFixedHeight(190)
        self.volt_plot.setAspectLocked(True)
        self.volt_plot.setMouseEnabled(x=False, y=False)
        self.volt_plot.hideButtons()
        self.volt_plot.setMenuEnabled(False)
        self.volt_plot.setLabel("bottom", "X (V)")
        self.volt_plot.setLabel("left", "Y (V)")
        self.limit_curve = self.volt_plot.plot(pen=pg.mkPen(colors.warning, style=QtCore.Qt.PenStyle.DashLine))
        self.path_curve = self.volt_plot.plot(pen=pg.mkPen(colors.text_dim))
        self.position_dot = self.volt_plot.plot(
            pen=None, symbol="o", symbolSize=9, symbolBrush=colors.accent, symbolPen=None
        )

        # Laser gate. Off unless this button is pressed.
        self.laser_button = QtWidgets.QPushButton("Laser gate is OFF")
        self.laser_button.setObjectName("laserButton")
        self.laser_button.setCheckable(True)
        self.laser_button.clicked.connect(self.toggle_laser)
        self.laser_note = QtWidgets.QLabel()
        self.laser_note.setWordWrap(True)
        laser_box = QtWidgets.QGroupBox("Laser")
        laser_layout = QtWidgets.QVBoxLayout(laser_box)
        laser_layout.addWidget(self.laser_button)
        laser_layout.addWidget(self.laser_note)

        panel, layout = theme.make_side_panel()
        layout.addWidget(board_box)
        layout.addWidget(mirror_box)
        layout.addWidget(waveform_box)
        layout.addWidget(self.volt_plot)
        layout.addWidget(laser_box)
        layout.addStretch()
        return panel

    # ----- commands -----

    def run(self, function, *arguments, **keyword_arguments):
        """Send one command to the board; show a problem instead of crashing."""
        try:
            function(*arguments, **keyword_arguments)
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, "Scan", str(error))
        self.refresh()

    def go_to(self):
        self.run(self.board.go_to, self.x_spin.value(), self.y_spin.value())

    def park(self):
        self.run(self.board.park)

    def waveform_parameters(self):
        return {
            "frequency_hz": self.frequency_spin.value(),
            "x_amplitude_v": self.x_amplitude_spin.value(),
            "y_amplitude_v": self.y_amplitude_spin.value(),
            "x_offset_v": self.x_offset_spin.value(),
            "y_offset_v": self.y_offset_spin.value(),
            "lines": self.lines_spin.value(),
        }

    def start_scan(self):
        self.run(self.board.start_waveform, self.kind_combo.currentData(), **self.waveform_parameters())

    def stop_scan(self):
        self.run(self.board.stop_waveform)

    def toggle_laser(self, on):
        self.run(self.board.set_laser, on)

    # ----- display -----

    def show_frame(self, frame, levels):
        """Show a camera frame with the black and white levels of image mode."""
        self.image_item.setImage(frame, autoLevels=False, levels=levels)

    def update_preview(self):
        """Draw the waveform as it is set now, and say if it breaks a limit."""
        is_raster = self.kind_combo.currentData() == "raster"
        self.lines_label.setVisible(is_raster)
        self.lines_spin.setVisible(is_raster)
        parameters = self.waveform_parameters()
        message = ""
        try:
            x, y = make_waveform(
                self.kind_combo.currentData(),
                rate_hz=parameters["frequency_hz"] * PREVIEW_RATE_FACTOR,
                **parameters,
            )
            self.path_curve.setData(x, y)
        except ValueError as error:
            self.path_curve.setData([], [])
            message = str(error)
            x = y = np.zeros(1)
        if self.last_status is not None:
            status = self.last_status
            if np.max(np.abs(x)) > status["x_limit_v"] or np.max(np.abs(y)) > status["y_limit_v"]:
                message = "This waveform goes outside the galvo limits and will be refused."
            elif parameters["frequency_hz"] > status["max_frequency_hz"]:
                message = (
                    f"Faster than the fastest waveform allowed ({status['max_frequency_hz']:g} Hz) "
                    "and will be refused."
                )
        self.waveform_message.setText(message)
        self.waveform_message.setVisible(message != "")

    def refresh(self):
        """Ask the board for its state and show it."""
        try:
            self.show_status(self.board.status())
        except Exception as error:
            self.board_error_label.setText(str(error))

    def show_status(self, status):
        first_time = self.last_status is None
        limits_changed = first_time or (
            status["x_limit_v"] != self.last_status["x_limit_v"]
            or status["y_limit_v"] != self.last_status["y_limit_v"]
            or status["max_frequency_hz"] != self.last_status["max_frequency_hz"]
        )
        self.last_status = status
        is_open = status["open"]
        scanning = status["scanning"]

        state = "connected" if is_open else "NOT connected"
        self.board_label.setText(f"{status['board']}: {state}")
        self.board_error_label.setText(status["error"])
        self.board_error_label.setVisible(status["error"] != "")

        if scanning:
            self.position_label.setText(f"Scanning: {status['waveform']}")
        else:
            self.position_label.setText(f"Now at X {status['x_v']:.3f} V, Y {status['y_v']:.3f} V")
        self.position_dot.setData([status["x_v"]], [status["y_v"]])

        if limits_changed:
            x_limit, y_limit = status["x_limit_v"], status["y_limit_v"]
            self.limit_curve.setData(
                [-x_limit, x_limit, x_limit, -x_limit, -x_limit],
                [-y_limit, -y_limit, y_limit, y_limit, -y_limit],
            )
            self.volt_plot.setRange(xRange=(-x_limit, x_limit), yRange=(-y_limit, y_limit), padding=0.08)
            for spin, limit in (
                (self.x_spin, x_limit), (self.y_spin, y_limit),
                (self.x_offset_spin, x_limit), (self.y_offset_spin, y_limit),
            ):
                spin.setRange(-limit, limit)
            self.x_amplitude_spin.setMaximum(x_limit)
            self.y_amplitude_spin.setMaximum(y_limit)
            self.update_preview()

        for widget in (self.go_button, self.park_button, self.start_button):
            widget.setEnabled(is_open)
        self.stop_button.setEnabled(is_open and scanning)

        laser_on = status["laser_on"]
        self.laser_button.setChecked(laser_on)
        self.laser_button.setText("LASER GATE IS ON (click to switch off)" if laser_on else "Laser gate is OFF")
        self.laser_button.setEnabled(is_open and (status["has_laser_gate"] or laser_on))
        if status["has_laser_gate"]:
            self.laser_note.setText(
                "The gate is switched off by this button, by Stop in the left panel, "
                "by closing the app and after any board error."
            )
        else:
            self.laser_note.setText("No laser gate line is set in the hardware settings.")
