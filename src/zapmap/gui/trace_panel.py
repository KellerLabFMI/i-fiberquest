"""Live traces: the raw mean of each ROI, one curve per ROI.

The values come from the engine. This panel only keeps the last samples
and draws them.
"""

import numpy as np
import pyqtgraph as pg
from PyQt6 import QtWidgets

# How many samples are kept and shown.
BUFFER_LENGTH = 1000


class TracePanel(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.plot = pg.PlotWidget()
        self.plot.setLabel("bottom", "Frame")
        self.plot.setLabel("left", "Mean of ROI (raw counts)")
        self.plot.addLegend()
        self.plot.showGrid(x=True, y=True, alpha=0.3)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.plot)

        self.curves = []
        self.frame_numbers = np.zeros(0, dtype=np.int64)
        self.values = np.zeros((0, 0), dtype=np.float64)

    def set_rois(self, rois):
        """Start again with empty buffers and one curve per ROI."""
        for curve in self.curves:
            self.plot.removeItem(curve)
        self.curves = []

        for index, roi in enumerate(rois):
            if roi.is_background:
                pen = pg.mkPen("w", style=pg.QtCore.Qt.PenStyle.DashLine)
            else:
                pen = pg.mkPen(pg.intColor(index, hues=9))
            curve = self.plot.plot(pen=pen, name=roi.name)
            self.curves.append(curve)

        self.frame_numbers = np.zeros(0, dtype=np.int64)
        self.values = np.zeros((0, len(rois)), dtype=np.float64)

    def add_samples(self, frame_numbers, values):
        """Add new samples. values has one row per frame and one column per ROI."""
        frame_numbers = np.asarray(frame_numbers)
        values = np.asarray(values)
        if len(frame_numbers) == 0:
            return
        if values.ndim != 2 or values.shape[1] != len(self.curves):
            # Samples made with an older ROI list. Skip them.
            return

        # A lower frame number means acquisition was restarted: start again.
        if len(self.frame_numbers) > 0 and frame_numbers[0] <= self.frame_numbers[-1]:
            self.frame_numbers = self.frame_numbers[:0]
            self.values = self.values[:0]

        self.frame_numbers = np.concatenate([self.frame_numbers, frame_numbers])
        self.values = np.concatenate([self.values, values])
        self.frame_numbers = self.frame_numbers[-BUFFER_LENGTH:]
        self.values = self.values[-BUFFER_LENGTH:]

        for index, curve in enumerate(self.curves):
            curve.setData(self.frame_numbers, self.values[:, index])
