"""Scan mode: find the fibers with the laser, and move the galvo mirrors by hand.

Left: the live camera image and, after a fiber scan, the map of the scan.
Right panel, page "Fibers": the fiber scan ("Find fibers"), its result and a
"Go to" button per fiber.
Right panel, page "Manual": where the mirrors are now, "Move to" and Park.
The laser gate switch is in the left panel of the main window.

This view only sends commands to the board in the engine and shows what the
board reports. The voltage limits and the laser safety are in the engine
(engine/daq.py), not here.
"""

import numpy as np
import pyqtgraph as pg
from PyQt6 import QtCore, QtGui, QtWidgets

from fiberquest.gui import theme


class ScanView(QtWidgets.QWidget):
    # A fiber scan ended and found at least one fiber.
    scan_finished = QtCore.pyqtSignal()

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
        cross_pen = pg.mkPen(theme.ACTIVE_THEME.plot_axis, width=1, style=QtCore.Qt.PenStyle.DashLine)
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
        # Where the mirrors point now: a ring on the map.
        self.position_marker = pg.ScatterPlotItem(
            symbol="o", size=12, brush=None, pen=pg.mkPen(theme.ACTIVE_THEME.laser, width=2)
        )
        self.map_plot.addItem(self.position_marker)
        # Always there, empty until the first scan: image left, map right, same width.
        self.map_plot.setRange(xRange=(-1, 1), yRange=(-1, 1))
        self.graphics.ci.layout.setColumnStretchFactor(0, 1)
        self.graphics.ci.layout.setColumnStretchFactor(1, 1)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.graphics)
        layout.addWidget(self.build_right_panel())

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
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.addTab(self.build_fibers_page(), "Fibers")
        self.tabs.addTab(self.build_manual_page(), "Manual")
        panel, layout = theme.make_side_panel()
        layout.addWidget(self.tabs, stretch=1)
        return panel

    def build_manual_page(self):
        """Move the mirrors by hand: where they are now, where to move them, Park."""
        # Where the mirrors are now. Not editable.
        self.x_now = QtWidgets.QLineEdit()
        self.y_now = QtWidgets.QLineEdit()
        for field in (self.x_now, self.y_now):
            field.setReadOnly(True)
            field.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            field.setObjectName("readOnlyField")
        # Where to move them.
        self.x_spin = self.volt_spin()
        self.y_spin = self.volt_spin()
        self.go_button = QtWidgets.QPushButton("Move to")
        theme.set_button_icon(self.go_button, "move")
        self.go_button.setToolTip("Move the mirrors to the X and Y voltages above")
        self.park_button = QtWidgets.QPushButton("Park")
        theme.set_button_icon(self.park_button, "circle-parking")
        self.park_button.setMinimumHeight(36)
        self.park_button.setToolTip("Send the mirrors to the park position")
        self.go_button.clicked.connect(self.go_to)
        self.park_button.clicked.connect(self.park)
        self.manual_message = QtWidgets.QLabel()
        self.manual_message.setWordWrap(True)
        theme.set_style_flag(self.manual_message, "error", True)

        grid = QtWidgets.QGridLayout()
        grid.addWidget(QtWidgets.QLabel("X"), 0, 1, QtCore.Qt.AlignmentFlag.AlignHCenter)
        grid.addWidget(QtWidgets.QLabel("Y"), 0, 2, QtCore.Qt.AlignmentFlag.AlignHCenter)
        grid.addWidget(QtWidgets.QLabel("Now"), 1, 0)
        grid.addWidget(self.x_now, 1, 1)
        grid.addWidget(self.y_now, 1, 2)
        grid.addWidget(QtWidgets.QLabel("Target"), 2, 0)
        grid.addWidget(self.x_spin, 2, 1)
        grid.addWidget(self.y_spin, 2, 2)
        grid.addWidget(self.go_button, 3, 1, 1, 2)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)

        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.addLayout(grid)
        layout.addWidget(self.manual_message)
        layout.addSpacing(12)
        layout.addWidget(self.park_button)
        layout.addStretch()
        return page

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
        theme.set_button_icon(self.fibers_park_button, "circle-parking")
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
        theme.set_style_flag(self.find_button, "running", running)
        self.scan_progress.setMaximum(max(status["total"], 1))
        self.scan_progress.setValue(status["done"])
        self.scan_progress.setFormat(f"{status['phase']}  %v / %m" if status["phase"] else "")
        for widget in (self.go_button, self.park_button, self.fibers_park_button):
            widget.setEnabled(widget.isEnabled() and not running)

        result = status["result"]
        if status["error"]:
            self.scan_message.setText(f"Scan failed: {status['error']}")
            theme.set_style_flag(self.scan_message, "warning", False)
            theme.set_style_flag(self.scan_message, "error", True)
        elif result is not None and not running:
            self.scan_message.setText(result["message"].capitalize() + ".")
            all_found = all(fiber["found"] for fiber in result["fibers"])
            theme.set_style_flag(self.scan_message, "error", False)
            theme.set_style_flag(self.scan_message, "warning", not all_found)
        elif running:
            self.scan_message.setText("Scanning. The laser gate is open.")
            theme.set_style_flag(self.scan_message, "warning", False)
            theme.set_style_flag(self.scan_message, "error", False)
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
                is_new = self.calibration_result is None or self.calibration_result["time"] != result["time"]
                self.calibration_result = result
                if is_new:
                    self.scan_finished.emit()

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

    def refresh(self):
        """Ask the board for its state and show it."""
        try:
            self.show_status(self.board.status())
        except Exception as error:
            self.manual_message.setText(str(error))
            self.manual_message.show()

    def show_status(self, status):
        """Show what the board reports: where the mirrors are, and what can be pressed."""
        limits_changed = self.last_status is None or (
            status["x_limit_v"] != self.last_status["x_limit_v"]
            or status["y_limit_v"] != self.last_status["y_limit_v"]
        )
        self.last_status = status
        self.x_now.setText(f"{status['x_v']:.3f} V")
        self.y_now.setText(f"{status['y_v']:.3f} V")
        self.position_marker.setData([status["x_v"]], [status["y_v"]])
        self.manual_message.setText(status["error"])
        self.manual_message.setVisible(status["error"] != "")
        if limits_changed:
            self.x_spin.setRange(-status["x_limit_v"], status["x_limit_v"])
            self.y_spin.setRange(-status["y_limit_v"], status["y_limit_v"])
        for widget in (self.go_button, self.park_button, self.fibers_park_button):
            widget.setEnabled(status["open"])
