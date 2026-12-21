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

from fiberquest.engine import fiber_sets
from fiberquest.engine.config import Config
from fiberquest.engine.traces import Roi, number_rois
from labstyle import COLOR, SIZE, Panel, StatusDot, set_kind

from fiberquest.gui.parts import (
    icon,
    dashed_pen,
    default_roi_color,
    field,
    numbers_label,
    see_through,
    side_column,
    solid_pen,
)
from fiberquest.gui.roi_list import RoiList

DEFAULT_RADIUS = 20.0
# Width of the number boxes of the contrast, the same as in labstyle's SliderWithBox.
LEVEL_BOX_WIDTH = 96
NO_FIBER_SET = "(none)"


class ImageView(QtWidgets.QWidget):
    # Sent whenever an ROI is added, deleted, renamed, moved, resized or loaded.
    rois_changed = QtCore.pyqtSignal()
    # Sent when only the color of an ROI changed (nothing to recompute).
    roi_colors_changed = QtCore.pyqtSignal()
    # Sent when another fiber set is in use: its name, "" for none.
    fiber_set_changed = QtCore.pyqtSignal(str)
    # The user unlocked the ROIs that were locked after a fiber scan.
    scan_lock_released = QtCore.pyqtSignal()

    def __init__(self, fiber_set_folder=None):
        super().__init__()
        # Folder with the saved fiber sets.
        self.fiber_set_folder = fiber_set_folder or Config("", "").fiber_set_folder
        self.fiber_set_name = ""  # the set in use, "" for none
        self.modified = False  # the ROIs differ from the saved set
        self.drag_start = {}
        self.moving_all = False
        # One pg.CircleROI per ROI, in the same order as the rows of the list.
        # Each circle has .roi_number, .roi_name, .roi_color, .is_background and .label (the text
        # on the image).
        self.circles = []
        self.selected_circle = None
        self.locked = False  # no ROI can be changed: a recording runs or a fiber scan was done
        self.recording_locked = False
        self.scan_locked = False
        # Corner of the camera region on the sensor and the binning: (x, y, binning).
        # Fiber sets are kept in sensor pixels; None keeps them in image pixels.
        self.region = None
        self.saturation_level = 65535

        # Image
        self.graphics = pg.GraphicsLayoutWidget()
        self.image_plot = self.graphics.addPlot()
        self.image_plot.setAspectLocked(True)
        self.image_plot.invertY(True)  # row 0 at the top
        self.image_item = pg.ImageItem(axisOrder="row-major")
        self.image_item.setPos(-0.5, -0.5)  # pixel centres on whole numbers
        self.image_plot.addItem(self.image_item)
        # In full frame: the region an experiment records, as a dashed rectangle.
        self.recorded_region_item = QtWidgets.QGraphicsRectItem()
        self.recorded_region_item.setPen(dashed_pen())
        self.recorded_region_item.setVisible(False)
        self.image_plot.addItem(self.recorded_region_item)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SIZE["gap"])
        layout.addWidget(self.graphics)
        layout.addWidget(self.build_right_panel())
        self.refresh_fiber_set_combo()
        self.rois_changed.connect(self.set_modified)
        self.roi_colors_changed.connect(self.set_modified)

    def build_right_panel(self):
        column, layout = side_column()
        layout.addWidget(self.build_contrast_panel())
        layout.addWidget(self.build_roi_panel(), stretch=1)
        return column

    def build_contrast_panel(self):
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
        self.histogram_curve = self.histogram_plot.plot(pen=solid_pen("text_secondary"))
        self.levels_region = pg.LinearRegionItem(
            movable=False,
            brush=see_through("text_secondary"),
            pen=solid_pen("text"),
        )
        self.histogram_plot.addItem(self.levels_region)

        # Is the camera saturated: a dot with a word, and the brightest pixel as a number.
        self.saturated = None  # what the dot shows now: None (no image yet), True or False
        self.saturation_dot = StatusDot("idle", "No image yet")
        self.brightest_label = numbers_label()

        min_row = QtWidgets.QHBoxLayout()
        min_row.addWidget(self.min_slider, stretch=1)
        min_row.addWidget(self.min_spin)
        max_row = QtWidgets.QHBoxLayout()
        max_row.addWidget(self.max_slider, stretch=1)
        max_row.addWidget(self.max_spin)
        panel = Panel("Contrast")
        panel.body.addWidget(self.auto_check)
        panel.body.addLayout(field("Black level (counts)", min_row))
        panel.body.addLayout(field("White level (counts)", max_row))
        panel.body.addWidget(self.histogram_plot)
        panel.body.addWidget(self.saturation_dot)
        panel.body.addWidget(self.brightest_label)
        return panel

    def build_roi_panel(self):
        # ROI list and buttons
        self.roi_list = RoiList(editable_names=True)
        self.roi_list.name_edited.connect(self.on_name_edited)
        self.roi_list.current_row_changed.connect(self.on_list_row_changed)
        self.roi_list.color_picked.connect(self.set_roi_color)
        self.add_button = QtWidgets.QPushButton("Add ROI")
        self.add_button.setIcon(icon("plus"))
        self.rename_button = QtWidgets.QPushButton("Rename")
        self.rename_button.setIcon(icon("pencil-simple"))
        self.delete_button = QtWidgets.QPushButton("Remove")
        self.delete_button.setIcon(icon("trash"))
        self.add_button.setToolTip("Add an ROI at the middle of the image")
        self.rename_button.setToolTip("Type a new name for the selected ROI")
        self.delete_button.setToolTip("Take the selected ROI off the image")
        # Fiber set: the dropdown chooses a saved set. Under it three buttons:
        # new set from the ROIs on the image, save to the set in use, delete it.
        self.fiber_set_combo = QtWidgets.QComboBox()
        self.fiber_set_combo.activated.connect(self.on_fiber_set_chosen)
        self.new_set_button = QtWidgets.QPushButton("New")
        self.new_set_button.setIcon(icon("plus"))
        self.new_set_button.setToolTip("New fiber set from the ROIs on the image")
        self.new_set_button.clicked.connect(self.save_as_new_fiber_set)
        self.save_button = QtWidgets.QPushButton("Save")
        self.save_button.setIcon(icon("floppy-disk"))
        self.save_button.setToolTip("Save the ROIs to this fiber set")
        self.save_button.clicked.connect(self.save_fiber_set)
        # Deleting a saved set cannot be undone: a danger button.
        self.delete_set_button = QtWidgets.QPushButton("Delete")
        self.delete_set_button.setIcon(icon("trash", "on_error"))
        set_kind(self.delete_set_button, "danger")
        self.delete_set_button.setToolTip("Delete this fiber set")
        self.delete_set_button.clicked.connect(self.delete_fiber_set)
        self.modified_label = StatusDot("warning", "Changed, not saved")
        self.modified_label.setVisible(False)
        # Shown while the ROIs are locked after a fiber scan.
        self.unlock_button = QtWidgets.QPushButton("Unlock the ROIs")
        self.unlock_button.setIcon(icon("lock-open"))
        self.unlock_button.setToolTip(
            "The ROIs are locked because the fiber scan was made with them. After unlocking, "
            "'Find fibers' has to be run again before a protocol can start."
        )
        self.unlock_button.setVisible(False)
        self.unlock_button.clicked.connect(self.release_scan_lock)
        self.move_all_check = QtWidgets.QCheckBox("Move together")
        self.move_all_check.setToolTip("Dragging one ROI moves all of them by the same amount")
        self.add_button.clicked.connect(self.add_fiber_roi)
        self.rename_button.clicked.connect(self.rename_selected)
        self.delete_button.clicked.connect(self.delete_selected)

        set_row = QtWidgets.QHBoxLayout()
        for button in (self.new_set_button, self.save_button, self.delete_set_button):
            set_row.addWidget(button, stretch=1)
        # Under it: the move check box at the left, the "not saved" warning at the right.
        note_row = QtWidgets.QHBoxLayout()
        note_row.addWidget(self.move_all_check)
        note_row.addStretch()
        note_row.addWidget(self.modified_label)
        button_row = QtWidgets.QHBoxLayout()
        for button in (self.add_button, self.rename_button, self.delete_button):
            button_row.addWidget(button, stretch=1)

        panel = Panel("ROIs")
        panel.body.addLayout(field("Fiber set", self.fiber_set_combo))
        panel.body.addLayout(set_row)
        panel.body.addLayout(note_row)
        panel.body.addWidget(self.roi_list, stretch=1)
        panel.body.addLayout(button_row)
        panel.body.addWidget(self.unlock_button)
        return panel

    # ----- contrast -----

    def make_level_controls(self):
        """A slider and a number box that always show the same value.

        Not SliderWithBox from labstyle: the levels are also set by the program
        (automatic contrast, another camera mode), which SliderWithBox (v1.0.0)
        cannot do.
        """
        slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        spin = QtWidgets.QSpinBox()
        spin.setFixedWidth(LEVEL_BOX_WIDTH)
        spin.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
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
        saturated = brightest >= self.saturation_level
        if saturated != self.saturated:
            self.saturated = saturated
            if saturated:
                self.saturation_dot.set_status("warning", "Saturated")
            else:
                self.saturation_dot.set_status("ok", "Not saturated")
        self.brightest_label.setText(f"Brightest pixel {brightest} of {self.saturation_level} counts")

    # ----- ROIs -----

    def set_region(self, region):
        """Tell the view which camera region its image shows: (x, y, binning) on the sensor."""
        self.region = region

    def move_rois(self, rois):
        """Show the same ROIs at new image positions (the camera region changed).

        The ROIs stay on the same place of the sensor, so the fiber set does
        not count as changed.
        """
        modified = self.modified
        self.set_rois(rois)
        self.set_modified(modified)

    def show_recorded_region(self, rectangle):
        """Draw the region an experiment records: (x, y, width, height) in image pixels, or None."""
        self.recorded_region_item.setVisible(rectangle is not None)
        if rectangle is not None:
            x, y, width, height = rectangle
            self.recorded_region_item.setRect(x - 0.5, y - 0.5, width, height)

    def rois_outside(self, width, height):
        """Names of the ROIs that are not fully inside an image of this size."""
        return [
            roi.name
            for roi in self.get_rois()
            if roi.x - roi.radius < -0.5 or roi.y - roi.radius < -0.5
            or roi.x + roi.radius > width - 0.5 or roi.y + roi.radius > height - 0.5
        ]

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
                    number=circle.roi_number,
                )
            )
        return rois

    def set_rois(self, rois):
        """Replace all circles by the given list of Roi objects."""
        for circle in self.circles:
            self.image_plot.removeItem(circle)
        self.circles = []
        self.selected_circle = None
        for roi in number_rois(list(rois)):
            self.add_circle(roi)
        self.refresh_list()
        self.rois_changed.emit()

    def add_circle(self, roi):
        top_left = (roi.x - roi.radius, roi.y - roi.radius)
        size = (2 * roi.radius, 2 * roi.radius)
        circle = pg.CircleROI(top_left, size)
        circle.roi_number = roi.number
        circle.roi_name = roi.name
        circle.is_background = roi.is_background
        circle.roi_color = roi.color or self.default_color(roi.is_background)
        circle.setPen(self.normal_pen(circle))
        # Needed so that a click on the circle selects it.
        circle.setAcceptedMouseButtons(QtCore.Qt.MouseButton.LeftButton)
        circle.sigClicked.connect(self.on_circle_clicked)
        circle.sigRegionChangeStarted.connect(self.on_circle_drag_started)
        circle.sigRegionChanged.connect(self.on_circle_dragged)
        circle.sigRegionChangeFinished.connect(self.on_circle_moved)

        circle.label = pg.TextItem(self.label_text(circle), color=circle.roi_color, anchor=(0, 1))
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
            numbers=[circle.roi_number for circle in self.circles],
        )
        if self.selected_circle is None:
            self.roi_list.setCurrentRow(-1)
        else:
            self.roi_list.setCurrentRow(self.circles.index(self.selected_circle))

    def default_color(self, is_background):
        """Color of a new ROI: the first plot color of the lab style that no other ROI uses yet.

        The user can pick any other color with the color button of the ROI.
        """
        if is_background:
            return COLOR["text_secondary"]
        used = [circle.roi_color for circle in self.circles]
        for index in range(len(self.circles) + 1):
            if default_roi_color(index) not in used:
                return default_roi_color(index)
        return default_roi_color(len(self.circles))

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

    def label_text(self, circle):
        """Text next to a circle on the image: its number and its name."""
        return f"{circle.roi_number} {circle.roi_name}"

    def next_number(self):
        """The smallest ROI number that is not in use."""
        used = {circle.roi_number for circle in self.circles}
        number = 1
        while number in used:
            number += 1
        return number

    def next_fiber_name(self, number):
        """Name of a new ROI: "fiber" plus its number, or the next free one."""
        while f"fiber{number}" in self.roi_names():
            number += 1
        return f"fiber{number}"

    def add_fiber_roi(self):
        x, y = self.image_centre()
        number = self.next_number()
        roi = Roi(
            name=self.next_fiber_name(number), x=x, y=y, radius=DEFAULT_RADIUS, number=number
        )
        circle = self.add_circle(roi)
        self.refresh_list()
        self.select_circle(circle)
        self.rois_changed.emit()

    def rename_selected(self):
        """Open the name of the selected ROI for typing, in its row of the list."""
        if self.selected_circle is None or self.locked:
            return
        self.roi_list.start_editing_name(self.circles.index(self.selected_circle))

    def on_name_edited(self, row, new_name):
        circle = self.circles[row]
        self.rename_circle(circle, new_name)
        # If the name was refused, the row shows the old name again.
        self.roi_list.set_row_name(row, circle.roi_name)

    def rename_circle(self, circle, new_name):
        if new_name == circle.roi_name:
            return
        if new_name == "" or new_name in self.roi_names():
            QtWidgets.QMessageBox.warning(
                self, "Rename ROI", "The name must not be empty or already used."
            )
            return
        circle.roi_name = new_name
        circle.label.setText(self.label_text(circle))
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
        if event.double():
            self.rename_selected()  # a double click on a circle renames it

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
        """Lock the ROIs while a recording runs."""
        self.recording_locked = locked
        self.apply_locks()

    def set_scan_locked(self, locked):
        """Lock the ROIs after a fiber scan: the laser aim belongs to these ROIs."""
        self.scan_locked = locked
        self.apply_locks()

    def release_scan_lock(self):
        self.set_scan_locked(False)
        self.scan_lock_released.emit()

    def apply_locks(self):
        """Locked ROIs cannot be moved, resized, added, renamed or deleted."""
        locked = self.recording_locked or self.scan_locked
        self.locked = locked
        self.unlock_button.setVisible(self.scan_locked)
        self.unlock_button.setEnabled(not self.recording_locked)
        for circle in self.circles:
            self.apply_lock(circle)
        self.roi_list.set_editable_names(not locked)
        self.add_button.setEnabled(not locked)
        self.rename_button.setEnabled(not locked)
        self.delete_button.setEnabled(not locked)
        self.fiber_set_combo.setEnabled(not locked)
        self.new_set_button.setEnabled(not locked)
        self.save_button.setEnabled(not locked)
        self.delete_set_button.setEnabled(not locked and self.fiber_set_name != "")
        self.move_all_check.setEnabled(not locked)

    def apply_lock(self, circle):
        circle.translatable = not self.locked
        circle.resizable = not self.locked
        for handle in circle.getHandles():
            handle.setVisible(not self.locked)

    # ----- move all ROIs together -----

    def on_circle_drag_started(self, circle):
        self.select_circle(circle)
        # Where every circle is now, to move the others by the same amount.
        self.drag_start = {c: (c.pos(), c.size()) for c in self.circles}

    def on_circle_dragged(self, circle):
        """While one circle is dragged with "Move all" ticked, the others follow."""
        if not self.move_all_check.isChecked() or self.moving_all:
            return
        if circle not in self.drag_start:
            return
        start_pos, start_size = self.drag_start[circle]
        if circle.size() != start_size:
            return  # the circle is being resized, not moved
        shift = circle.pos() - start_pos
        self.moving_all = True
        for other in self.circles:
            if other is not circle and other in self.drag_start:
                other.setPos(self.drag_start[other][0] + shift, finish=False)
        self.moving_all = False

    # ----- fiber sets: the ROIs of one patch cable, saved under a name -----

    def refresh_fiber_set_combo(self):
        """Show "(none)" and all saved sets, with the current one chosen."""
        self.fiber_set_combo.blockSignals(True)
        self.fiber_set_combo.clear()
        self.fiber_set_combo.addItem(NO_FIBER_SET, "")
        for name in fiber_sets.list_fiber_sets(self.fiber_set_folder):
            self.fiber_set_combo.addItem(name, name)
        index = self.fiber_set_combo.findData(self.fiber_set_name)
        self.fiber_set_combo.setCurrentIndex(max(index, 0))
        self.fiber_set_combo.blockSignals(False)

    def set_modified(self, modified=True):
        self.modified = modified
        self.modified_label.setVisible(modified)

    def fiber_set_label(self):
        """Name of the set in use, for the recording files."""
        if self.fiber_set_name and self.modified:
            return f"{self.fiber_set_name} (changed, not saved)"
        return self.fiber_set_name

    def use_fiber_set(self, name):
        """Remember which set is in use and tell the main window."""
        self.fiber_set_name = name
        self.delete_set_button.setEnabled(name != "")
        self.set_modified(False)
        self.refresh_fiber_set_combo()
        self.fiber_set_changed.emit(name)

    def open_fiber_set(self, name):
        """Load a saved set and show its ROIs. Returns True if it worked."""
        try:
            rois = fiber_sets.load_fiber_set(self.fiber_set_folder, name, self.region)
        except (OSError, ValueError, KeyError) as error:
            QtWidgets.QMessageBox.warning(self, "Fiber set", f"Could not load '{name}': {error}")
            self.refresh_fiber_set_combo()
            return False
        self.set_rois(rois)
        self.use_fiber_set(name)
        return True

    def on_fiber_set_chosen(self, index):
        name = self.fiber_set_combo.itemData(index)
        if name == self.fiber_set_name:
            return
        if self.modified and self.fiber_set_name:
            answer = QtWidgets.QMessageBox.question(
                self,
                "Fiber set",
                f"The changes to '{self.fiber_set_name}' are not saved. Drop them?",
            )
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                self.refresh_fiber_set_combo()  # back to the set in use
                return
        if name == "":
            # No set: the ROIs stay on the image but belong to no set.
            self.use_fiber_set("")
        else:
            self.open_fiber_set(name)

    def save_fiber_set(self):
        """Save the ROIs to the set in use, replacing what was saved. No set yet: ask a name."""
        if self.fiber_set_name == "":
            self.save_as_new_fiber_set()
            return
        self.write_fiber_set(self.fiber_set_name)

    def save_as_new_fiber_set(self):
        name, ok = QtWidgets.QInputDialog.getText(self, "New fiber set", "Name of the new set:")
        if not ok:
            return
        try:
            name = fiber_sets.check_name(name)
        except ValueError as error:
            QtWidgets.QMessageBox.warning(self, "New fiber set", str(error))
            return
        if name in fiber_sets.list_fiber_sets(self.fiber_set_folder):
            QtWidgets.QMessageBox.warning(
                self, "New fiber set", f"There is already a fiber set called '{name}'."
            )
            return
        self.write_fiber_set(name)

    def write_fiber_set(self, name):
        try:
            fiber_sets.save_fiber_set(self.fiber_set_folder, name, self.get_rois(), self.region)
        except (OSError, ValueError) as error:
            QtWidgets.QMessageBox.warning(self, "Fiber set", str(error))
            return
        self.use_fiber_set(name)

    def set_fiber_set_folder(self, folder):
        """Use another folder for the saved sets (changed in the app settings)."""
        self.fiber_set_folder = folder
        if self.fiber_set_name not in fiber_sets.list_fiber_sets(folder):
            self.fiber_set_name = ""  # the set in use is not in the new folder
            self.delete_set_button.setEnabled(False)
            self.fiber_set_changed.emit("")
        self.refresh_fiber_set_combo()

    def delete_fiber_set(self):
        """Take the set in use out of the list. The ROIs stay on the image."""
        if self.fiber_set_name == "":
            return
        answer = QtWidgets.QMessageBox.question(
            self,
            "Delete fiber set",
            f"Delete the fiber set '{self.fiber_set_name}'? This cannot be undone.\n"
            "The ROIs stay on the image, and recordings keep their own copy.",
        )
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        try:
            fiber_sets.delete_fiber_set(self.fiber_set_folder, self.fiber_set_name)
        except OSError as error:
            QtWidgets.QMessageBox.warning(self, "Delete fiber set", str(error))
            return
        self.use_fiber_set("")
