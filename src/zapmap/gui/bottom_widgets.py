"""Widgets for the bottom panel of the trace view.

The trace view shows one of these under the big plot, chosen with a combo box.

To add a new kind:
1. write a class that inherits from BottomWidget,
2. add it to BOTTOM_WIDGET_TYPES at the end of this file.
"""

import pyqtgraph as pg
from PyQt6 import QtWidgets

from zapmap.gui import theme


class BottomWidget(QtWidgets.QWidget):
    """Base class. The trace view calls these two methods on every bottom widget."""

    title = "Unnamed"  # shown in the combo box

    def reset(self, roi_names):
        """The ROI list changed or was renamed. Forget old data."""

    def add_samples(self, frame_numbers, values, roi_names):
        """New raw samples. values has one row per frame and one column per ROI."""


class TriggerAlignedWidget(BottomWidget):
    """Traces cut around each trigger and averaged.

    The engine has no triggers yet (they come with the NI board), so for now
    this only shows its settings and an empty plot.
    """

    title = "Trigger-aligned traces"

    def __init__(self):
        super().__init__()
        self.before_spin = QtWidgets.QSpinBox()
        self.before_spin.setRange(1, 100000)
        self.before_spin.setValue(50)
        self.before_spin.setSuffix(" frames")
        self.after_spin = QtWidgets.QSpinBox()
        self.after_spin.setRange(1, 100000)
        self.after_spin.setValue(150)
        self.after_spin.setSuffix(" frames")
        self.single_trials_check = QtWidgets.QCheckBox("Show single trials")

        self.before_spin.valueChanged.connect(self.update_window)
        self.after_spin.valueChanged.connect(self.update_window)

        settings_row = QtWidgets.QHBoxLayout()
        settings_row.addWidget(QtWidgets.QLabel("Before trigger"))
        settings_row.addWidget(self.before_spin)
        settings_row.addSpacing(12)
        settings_row.addWidget(QtWidgets.QLabel("After trigger"))
        settings_row.addWidget(self.after_spin)
        settings_row.addSpacing(12)
        settings_row.addWidget(self.single_trials_check)
        settings_row.addStretch()

        self.plot = pg.PlotWidget()
        self.plot.setLabel("bottom", "Frames from trigger")
        self.plot.setMouseEnabled(x=False, y=False)
        self.plot.setYRange(-1, 1)
        self.plot.getPlotItem().hideAxis("left")
        self.message = pg.TextItem(
            "No triggers yet (needs the NI board)",
            color=theme.ACTIVE_THEME.plot_axis,
            anchor=(0.5, 0.5),
        )
        self.plot.addItem(self.message)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(settings_row)
        layout.addWidget(self.plot)
        self.update_window()

    def update_window(self):
        before = self.before_spin.value()
        after = self.after_spin.value()
        self.plot.setXRange(-before, after, padding=0)
        self.message.setPos((after - before) / 2, 0)


# The kinds of bottom widget offered in the combo box, in this order.
BOTTOM_WIDGET_TYPES = [TriggerAlignedWidget]
