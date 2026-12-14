"""Live image with histogram, saturation warning and the ROI circles.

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

BACKGROUND_NAME = "background"
DEFAULT_RADIUS = 20.0
ROI_FILE_FILTER = "ROI files (*.csv)"

FIBER_PEN = pg.mkPen("c", width=2)
BACKGROUND_PEN = pg.mkPen("m", width=2)
SELECTED_PEN = pg.mkPen("y", width=3)


class ImagePanel(QtWidgets.QWidget):
    # Sent whenever an ROI is added, deleted, moved, resized or loaded.
    rois_changed = QtCore.pyqtSignal()

    def __init__(self):
        super().__init__()
        self.circles = []  # list of pg.CircleROI, each has .roi_name and .is_background
        self.selected_circle = None
        self.locked = False
        self.has_image = False
        self.saturation_level = 65535

        # Image and histogram
        self.graphics = pg.GraphicsLayoutWidget()
        self.image_plot = self.graphics.addPlot()
        self.image_plot.setAspectLocked(True)
        self.image_plot.invertY(True)  # row 0 at the top
        self.image_item = pg.ImageItem(axisOrder="row-major")
        self.image_item.setPos(-0.5, -0.5)  # pixel centres on whole numbers
        self.image_plot.addItem(self.image_item)
        self.histogram = pg.HistogramLUTItem()
        self.histogram.setImageItem(self.image_item)
        self.graphics.addItem(self.histogram)

        self.saturation_label = QtWidgets.QLabel("No image yet")

        # Buttons
        self.add_button = QtWidgets.QPushButton("Add ROI")
        self.add_background_button = QtWidgets.QPushButton("Add background ROI")
        self.delete_button = QtWidgets.QPushButton("Delete selected")
        self.save_button = QtWidgets.QPushButton("Save ROIs")
        self.load_button = QtWidgets.QPushButton("Load ROIs")
        self.auto_levels_button = QtWidgets.QPushButton("Auto levels")

        self.add_button.clicked.connect(self.add_fiber_roi)
        self.add_background_button.clicked.connect(self.add_background_roi)
        self.delete_button.clicked.connect(self.delete_selected)
        self.save_button.clicked.connect(self.save_to_file)
        self.load_button.clicked.connect(self.load_from_file)
        self.auto_levels_button.clicked.connect(self.auto_levels)

        button_row = QtWidgets.QHBoxLayout()
        button_row.addWidget(self.add_button)
        button_row.addWidget(self.add_background_button)
        button_row.addWidget(self.delete_button)
        button_row.addWidget(self.save_button)
        button_row.addWidget(self.load_button)
        button_row.addStretch()

        levels_row = QtWidgets.QHBoxLayout()
        levels_row.addWidget(self.saturation_label)
        levels_row.addStretch()
        levels_row.addWidget(self.auto_levels_button)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.graphics)
        layout.addLayout(levels_row)
        layout.addLayout(button_row)

    # ----- image -----

    def set_saturation_level(self, level):
        """Pixel value at which the camera is saturated."""
        self.saturation_level = level

    def show_frame(self, frame):
        # Levels are set automatically only for the first frame, so the
        # levels the user chose in the histogram are kept afterwards.
        self.image_item.setImage(frame, autoLevels=not self.has_image)
        self.has_image = True

        brightest = int(frame.max())
        if brightest >= self.saturation_level:
            self.saturation_label.setText(
                f"SATURATED: brightest pixel {brightest} (camera maximum {self.saturation_level})"
            )
            self.saturation_label.setStyleSheet("color: red; font-weight: bold;")
        else:
            self.saturation_label.setText(
                f"Brightest pixel {brightest} (camera maximum {self.saturation_level})"
            )
            self.saturation_label.setStyleSheet("")

    def auto_levels(self):
        image = self.image_item.image
        if image is not None:
            self.image_item.setLevels([float(image.min()), float(image.max())])
            self.histogram.setLevels(float(image.min()), float(image.max()))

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
        self.rois_changed.emit()

    def add_circle(self, roi):
        top_left = (roi.x - roi.radius, roi.y - roi.radius)
        size = (2 * roi.radius, 2 * roi.radius)
        circle = pg.CircleROI(top_left, size, pen=self.normal_pen(roi.is_background))
        circle.roi_name = roi.name
        circle.is_background = roi.is_background
        # Needed so that a click on the circle selects it.
        circle.setAcceptedMouseButtons(QtCore.Qt.MouseButton.LeftButton)
        circle.sigClicked.connect(self.on_circle_clicked)
        circle.sigRegionChangeStarted.connect(self.select_circle)
        circle.sigRegionChangeFinished.connect(self.on_circle_moved)

        label = pg.TextItem(roi.name, color="w", anchor=(0, 1))
        label.setParentItem(circle)

        self.image_plot.addItem(circle)
        self.circles.append(circle)
        self.apply_lock(circle)
        return circle

    def normal_pen(self, is_background):
        if is_background:
            return BACKGROUND_PEN
        return FIBER_PEN

    def image_centre(self):
        image = self.image_item.image
        if image is None:
            return 100.0, 100.0
        height, width = image.shape[:2]
        return width / 2, height / 2

    def next_fiber_name(self):
        used_names = [circle.roi_name for circle in self.circles]
        number = 1
        while f"fiber{number}" in used_names:
            number += 1
        return f"fiber{number}"

    def add_fiber_roi(self):
        x, y = self.image_centre()
        roi = Roi(name=self.next_fiber_name(), x=x, y=y, radius=DEFAULT_RADIUS)
        self.select_circle(self.add_circle(roi))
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
        self.select_circle(self.add_circle(roi))
        self.rois_changed.emit()

    def delete_selected(self):
        if self.selected_circle is None:
            return
        self.image_plot.removeItem(self.selected_circle)
        self.circles.remove(self.selected_circle)
        self.selected_circle = None
        self.rois_changed.emit()

    def on_circle_clicked(self, circle, event):
        self.select_circle(circle)

    def on_circle_moved(self, circle):
        self.rois_changed.emit()

    def select_circle(self, circle):
        if self.selected_circle is not None:
            self.selected_circle.setPen(self.normal_pen(self.selected_circle.is_background))
        self.selected_circle = circle
        circle.setPen(SELECTED_PEN)

    def set_locked(self, locked):
        """Locked ROIs cannot be moved, resized, added or deleted (used while recording)."""
        self.locked = locked
        for circle in self.circles:
            self.apply_lock(circle)
        self.add_button.setEnabled(not locked)
        self.add_background_button.setEnabled(not locked)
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
