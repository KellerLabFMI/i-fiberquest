"""Trace mode: big plot of the live traces, a bottom panel, and display controls.

The values come from the engine (raw mean of each ROI per frame). This view
keeps the last samples and draws them as they are (no dF/F in the live view).
"""

import numpy as np
import pyqtgraph as pg
from PyQt6 import QtCore, QtWidgets

from fiberquest.gui import theme
from fiberquest.gui.bottom_widgets import BOTTOM_WIDGET_TYPES
from fiberquest.gui.roi_list import RoiList

# How many samples are kept. The number shown is chosen in the right panel.
BUFFER_LENGTH = 20000
DEFAULT_SAMPLES_SHOWN = 1000


class DragOnlyViewBox(pg.ViewBox):
    """A plot area where the mouse can only drag left and right.

    The scroll wheel and the right button drag (zoom in pyqtgraph) do nothing.
    """

    def __init__(self):
        super().__init__(enableMenu=False)
        self.setMouseEnabled(x=True, y=False)

    def wheelEvent(self, event, axis=None):
        event.ignore()

    def mouseDragEvent(self, event, axis=None):
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            super().mouseDragEvent(event, axis)
        else:
            event.ignore()


class TraceView(QtWidgets.QWidget):
    # Sent when the user asks to go to image mode to draw ROIs.
    image_mode_requested = QtCore.pyqtSignal()
    # Sent when the user picks a new color for an ROI here: row, color.
    # The ROI itself belongs to the image view, which then tells everyone.
    roi_color_picked = QtCore.pyqtSignal(int, str)

    def __init__(self):
        super().__init__()
        self.roi_names = []
        self.roi_colors = []
        self.hidden_names = set()  # ROIs whose trace is not drawn (display only)
        self.curves = []
        self.frame_numbers = np.zeros(0, dtype=np.int64)
        self.values = np.zeros((0, 0), dtype=np.float64)

        # Big plot
        self.plot = pg.PlotWidget(viewBox=DragOnlyViewBox())
        self.plot.setLabel("bottom", "Frame")
        self.plot.showGrid(x=True, y=True, alpha=0.2)
        # The mouse can only drag the plot left and right, to look at older samples.
        # A double click goes back to the newest samples. The y axis follows only
        # the Y limits controls.
        self.moved_by_hand = False
        self.plot.getViewBox().sigRangeChangedManually.connect(self.on_moved_by_hand)
        self.plot.scene().sigMouseClicked.connect(self.on_plot_clicked)
        self.plot.setMenuEnabled(False)
        self.plot.hideButtons()

        # Bottom panel: one widget of each kind, shown one at a time
        self.bottom_widgets = [widget_type() for widget_type in BOTTOM_WIDGET_TYPES]
        self.bottom_combo = QtWidgets.QComboBox()
        self.bottom_stack = QtWidgets.QStackedWidget()
        for widget in self.bottom_widgets:
            self.bottom_combo.addItem(widget.title)
            self.bottom_stack.addWidget(widget)
        self.bottom_combo.currentIndexChanged.connect(self.bottom_stack.setCurrentIndex)

        bottom_header = QtWidgets.QHBoxLayout()
        bottom_header.addWidget(QtWidgets.QLabel("Online analysis"))
        bottom_header.addWidget(self.bottom_combo)
        bottom_header.addStretch()
        bottom_panel = QtWidgets.QWidget()
        bottom_layout = QtWidgets.QVBoxLayout(bottom_panel)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.addLayout(bottom_header)
        bottom_layout.addWidget(self.bottom_stack)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        # Without ROIs there is nothing to plot. Show a notice in place of the plot.
        notice_label = QtWidgets.QLabel(
            "No ROIs yet.\nTraces appear here once there is at least one ROI on the image."
        )
        notice_label.setObjectName("noticeLabel")
        notice_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        notice_button = QtWidgets.QPushButton("Add ROIs in Image mode")
        notice_button.clicked.connect(self.image_mode_requested.emit)
        notice = QtWidgets.QWidget()
        notice_layout = QtWidgets.QVBoxLayout(notice)
        notice_layout.addStretch()
        notice_layout.addWidget(notice_label)
        notice_layout.addWidget(notice_button, alignment=QtCore.Qt.AlignmentFlag.AlignCenter)
        notice_layout.addStretch()

        self.plot_stack = QtWidgets.QStackedWidget()
        self.plot_stack.addWidget(notice)
        self.plot_stack.addWidget(self.plot)

        splitter.addWidget(self.plot_stack)
        splitter.addWidget(bottom_panel)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([600, 300])  # the big plot gets two thirds at the start

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)
        layout.addWidget(self.build_right_panel())
        self.redraw()

    def build_right_panel(self):
        self.layout_combo = QtWidgets.QComboBox()
        self.layout_combo.addItems(["Overlaid", "Stacked"])
        self.samples_spin = QtWidgets.QSpinBox()
        self.samples_spin.setRange(10, BUFFER_LENGTH)
        self.samples_spin.setSingleStep(100)
        self.samples_spin.setValue(DEFAULT_SAMPLES_SHOWN)

        self.y_auto_check = QtWidgets.QCheckBox("Auto")
        self.y_auto_check.setChecked(True)
        self.y_min_spin = QtWidgets.QDoubleSpinBox()
        self.y_max_spin = QtWidgets.QDoubleSpinBox()
        for spin in (self.y_min_spin, self.y_max_spin):
            spin.setRange(-1e6, 1e6)
            spin.setDecimals(2)
            spin.setEnabled(False)
        self.y_min_spin.setValue(0)
        self.y_max_spin.setValue(3000)

        self.layout_combo.currentIndexChanged.connect(self.redraw)
        self.samples_spin.valueChanged.connect(self.redraw)
        self.y_auto_check.toggled.connect(self.on_y_auto_toggled)
        self.y_min_spin.valueChanged.connect(self.redraw)
        self.y_max_spin.valueChanged.connect(self.redraw)

        display_box = QtWidgets.QGroupBox("Trace display")
        display_form = QtWidgets.QFormLayout(display_box)
        display_form.addRow("Layout", self.layout_combo)
        display_form.addRow("Samples shown", self.samples_spin)

        y_box = QtWidgets.QGroupBox("Y limits")
        y_form = QtWidgets.QFormLayout(y_box)
        y_form.addRow(self.y_auto_check)
        y_form.addRow("Minimum", self.y_min_spin)
        y_form.addRow("Maximum", self.y_max_spin)

        # ROIs: for display only. Color and show/hide; ROIs are made in image mode.
        self.roi_list = RoiList(with_visibility=True)
        self.roi_list.color_picked.connect(self.roi_color_picked.emit)
        self.roi_list.visibility_toggled.connect(self.on_visibility_toggled)
        roi_box = QtWidgets.QGroupBox("ROIs")
        roi_layout = QtWidgets.QVBoxLayout(roi_box)
        roi_layout.addWidget(self.roi_list)

        panel, layout = theme.make_side_panel()
        layout.addWidget(display_box)
        layout.addWidget(y_box)
        layout.addWidget(roi_box, stretch=1)
        return panel

    # ----- data -----

    def set_rois(self, rois):
        """Start again with empty buffers and one curve per ROI."""
        for curve in self.curves:
            self.plot.removeItem(curve)
        self.curves = []
        self.roi_names = [roi.name for roi in rois]
        self.roi_colors = [roi.color or theme.trace_color(index) for index, roi in enumerate(rois)]
        self.roi_is_background = [roi.is_background for roi in rois]
        self.hidden_names = self.hidden_names & set(self.roi_names)  # forget deleted ROIs

        for index, roi in enumerate(rois):
            # Thin lines without smoothing: thick or smoothed lines take pyqtgraph so
            # long to draw that the display, and the simulated camera, slow down.
            curve = self.plot.plot(pen=self.trace_pen(index), name=roi.name, antialias=False)
            curve.setClipToView(True)  # only the part on screen is drawn
            curve.setVisible(roi.name not in self.hidden_names)
            self.curves.append(curve)
        self.roi_list.set_rows(
            self.roi_names,
            self.roi_colors,
            [name not in self.hidden_names for name in self.roi_names],
            numbers=[roi.number for roi in rois],
        )

        self.frame_numbers = np.zeros(0, dtype=np.int64)
        self.values = np.zeros((0, len(rois)), dtype=np.float64)
        for widget in self.bottom_widgets:
            widget.reset(self.roi_names)
        self.update_bottom_roi_display()
        # The notice if there are no ROIs, the plot otherwise.
        self.plot_stack.setCurrentIndex(1 if rois else 0)
        self.redraw()

    def trace_pen(self, index):
        """Pen of one trace: the color of its ROI; the background ROI is dashed."""
        if self.roi_is_background[index]:
            return pg.mkPen(self.roi_colors[index], style=QtCore.Qt.PenStyle.DashLine)
        return pg.mkPen(self.roi_colors[index], width=1)

    def set_roi_colors(self, colors):
        """New colors for the same ROIs. The traces drawn so far are kept."""
        self.roi_colors = list(colors)
        for index, curve in enumerate(self.curves):
            curve.setPen(self.trace_pen(index))
            self.roi_list.set_row_color(index, self.roi_colors[index])
        self.update_bottom_roi_display()

    def update_bottom_roi_display(self):
        for widget in self.bottom_widgets:
            widget.set_roi_display(self.roi_colors, self.hidden_names)

    def set_camera_offset(self, offset):
        for widget in self.bottom_widgets:
            widget.set_camera_offset(offset)

    def add_stim_events(self, events):
        """Stimulations that started: a list of (frame_number, power)."""
        if events:
            for widget in self.bottom_widgets:
                widget.add_stim_events(events)

    def on_visibility_toggled(self, row, visible):
        """Show or hide one trace. The ROI is still measured and saved."""
        name = self.roi_names[row]
        if visible:
            self.hidden_names.discard(name)
        else:
            self.hidden_names.add(name)
        self.curves[row].setVisible(visible)
        self.update_bottom_roi_display()
        self.redraw()

    def add_samples(self, frame_numbers, values):
        """Add new samples. values has one row per frame and one column per ROI."""
        frame_numbers = np.asarray(frame_numbers)
        values = np.asarray(values)
        if len(frame_numbers) == 0:
            return
        if values.ndim != 2 or values.shape[1] != len(self.curves):
            # Samples made with an older ROI list. Skip them.
            return

        # A lower frame number means the camera was started again: start again too.
        if len(self.frame_numbers) > 0 and frame_numbers[0] <= self.frame_numbers[-1]:
            self.frame_numbers = self.frame_numbers[:0]
            self.values = self.values[:0]
            for widget in self.bottom_widgets:
                widget.reset(self.roi_names)

        self.frame_numbers = np.concatenate([self.frame_numbers, frame_numbers])
        self.values = np.concatenate([self.values, values])
        self.frame_numbers = self.frame_numbers[-BUFFER_LENGTH:]
        self.values = self.values[-BUFFER_LENGTH:]

        for widget in self.bottom_widgets:
            widget.add_samples(frame_numbers, values)
        self.redraw()

    # ----- display -----

    def on_y_auto_toggled(self, auto):
        self.y_min_spin.setEnabled(not auto)
        self.y_max_spin.setEnabled(not auto)
        self.redraw()

    def on_moved_by_hand(self):
        self.moved_by_hand = True
        self.redraw()

    def on_plot_clicked(self, event):
        """Double click: the x axis goes back to the newest samples."""
        if event.double():
            self.moved_by_hand = False
            self.redraw()

    def redraw(self):
        """Draw the last samples with the settings of the right panel."""
        stacked = self.layout_combo.currentText() == "Stacked"

        n_shown = self.samples_spin.value()
        # After a drag, all kept samples are drawn so that older ones can be seen.
        n_drawn = len(self.frame_numbers) if self.moved_by_hand else n_shown
        x = self.frame_numbers[-n_drawn:]
        y = self.values[-n_drawn:]

        # Stacked: move each visible trace up by a fixed step, first ROI on top.
        shown = [index for index, name in enumerate(self.roi_names) if name not in self.hidden_names]
        step = 0.0
        if stacked and shown and np.isfinite(y[:, shown]).any():
            step = 1.1 * np.nanmax(np.nanmax(y[:, shown], axis=0) - np.nanmin(y[:, shown], axis=0))
        for position, index in enumerate(shown):
            self.curves[index].setData(x, y[:, index] + (len(shown) - 1 - position) * step)

        label = "Mean of ROI (raw counts)"
        if stacked:
            label += ", stacked with an offset"
        self.plot.setLabel("left", label)

        # The x axis is always as wide as "Samples shown". After a start the traces
        # fill it from the left; once it is full, it scrolls.
        if self.moved_by_hand:
            pass  # keep the place the user dragged to
        elif len(x) < n_shown:
            first = x[0] if len(x) > 0 else 1
            self.plot.setXRange(first, first + n_shown - 1, padding=0)
        else:
            self.plot.setXRange(x[-1] - n_shown + 1, x[-1], padding=0)

        if self.y_auto_check.isChecked():
            self.plot.enableAutoRange(axis="y")
        else:
            self.plot.setYRange(self.y_min_spin.value(), self.y_max_spin.value(), padding=0)
