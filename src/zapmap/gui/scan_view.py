"""Scan mode: find the fibers with the laser, and move the galvo mirrors by hand.

Left: the live camera image and, after a fiber scan, the map of the scan.
Right panel, page "Fibers": the fiber scan ("Find fibers"), its result and a
"Go to" button per fiber.
Right panel, page "Manual": "Go to" and Park, waveforms with Start and Stop, a
small plot of the mirror voltages. The laser gate switch is in the left panel
of the main window.

This view only sends commands to the board in the engine and shows what the
board reports. The voltage limits and the laser safety are in the engine
(engine/daq.py), not here.
"""

import numpy as np
import pyqtgraph as pg
from PyQt6 import QtCore, QtGui, QtWidgets

from zapmap.engine.waveforms import WAVEFORM_KINDS, make_waveform
from zapmap.gui import theme

# Points used to draw the waveform in the small plot (not what is sent to the board).
PREVIEW_RATE_FACTOR = 200


class ScanView(QtWidgets.QWidget):
    def __init__(self, board, fiber_scan):
        """board, fiber_scan: the engine's board and fiber scan (EngineProcess)."""
        super().__init__()
        self.board = board
        self.fiber_scan = fiber_scan
        self.last_status = None
        self.scan_running = False
        self.shown_result_key = None
        # The last scan that found at least one fiber. Written to the .pii of recordings.
        self.calibration_result = None

        # Live image
        self.graphics = pg.GraphicsLayoutWidget()
        self.image_plot = self.graphics.addPlot()
        self.image_plot.setAspectLocked(True)
        self.image_plot.invertY(True)  # row 0 at the top
        self.image_item = pg.ImageItem(axisOrder="row-major")
        self.image_item.setPos(-0.5, -0.5)
        self.image_plot.addItem(self.image_item)
        # Crosshair at the middle of the image. The camera region is always cut
        # from the middle of the sensor, so this is also the middle of the sensor.
        cross_pen = pg.mkPen(theme.ACTIVE_THEME.warning, width=1, style=QtCore.Qt.PenStyle.DashLine)
        self.cross_vertical = pg.InfiniteLine(angle=90, pen=cross_pen, movable=False)
        self.cross_horizontal = pg.InfiniteLine(angle=0, pen=cross_pen, movable=False)
        self.image_plot.addItem(self.cross_vertical)
        self.image_plot.addItem(self.cross_horizontal)
        self.cross_shape = None  # frame size the crosshair was placed for

        # Map of the last fiber scan, right of the image: galvo volts on both axes, one color per fiber.
        self.map_plot = self.graphics.addPlot()
        self.map_plot.setAspectLocked(True)
        self.map_plot.setLabel("bottom", "Galvo X (V)")
        self.map_plot.setLabel("left", "Galvo Y (V)")
        self.map_plot.setTitle("Fiber scan")
        self.map_item = pg.ImageItem(axisOrder="row-major")
        self.map_plot.addItem(self.map_item)
        self.map_markers = pg.ScatterPlotItem(symbol="+", size=14, pen=pg.mkPen("w", width=2))
        self.map_plot.addItem(self.map_markers)
        self.map_labels = []
        # Always there, empty until the first scan: image left, map right, same width.
        self.map_plot.setRange(xRange=(-1, 1), yRange=(-1, 1))
        self.graphics.ci.layout.setColumnStretchFactor(0, 1)
        self.graphics.ci.layout.setColumnStretchFactor(1, 1)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.graphics)
        layout.addWidget(self.build_right_panel())
        self.update_preview()

    def set_engine(self, board, fiber_scan):
        """Use the board and fiber scan of a new engine (after the camera was changed)."""
        self.board = board
        self.fiber_scan = fiber_scan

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

        manual_page = QtWidgets.QWidget()
        manual_layout = QtWidgets.QVBoxLayout(manual_page)
        manual_layout.addWidget(mirror_box)
        manual_layout.addWidget(waveform_box)
        manual_layout.addWidget(self.volt_plot)
        manual_layout.addStretch()

        self.tabs = QtWidgets.QTabWidget()
        self.tabs.addTab(self.build_fibers_page(), "Fibers")
        self.tabs.addTab(manual_page, "Manual")

        panel, layout = theme.make_side_panel()
        layout.addWidget(self.tabs, stretch=1)
        return panel

    def build_fibers_page(self):
        """The fiber scan: one button, its progress, and the fibers it found."""
        self.find_button = QtWidgets.QPushButton("Find fibers")
        self.find_button.setMinimumHeight(40)
        theme.set_button_icon(self.find_button, "crosshair")
        self.find_button.setToolTip(
            "Step the laser over a square and find where each fiber ROI lights up.\n"
            "Needs Live, one ROI per fiber and the laser at low power.\n"
            "The scan range is in Settings > Fiber scan."
        )
        self.find_button.clicked.connect(self.toggle_fiber_scan)
        self.scan_progress = QtWidgets.QProgressBar()
        self.scan_progress.setTextVisible(True)
        self.scan_message = QtWidgets.QLabel(
            "Start Live, draw one ROI per fiber, set the laser to low power, then press "
            "Find fibers."
        )
        self.scan_message.setWordWrap(True)
        self.fibers_park_button = QtWidgets.QPushButton("Park")
        self.fibers_park_button.setMinimumHeight(36)
        self.fibers_park_button.setToolTip("Send the mirrors to the park position")
        self.fibers_park_button.clicked.connect(self.park)
        self.fiber_rows = QtWidgets.QWidget()
        self.fiber_rows_layout = QtWidgets.QGridLayout(self.fiber_rows)
        self.fiber_rows_layout.setContentsMargins(0, 0, 0, 0)

        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.addWidget(self.find_button)
        layout.addWidget(self.scan_progress)
        layout.addWidget(self.scan_message)
        layout.addWidget(self.fiber_rows)
        layout.addWidget(self.fibers_park_button)
        layout.addStretch()
        return page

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

    # ----- fiber scan -----

    def toggle_fiber_scan(self):
        """The "Find fibers" button: start the scan, or stop the one that runs."""
        try:
            if self.scan_running:
                self.fiber_scan.stop()
            else:
                self.fiber_scan.start()
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, "Find fibers", str(error))
        self.refresh_fiber_scan()

    def refresh_fiber_scan(self):
        """Ask the engine how the fiber scan is going and show it."""
        try:
            self.show_fiber_scan(self.fiber_scan.status())
        except Exception as error:
            self.scan_message.setText(str(error))

    def show_fiber_scan(self, status):
        running = status["running"]
        self.scan_running = running
        self.find_button.setText(" Stop the scan" if running else " Find fibers")
        self.scan_progress.setMaximum(max(status["total"], 1))
        self.scan_progress.setValue(status["done"])
        self.scan_progress.setFormat(f"{status['phase']}  %v / %m" if status["phase"] else "")
        for widget in (self.go_button, self.park_button, self.start_button, self.fibers_park_button):
            widget.setEnabled(widget.isEnabled() and not running)

        result = status["result"]
        if status["error"]:
            self.scan_message.setText(f"Scan failed: {status['error']}")
            theme.set_style_flag(self.scan_message, "warning", True)
        elif result is not None and not running:
            self.scan_message.setText(result["message"].capitalize() + ".")
            all_found = all(fiber["found"] for fiber in result["fibers"])
            theme.set_style_flag(self.scan_message, "warning", not all_found)
        elif running:
            self.scan_message.setText("Scanning. The laser gate is open.")
            theme.set_style_flag(self.scan_message, "warning", False)
        if result is None:
            return

        # Redraw only when something new arrived.
        key = (result["time"], status["done"], running)
        if key == self.shown_result_key:
            return
        self.shown_result_key = key
        self.show_scan_map(result)
        if not running:
            self.show_fiber_rows(result)
            if any(fiber["found"] for fiber in result["fibers"]):
                self.calibration_result = result

    def fiber_color(self, index, fiber):
        return QtGui.QColor(fiber["color"] or theme.trace_color(index))

    def show_scan_map(self, result):
        """One picture of all fiber maps: each fiber in its ROI color, brighter where it lit up."""
        maps = np.asarray(result["maps"], dtype=float)
        x_values, y_values = result["x_values"], result["y_values"]
        picture = np.zeros(maps.shape[1:] + (3,))
        for index, fiber in enumerate(result["fibers"]):
            fiber_map = maps[index]
            if not np.isfinite(fiber_map).any():
                continue
            baseline = np.nanmedian(fiber_map)
            height = np.nanmax(fiber_map) - baseline
            if height <= 0:
                continue
            shape = np.clip(np.nan_to_num((fiber_map - baseline) / height, nan=0.0), 0.0, 1.0)
            color = self.fiber_color(index, fiber)
            picture += shape[:, :, None] * np.array([color.redF(), color.greenF(), color.blueF()])
        self.map_item.setImage((np.clip(picture, 0, 1) * 255).astype(np.uint8), levels=(0, 255))
        x_step = x_values[1] - x_values[0]
        y_step = y_values[1] - y_values[0]
        self.map_item.setRect(
            QtCore.QRectF(
                x_values[0] - x_step / 2, y_values[0] - y_step / 2,
                x_step * len(x_values), y_step * len(y_values),
            )
        )
        # A cross and the fiber number where each fiber was found.
        for label in self.map_labels:
            self.map_plot.removeItem(label)
        self.map_labels = []
        found = [fiber for fiber in result["fibers"] if fiber["found"] and "x_v" in fiber]
        self.map_markers.setData([fiber["x_v"] for fiber in found], [fiber["y_v"] for fiber in found])
        for fiber in found:
            label = pg.TextItem(str(fiber["number"]), color="w", anchor=(0, 1))
            label.setPos(fiber["x_v"], fiber["y_v"])
            self.map_plot.addItem(label)
            self.map_labels.append(label)
        self.map_plot.autoRange()

    def show_fiber_rows(self, result):
        """One row per fiber: number, name, the voltages found and a "Go to" button."""
        while self.fiber_rows_layout.count():
            item = self.fiber_rows_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for row, fiber in enumerate(result["fibers"]):
            name = QtWidgets.QLabel(f"{fiber['number']} {fiber['name']}")
            name.setStyleSheet(f"color: {self.fiber_color(row, fiber).name()};")
            self.fiber_rows_layout.addWidget(name, row, 0)
            if not fiber["found"]:
                missing = QtWidgets.QLabel("not found")
                theme.set_style_flag(missing, "warning", True)
                self.fiber_rows_layout.addWidget(missing, row, 1)
                continue
            x_v, y_v = fiber["x_v"], fiber["y_v"]
            self.fiber_rows_layout.addWidget(QtWidgets.QLabel(f"{x_v:.3f}, {y_v:.3f} V"), row, 1)
            go_button = QtWidgets.QPushButton("Go to")
            go_button.setToolTip("Point the mirrors at this fiber. The laser gate is not changed.")
            # x_v=..., y_v=... keep the values of this turn of the loop.
            go_button.clicked.connect(lambda checked, x_v=x_v, y_v=y_v: self.run(self.board.go_to, x_v, y_v))
            self.fiber_rows_layout.addWidget(go_button, row, 2)

    # ----- display -----

    def show_frame(self, frame, levels):
        """Show a camera frame with the black and white levels of image mode."""
        self.image_item.setImage(frame, autoLevels=False, levels=levels)
        if frame.shape != self.cross_shape:
            self.cross_shape = frame.shape
            # Pixel centres are on whole numbers, so the middle of n pixels is (n - 1) / 2.
            self.cross_vertical.setPos((frame.shape[1] - 1) / 2)
            self.cross_horizontal.setPos((frame.shape[0] - 1) / 2)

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
            self.position_label.setText(str(error))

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

        for widget in (self.go_button, self.park_button, self.start_button, self.fibers_park_button):
            widget.setEnabled(is_open)
        self.stop_button.setEnabled(is_open and scanning)
