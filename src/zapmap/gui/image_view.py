"""Image mode: camera image with the ROI circles, and a right panel with
contrast, histogram, saturation warning and the ROI list.

Coordinates: the image array is (height, width), so image[row, column].
On screen x is the column and y is the row, with row 0 at the top.
The image is shifted by half a pixel so that the centre of pixel
(row, column) is exactly at x = column, y = row. A Roi with x = 10, y = 20
is therefore drawn centred on pixel image[20, 10].
"""

import pyqtgraph as pg
from PyQt6 import QtCore, QtWidgets

from zapmap.engine.files import load_rois, save_rois
from zapmap.engine.traces import Roi
from zapmap.gui import theme
from zapmap.gui.roi_list import RoiList

BACKGROUND_NAME = "background"
DEFAULT_RADIUS = 20.0
ROI_FILE_FILTER = "ROI files (*.csv)"


class ImageView(QtWidgets.QWidget):
    # Sent whenever an ROI is added, deleted, renamed, moved, resized or loaded.
    rois_changed = QtCore.pyqtSignal()
    # Sent when only the color of an ROI changed (nothing to recompute).
    roi_colors_changed = QtCore.pyqtSignal()

    def __init__(self):
        super().__init__()
        # One pg.CircleROI per ROI, in the same order as the rows of the list.
        # Each circle has .roi_name, .roi_color, .is_background and .label (the text
        # on the image).
        self.circles = []
        self.selected_circle = None
        self.locked = False
        self.saturation_level = 65535

        # Image
        self.graphics = pg.GraphicsLayoutWidget()
        self.image_plot = self.graphics.addPlot()
        self.image_plot.setAspectLocked(True)
        self.image_plot.invertY(True)  # row 0 at the top
        self.image_item = pg.ImageItem(axisOrder="row-major")
        self.image_item.setPos(-0.5, -0.5)  # pixel centres on whole numbers
        self.image_plot.addItem(self.image_item)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.graphics)
        layout.addWidget(self.build_right_panel())

    def build_right_panel(self):
        colors = theme.ACTIVE_THEME

        # Contrast: automatic, or minimum and maximum set by hand
        self.auto_check = QtWidgets.QCheckBox("Auto (every frame)")
        self.auto_check.setChecked(True)
        self.auto_check.toggled.connect(self.on_auto_toggled)
        self.min_slider, self.min_spin = self.make_level_controls()
        self.max_slider, self.max_spin = self.make_level_controls()
        # The maximum (white) is always at least 1 above the minimum (black).
        # Moving one level past the other pushes the other one along.
        self.min_spin.valueChanged.connect(self.keep_max_above_min)
        self.max_spin.valueChanged.connect(self.keep_min_below_max)
        self.set_level_controls(0, self.saturation_level)

        # Small histogram of the image, with the current levels marked
        self.histogram_plot = pg.PlotWidget()
        self.histogram_plot.setFixedHeight(110)
        self.histogram_plot.setMouseEnabled(x=False, y=False)
        self.histogram_plot.setMenuEnabled(False)
        self.histogram_plot.hideButtons()
        self.histogram_plot.getPlotItem().hideAxis("left")
        self.histogram_plot.setLogMode(y=True)  # the dark background has most pixels
        self.histogram_curve = self.histogram_plot.plot(pen=pg.mkPen(colors.accent))
        self.levels_region = pg.LinearRegionItem(
            movable=False,
            brush=theme.see_through_brush(colors.accent),
            pen=pg.mkPen(colors.selected_roi),
        )
        self.histogram_plot.addItem(self.levels_region)

        self.saturation_label = QtWidgets.QLabel("No image yet")
        self.saturation_label.setWordWrap(True)

        contrast_box = QtWidgets.QGroupBox("Contrast")
        contrast_layout = QtWidgets.QGridLayout(contrast_box)
        contrast_layout.addWidget(self.auto_check, 0, 0, 1, 3)
        contrast_layout.addWidget(QtWidgets.QLabel("Min"), 1, 0)
        contrast_layout.addWidget(self.min_slider, 1, 1)
        contrast_layout.addWidget(self.min_spin, 1, 2)
        contrast_layout.addWidget(QtWidgets.QLabel("Max"), 2, 0)
        contrast_layout.addWidget(self.max_slider, 2, 1)
        contrast_layout.addWidget(self.max_spin, 2, 2)
        contrast_layout.addWidget(self.histogram_plot, 3, 0, 1, 3)
        contrast_layout.addWidget(self.saturation_label, 4, 0, 1, 3)

        # ROI list and buttons
        self.roi_list = RoiList()
        self.roi_list.currentRowChanged.connect(self.on_list_row_changed)
        self.roi_list.color_picked.connect(self.set_roi_color)
        self.add_button = QtWidgets.QPushButton("Add")
        self.add_background_button = QtWidgets.QPushButton("Add background")
        self.rename_button = QtWidgets.QPushButton("Rename")
        self.delete_button = QtWidgets.QPushButton("Delete")
        self.save_button = QtWidgets.QPushButton("Save")
        self.load_button = QtWidgets.QPushButton("Load")
        theme.set_button_icon(self.add_button, "plus")
        theme.set_button_icon(self.add_background_button, "circle-dashed")
        theme.set_button_icon(self.rename_button, "pencil")
        theme.set_button_icon(self.delete_button, "trash-2")
        theme.set_button_icon(self.save_button, "save")
        theme.set_button_icon(self.load_button, "folder-open")
        self.add_button.clicked.connect(self.add_fiber_roi)
        self.add_background_button.clicked.connect(self.add_background_roi)
        self.rename_button.clicked.connect(self.rename_selected)
        self.delete_button.clicked.connect(self.delete_selected)
        self.save_button.clicked.connect(self.save_to_file)
        self.load_button.clicked.connect(self.load_from_file)

        roi_box = QtWidgets.QGroupBox("ROIs")
        roi_layout = QtWidgets.QGridLayout(roi_box)
        roi_layout.addWidget(self.roi_list, 0, 0, 1, 2)
        roi_layout.addWidget(self.add_button, 1, 0)
        roi_layout.addWidget(self.add_background_button, 1, 1)
        roi_layout.addWidget(self.rename_button, 2, 0)
        roi_layout.addWidget(self.delete_button, 2, 1)
        roi_layout.addWidget(self.save_button, 3, 0)
        roi_layout.addWidget(self.load_button, 3, 1)

        panel, layout = theme.make_side_panel()
        layout.addWidget(contrast_box)
        layout.addWidget(roi_box, stretch=1)
        return panel

    # ----- contrast -----

    def make_level_controls(self):
        """A slider and a number box that always show the same value."""
        slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        spin = QtWidgets.QSpinBox()
        slider.setEnabled(False)
        spin.setEnabled(False)
        slider.valueChanged.connect(spin.setValue)
        spin.valueChanged.connect(slider.setValue)
        spin.valueChanged.connect(self.on_level_changed)
        return slider, spin

    def set_level_controls(self, minimum, maximum):
        """Show these levels in the sliders without changing the image."""
        minimum = min(max(int(minimum), 0), self.saturation_level - 1)
        maximum = min(max(int(maximum), minimum + 1), self.saturation_level)
        for widget in (self.min_slider, self.min_spin, self.max_slider, self.max_spin):
            widget.blockSignals(True)
        for widget in (self.min_slider, self.min_spin):
            widget.setRange(0, self.saturation_level - 1)
        for widget in (self.max_slider, self.max_spin):
            widget.setRange(1, self.saturation_level)
        self.min_slider.setValue(int(minimum))
        self.min_spin.setValue(int(minimum))
        self.max_slider.setValue(int(maximum))
        self.max_spin.setValue(int(maximum))
        for widget in (self.min_slider, self.min_spin, self.max_slider, self.max_spin):
            widget.blockSignals(False)

    def keep_max_above_min(self, minimum):
        if self.max_spin.value() <= minimum:
            self.max_spin.setValue(minimum + 1)

    def keep_min_below_max(self, maximum):
        if self.min_spin.value() >= maximum:
            self.min_spin.setValue(maximum - 1)

    def on_auto_toggled(self, auto):
        for widget in (self.min_slider, self.min_spin, self.max_slider, self.max_spin):
            widget.setEnabled(not auto)
        if not auto:
            self.on_level_changed()

    def on_level_changed(self):
        if self.auto_check.isChecked():
            return
        levels = [self.min_spin.value(), self.max_spin.value()]
        self.image_item.setLevels(levels)
        self.levels_region.setRegion(levels)

    def set_saturation_level(self, level):
        """Pixel value at which the camera is saturated."""
        if level != self.saturation_level:
            self.saturation_level = level
            self.set_level_controls(self.min_spin.value(), self.max_spin.value())

    def show_frame(self, frame):
        auto = self.auto_check.isChecked()
        self.image_item.setImage(frame, autoLevels=auto)
        if auto:
            # Show the levels pyqtgraph chose, so they are the start for manual changes.
            minimum, maximum = self.image_item.getLevels()
            self.set_level_controls(minimum, maximum)
            self.levels_region.setRegion([minimum, maximum])

        bin_centres, counts = self.image_item.getHistogram()
        if bin_centres is not None:
            self.histogram_curve.setData(bin_centres, counts + 1)  # + 1 for the log axis

        brightest = int(frame.max())
        if brightest >= self.saturation_level:
            self.saturation_label.setText(
                f"SATURATED: brightest pixel {brightest} (maximum {self.saturation_level})"
            )
        else:
            self.saturation_label.setText(
                f"Brightest pixel {brightest} (maximum {self.saturation_level})"
            )
        theme.set_style_flag(self.saturation_label, "warning", brightest >= self.saturation_level)

    # ----- ROIs -----

    def get_rois(self):
        """Return the circles as a list of engine Roi objects."""
        rois = []
        for circle in self.circles:
            # CircleROI stores the top left corner and the size of its bounding box.
            radius = circle.size().x() / 2
            x = circle.pos().x() + radius
            y = circle.pos().y() + radius
            rois.append(
                Roi(
                    name=circle.roi_name,
                    x=float(x),
                    y=float(y),
                    radius=float(radius),
                    is_background=circle.is_background,
                    color=circle.roi_color,
                )
            )
        return rois

    def set_rois(self, rois):
        """Replace all circles by the given list of Roi objects."""
        for circle in self.circles:
            self.image_plot.removeItem(circle)
        self.circles = []
        self.selected_circle = None
        for roi in rois:
            self.add_circle(roi)
        self.refresh_list()
        self.rois_changed.emit()

    def add_circle(self, roi):
        top_left = (roi.x - roi.radius, roi.y - roi.radius)
        size = (2 * roi.radius, 2 * roi.radius)
        circle = pg.CircleROI(top_left, size)
        circle.roi_name = roi.name
        circle.is_background = roi.is_background
        circle.roi_color = roi.color or self.default_color(roi.is_background)
        circle.setPen(self.normal_pen(circle))
        # Needed so that a click on the circle selects it.
        circle.setAcceptedMouseButtons(QtCore.Qt.MouseButton.LeftButton)
        circle.sigClicked.connect(self.on_circle_clicked)
        circle.sigRegionChangeStarted.connect(self.select_circle)
        circle.sigRegionChangeFinished.connect(self.on_circle_moved)

        circle.label = pg.TextItem(roi.name, color=circle.roi_color, anchor=(0, 1))
        circle.label.setParentItem(circle)

        self.image_plot.addItem(circle)
        self.circles.append(circle)
        self.apply_lock(circle)
        return circle

    def refresh_list(self):
        """Make the rows of the list match the circles."""
        self.roi_list.set_rows(
            [circle.roi_name for circle in self.circles],
            [circle.roi_color for circle in self.circles],
        )
        if self.selected_circle is None:
            self.roi_list.setCurrentRow(-1)
        else:
            self.roi_list.setCurrentRow(self.circles.index(self.selected_circle))

    def default_color(self, is_background):
        """Color of a new ROI: the first trace color that no other ROI uses yet."""
        if is_background:
            return theme.ACTIVE_THEME.background_roi
        used = [circle.roi_color for circle in self.circles]
        for color in theme.ACTIVE_THEME.trace_colors:
            if color not in used:
                return color
        return theme.trace_color(len(self.circles))

    def normal_pen(self, circle):
        """Pen of a circle that is not selected: its own color."""
        return pg.mkPen(circle.roi_color, width=2)

    def selected_pen(self, circle):
        """The selected circle keeps its color and is drawn thicker."""
        return pg.mkPen(circle.roi_color, width=4)

    def set_roi_color(self, row, color):
        """Change the color of one ROI (from the color button of its row)."""
        circle = self.circles[row]
        circle.roi_color = color
        circle.label.setColor(color)
        if circle is self.selected_circle:
            circle.setPen(self.selected_pen(circle))
        else:
            circle.setPen(self.normal_pen(circle))
        self.roi_list.set_row_color(row, color)
        self.roi_colors_changed.emit()

    def image_centre(self):
        image = self.image_item.image
        if image is None:
            return 100.0, 100.0
        height, width = image.shape[:2]
        return width / 2, height / 2

    def roi_names(self):
        return [circle.roi_name for circle in self.circles]

    def next_fiber_name(self):
        number = 1
        while f"fiber{number}" in self.roi_names():
            number += 1
        return f"fiber{number}"

    def add_fiber_roi(self):
        x, y = self.image_centre()
        roi = Roi(name=self.next_fiber_name(), x=x, y=y, radius=DEFAULT_RADIUS)
        circle = self.add_circle(roi)
        self.refresh_list()
        self.select_circle(circle)
        self.rois_changed.emit()

    def add_background_roi(self):
        for circle in self.circles:
            if circle.is_background:
                QtWidgets.QMessageBox.information(
                    self, "Background ROI", "There is already a background ROI."
                )
                return
        x, y = self.image_centre()
        roi = Roi(name=BACKGROUND_NAME, x=x, y=y, radius=DEFAULT_RADIUS, is_background=True)
        circle = self.add_circle(roi)
        self.refresh_list()
        self.select_circle(circle)
        self.rois_changed.emit()

    def rename_selected(self):
        if self.selected_circle is None:
            return
        new_name, ok = QtWidgets.QInputDialog.getText(
            self, "Rename ROI", "New name:", text=self.selected_circle.roi_name
        )
        if ok:
            self.rename_circle(self.selected_circle, new_name.strip())

    def rename_circle(self, circle, new_name):
        if new_name == circle.roi_name:
            return
        if new_name == "" or new_name in self.roi_names():
            QtWidgets.QMessageBox.warning(
                self, "Rename ROI", "The name must not be empty or already used."
            )
            return
        circle.roi_name = new_name
        circle.label.setText(new_name)
        self.roi_list.set_row_name(self.circles.index(circle), new_name)
        self.rois_changed.emit()

    def delete_selected(self):
        circle = self.selected_circle
        if circle is None:
            return
        row = self.circles.index(circle)
        self.selected_circle = None
        self.circles.remove(circle)
        self.image_plot.removeItem(circle)
        self.refresh_list()
        self.rois_changed.emit()

    # ----- selection: the list row and the circle always agree -----

    def on_circle_clicked(self, circle, event):
        self.select_circle(circle)

    def on_circle_moved(self, circle):
        self.rois_changed.emit()

    def on_list_row_changed(self, row):
        if 0 <= row < len(self.circles):
            self.select_circle(self.circles[row])

    def select_circle(self, circle):
        if circle is self.selected_circle:
            return
        if self.selected_circle is not None:
            self.selected_circle.setPen(self.normal_pen(self.selected_circle))
        self.selected_circle = circle
        circle.setPen(self.selected_pen(circle))
        self.roi_list.setCurrentRow(self.circles.index(circle))

    # ----- lock while recording -----

    def set_locked(self, locked):
        """Locked ROIs cannot be moved, resized, added, renamed or deleted."""
        self.locked = locked
        for circle in self.circles:
            self.apply_lock(circle)
        self.add_button.setEnabled(not locked)
        self.add_background_button.setEnabled(not locked)
        self.rename_button.setEnabled(not locked)
        self.delete_button.setEnabled(not locked)
        self.load_button.setEnabled(not locked)

    def apply_lock(self, circle):
        circle.translatable = not self.locked
        circle.resizable = not self.locked
        for handle in circle.getHandles():
            handle.setVisible(not self.locked)

    # ----- ROI files -----

    def save_to_file(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save ROIs", "", ROI_FILE_FILTER)
        if not path:
            return
        try:
            save_rois(path, self.get_rois())
        except (OSError, ValueError) as error:
            QtWidgets.QMessageBox.warning(self, "Save ROIs", str(error))

    def load_from_file(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Load ROIs", "", ROI_FILE_FILTER)
        if not path:
            return
        try:
            rois = load_rois(path)
        except (OSError, ValueError, KeyError) as error:
            QtWidgets.QMessageBox.warning(self, "Load ROIs", str(error))
            return
        self.set_rois(rois)
