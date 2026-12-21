"""Online analysis panels for the bottom of the trace view.

The trace view shows one of these under the big plot, chosen with a combo box.

To add a new kind:
1. write a class that inherits from OnlineAnalysisPanel and fills in the
   methods listed under "to be written by each panel",
2. add it to BOTTOM_WIDGET_TYPES at the end of this file.

The base class does what all panels share: the row at the top with the On/Off
switch at the right, keeping the ROI names, colors and camera offset, and
passing new data on only while the panel is switched on. A panel that is off
does no work at all.

Each panel lists its own settings (list_settings). The "Online analysis"
settings window builds one tab per panel from these lists, and
the values are kept in the configuration file under online_analysis.
"""

import pyqtgraph as pg
from PyQt6 import QtCore, QtWidgets

from fiberquest.engine.aligned import TrialStore, trial_dff
from fiberquest.engine.camera import Setting
from fiberquest.gui.parts import secondary_label, solid_pen


class OnlineAnalysisPanel(QtWidgets.QWidget):
    """Base class of all online analysis panels."""

    title = "Unnamed"  # shown in the combo box and in the settings dialog
    settings_name = "unnamed"  # name of this panel's block in the configuration file

    # Sent when the user switches the panel on or off.
    on_changed = QtCore.pyqtSignal(bool)

    def __init__(self):
        super().__init__()
        self.is_on = True
        self.roi_names = []
        self.roi_colors = []
        self.hidden_names = set()  # ROIs hidden in the trace view
        self.camera_offset = 0.0  # camera bias offset in counts

        # Top row: the panel's own controls at the left, the switch at the right.
        self.controls_row = QtWidgets.QHBoxLayout()
        self.message_label = secondary_label()
        # The button says what a click does; the text at its left says the state.
        self.on_button = QtWidgets.QPushButton("Switch off")
        self.on_button.setCheckable(True)
        self.on_button.setChecked(True)
        self.on_button.setToolTip(
            "Switch this online analysis on or off. While off it does no work and forgets its data."
        )
        self.on_button.toggled.connect(self.set_on)
        top_row = QtWidgets.QHBoxLayout()
        top_row.addLayout(self.controls_row)
        top_row.addSpacing(12)
        top_row.addWidget(self.message_label)
        top_row.addStretch()
        top_row.addWidget(self.on_button)

        # The panel puts its plots in here.
        self.content = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(top_row)
        layout.addWidget(self.content, stretch=1)

    # ----- called by the trace view; the same for all panels -----

    def set_on(self, on):
        """Switch the analysis on or off. Off forgets the data and does no work."""
        on = bool(on)
        if on == self.is_on:
            return
        self.is_on = on
        self.on_button.setChecked(on)
        self.on_button.setText("Switch off" if on else "Switch on")
        self.content.setEnabled(on)
        self.clear()
        self.redraw()
        if not on:
            self.message_label.setText("Switched off.")
        self.on_changed.emit(on)

    def reset(self, roi_names):
        """The ROI list changed or was renamed. Forget old data."""
        self.roi_names = list(roi_names)
        self.clear()
        self.redraw()

    def set_roi_display(self, colors, hidden_names):
        """How the ROIs are drawn: one color per ROI, and the names of the hidden ones."""
        self.roi_colors = list(colors)
        self.hidden_names = set(hidden_names)
        if self.is_on:
            self.redraw()

    def set_camera_offset(self, offset):
        """The camera bias offset in counts, for panels that compute dF/F."""
        if offset != self.camera_offset:
            self.camera_offset = offset
            if self.is_on:
                self.redraw()

    def add_samples(self, frame_numbers, values):
        """New raw samples. values has one row per frame and one column per ROI."""
        if self.is_on:
            self.new_samples(frame_numbers, values)

    def add_stim_events(self, events):
        """Stimulations that started: a list of (frame_number, power in mW)."""
        if self.is_on:
            self.new_stim_events(events)

    # ----- to be written by each panel -----

    def list_settings(self):
        """The settings of this panel, as a list of Setting, for the settings dialog."""
        return []

    def apply_settings(self, values):
        """Use new settings. values is {setting name: value}; missing names keep their value."""

    def clear(self):
        """Forget all collected data."""

    def new_samples(self, frame_numbers, values):
        """Use new raw samples. Only called while the panel is on."""

    def new_stim_events(self, events):
        """Use new stimulation events. Only called while the panel is on."""

    def redraw(self):
        """Draw the collected data again."""


class TriggerAlignedPanel(OnlineAnalysisPanel):
    """Traces cut around each stimulation and averaged, as dF/F.

    One plot per stimulation power, side by side. Each plot shows, for every
    visible ROI, the mean over the trials of that power, all ROIs in the same
    axes. The raw trials are kept in memory by engine.aligned.TrialStore; dF/F
    is computed here when it is drawn: the camera bias offset is subtracted,
    the background ROI is not.
    """

    title = "Trigger-aligned traces"
    settings_name = "trigger_aligned"

    def __init__(self):
        super().__init__()
        self.store = TrialStore()
        self.plots = {}  # power -> PlotWidget

        self.single_trials_check = QtWidgets.QCheckBox("Show single trials")
        self.single_trials_check.toggled.connect(self.redraw)
        self.controls_row.addWidget(self.single_trials_check)

        self.plot_row = QtWidgets.QHBoxLayout(self.content)
        self.plot_row.setContentsMargins(0, 0, 0, 0)
        self.redraw()

    # ----- settings -----

    def list_settings(self):
        return [
            Setting("frames_before", "Before the trigger", "int", self.store.n_before, 1, 5000, unit="frames"),
            Setting("frames_after", "After the trigger", "int", self.store.n_after, 1, 5000, unit="frames"),
            Setting("max_trials", "Trials kept per power", "int", self.store.max_trials, 1, 1000),
        ]

    def apply_settings(self, values):
        """New window or number of trials. The trials collected so far are forgotten."""
        self.store = TrialStore(
            n_before=values.get("frames_before", self.store.n_before),
            n_after=values.get("frames_after", self.store.n_after),
            max_trials=values.get("max_trials", self.store.max_trials),
        )
        self.clear()
        self.redraw()

    # ----- data -----

    def clear(self):
        self.store.reset(len(self.roi_names))

    def new_samples(self, frame_numbers, values):
        had_trials = bool(self.store.powers())
        n_new = self.store.add_samples(frame_numbers, values)
        # Draw only when something changed, not for every sample.
        if n_new > 0 or (had_trials and not self.store.powers()):
            self.redraw()

    def new_stim_events(self, events):
        n_new = 0
        for frame_number, power in events:
            n_new += self.store.add_trigger(frame_number, power)
        if n_new > 0:
            self.redraw()

    # ----- display -----

    def make_plot(self):
        plot = pg.PlotWidget()
        plot.setMouseEnabled(x=False, y=False)
        plot.setMenuEnabled(False)
        plot.hideButtons()
        plot.showGrid(x=True, y=True, alpha=0.2)
        plot.setLabel("bottom", "Frames from trigger")
        plot.getAxis("left").enableAutoSIPrefix(False)  # plain numbers, same in all plots
        plot.addItem(pg.InfiniteLine(0, pen=solid_pen("text_secondary")))
        return plot

    def redraw(self):
        powers = self.store.powers()

        # One plot per power. Make them again only if the powers changed.
        if list(self.plots) != powers:
            for plot in self.plots.values():
                self.plot_row.removeWidget(plot)
                plot.deleteLater()
            self.plots = {power: self.make_plot() for power in powers}
            for index, plot in enumerate(self.plots.values()):
                self.plot_row.addWidget(plot)
                if index == 0:
                    plot.setLabel("left", "dF/F")
                else:
                    plot.setYLink(next(iter(self.plots.values())))  # same y axis in all

        if not powers:
            self.message_label.setText("No stimulation yet.")
            return
        self.message_label.setText(
            f"Mean of each ROI. Camera offset of {self.camera_offset:g} counts subtracted."
        )

        x = self.store.time_axis()
        for power, plot in self.plots.items():
            trials = trial_dff(self.store.trials(power), self.store.n_before, self.camera_offset)
            plot.setTitle(f"{power:g} mW, {len(trials)} trials")
            for item in plot.listDataItems():
                plot.removeItem(item)
            for index, name in enumerate(self.roi_names):
                if name in self.hidden_names or index >= len(self.roi_colors):
                    continue
                color = pg.mkColor(self.roi_colors[index])
                if self.single_trials_check.isChecked():
                    faint = pg.mkColor(color)
                    faint.setAlpha(70)
                    for trial in trials:
                        plot.plot(x, trial[:, index], pen=pg.mkPen(faint, width=1), antialias=False)
                plot.plot(x, trials[:, :, index].mean(axis=0), pen=pg.mkPen(color, width=2))
            plot.setXRange(x[0], x[-1], padding=0)


# The kinds of panel offered in the combo box, in this order.
BOTTOM_WIDGET_TYPES = [TriggerAlignedPanel]
