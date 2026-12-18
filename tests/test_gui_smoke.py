"""Smoke test of the window with the simulated camera, without a screen.

Qt is imported inside the test function, not at the top of the file, so that
tests/test_engine_has_no_qt.py (which runs earlier) still sees no Qt module.
"""

import os
import time


def process_events_for(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def test_gui_live_rois_modes_and_experiment(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PyQt6 import QtWidgets

    from fiberquest.engine.engine_process import EngineProcess
    from fiberquest.engine.config import Config
    from fiberquest.engine.traces import Roi
    from fiberquest.gui.main_window import MainWindow
    from fiberquest.gui.theme import apply_theme

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    apply_theme(app)

    config = Config(
        save_folder=str(tmp_path / "data"),
        stack_id_file=str(tmp_path / "stackid.txt"),
        default_camera="simulated",
    )
    engine = EngineProcess("simulated", config)
    camera = engine.camera
    window = MainWindow(config, engine, "simulated")
    window.show()
    try:
        image_view = window.image_view
        trace_view = window.trace_view

        # Experiment length is shown in seconds: 15000 frames at 50 Hz = 5 minutes.
        assert "5.0 min" in window.duration_label.text()
        window.frames_spin.setValue(40)
        assert "0.8 s" in window.duration_label.text()

        # Live view
        window.live_button.click()
        process_events_for(app, 1.0)
        assert window.recorder.status()["running"]
        frame = image_view.image_item.image
        assert frame is not None and frame.ndim == 2
        # Live shows the region of the experiment recipe.
        assert frame.shape == (160, 400)
        assert window.recipe_label.text() == "50 Hz, 11 ms, 160 x 400"

        # Two fiber ROIs and one background ROI
        image_view.add_fiber_roi()
        image_view.add_fiber_roi()
        # A background ROI can only come from a file; the ROI manager no longer adds one.
        image_view.set_rois(
            image_view.get_rois() + [Roi("background", x=50, y=40, radius=20, is_background=True)]
        )
        rois = image_view.get_rois()
        assert [roi.name for roi in rois] == ["fiber1", "fiber2", "background"]
        assert rois[2].is_background

        # Circle position and size turn back into the same centre and radius.
        image_view.set_rois([Roi("fiber1", x=200, y=80, radius=20), rois[1], rois[2]])
        first = image_view.get_rois()[0]
        assert (first.x, first.y, first.radius) == (200, 80, 20)

        # Selecting in the list selects the circle, and the other way round.
        image_view.roi_list.setCurrentRow(1)
        assert image_view.selected_circle is image_view.circles[1]
        image_view.select_circle(image_view.circles[0])
        assert image_view.roi_list.currentRow() == 0

        # Renaming changes the list, the label on the image and the trace legend.
        image_view.rename_circle(image_view.circles[0], "left")
        assert image_view.roi_list.row_name(0) == "left"
        assert image_view.circles[0].label.toPlainText() == "1 left"  # number and name
        assert trace_view.roi_names == ["left", "fiber2", "background"]
        assert trace_view.curves[0].name() == "left"

        # The trace buffers fill while the image mode is shown.
        assert window.mode_stack.currentWidget() is image_view
        process_events_for(app, 1.0)
        assert trace_view.values.shape[1] == 3
        assert len(trace_view.frame_numbers) > 5

        # Trace mode, with every display setting used once
        window.trace_mode_button.click()
        assert window.mode_stack.currentWidget() is trace_view
        trace_view.layout_combo.setCurrentText("Stacked")
        trace_view.samples_spin.setValue(20)
        trace_view.y_auto_check.setChecked(False)
        process_events_for(app, 0.2)
        x, y = trace_view.curves[0].getData()
        assert len(x) == 20
        assert trace_view.bottom_combo.currentText() == "Trigger-aligned traces"

        # While Live runs its button reads "Stop" and Experiment is disabled.
        assert window.live_button.text().strip() == "Stop" and not window.experiment_button.isEnabled()
        window.live_button.click()
        process_events_for(app, 0.2)
        assert window.live_button.text().strip() == "Live" and window.experiment_button.isEnabled()
        assert not window.recorder.status()["running"]

        # Experiment of 40 frames: it ends by itself.
        window.experiment_button.click()
        process_events_for(app, 0.3)
        status = window.recorder.status()
        assert status["recording"], status
        assert window.state_label.text() == "RECORDING"
        assert not window.camera_combo.isEnabled()
        assert not window.settings_button.isEnabled()
        assert not image_view.circles[0].translatable
        stack_name = status["stack_name"]

        process_events_for(app, 1.5)
        status = window.recorder.status()
        assert not status["running"] and not status["recording"]
        assert status["error"] is None
        assert status["frames_saved"] == 40
        assert window.frames_saved_label.text() == "40 / 40"
        assert window.state_label.text() == "Stopped"
        assert window.camera_combo.isEnabled()
        assert image_view.circles[0].translatable

        save_folder = tmp_path / "data"
        for ending in [".pid", ".pii", "_rois.csv", "_traces.csv"]:
            path = save_folder / f"{stack_name}{ending}"
            assert path.exists(), path
        assert (save_folder / f"{stack_name}.pid").stat().st_size > 0

        window.image_mode_button.click()
        assert window.mode_stack.currentWidget() is image_view

        # The x axis of the trace plot is always as wide as "Samples shown".
        x_low, x_high = window.trace_view.plot.viewRange()[0]
        assert round(x_high - x_low) == window.trace_view.samples_spin.value() - 1

        # ROI colors: set in image mode, the trace has the same color and keeps its samples.
        trace_view = window.trace_view
        samples_before = len(trace_view.frame_numbers)
        image_view.set_roi_color(0, "#ff0000")
        assert image_view.get_rois()[0].color == "#ff0000"
        assert trace_view.curves[0].opts["pen"].color().name() == "#ff0000"
        assert len(trace_view.frame_numbers) >= samples_before
        # A color picked in trace mode goes back to the image.
        trace_view.roi_color_picked.emit(1, "#00ff00")
        assert image_view.circles[1].roi_color == "#00ff00"
        # The eye button hides only the drawing of a trace.
        trace_view.roi_list.eye_buttons[0].setChecked(False)
        assert not trace_view.curves[0].isVisible()
        assert trace_view.curves[1].isVisible()
        trace_view.roi_list.eye_buttons[0].setChecked(True)
        assert trace_view.curves[0].isVisible()
    finally:
        window.close()
        process_events_for(app, 0.1)

    assert not engine.is_alive()


def test_protocol_view_edits_checks_and_saves(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PyQt6 import QtWidgets

    from fiberquest.engine import protocol as protocols
    from fiberquest.gui.protocol_view import ProtocolView
    from fiberquest.gui.theme import apply_theme

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    apply_theme(app)

    view = ProtocolView(str(tmp_path), max_power_mw=75)
    view.set_fibers({1: "V1 left", 2: "V1 right"})
    assert "no conditions" in view.errors_label.text()

    view.set_conditions(protocols.fill_combinations([(1, "V1 left"), (2, "V1 right")], [1, 5]))
    view.set_modified(True)
    view.blocks_spin.setValue(5)
    assert view.table.rowCount() == 4
    assert view.state_label.text() == "Ready to run"
    assert view.trials_value.text().startswith("20")
    assert view.modified

    # A power above the laser limit is an error.
    view.table.item(0, 1).setText("100")
    assert "above the laser limit" in view.errors_label.text()
    view.table.item(0, 1).setText("1")

    # Selected rows are deleted with the Delete button; the stimulation length is one setting.
    assert not view.delete_rows_button.isEnabled()
    view.table.selectRow(3)
    assert view.delete_rows_button.isEnabled()
    view.delete_rows_button.click()
    assert view.table.rowCount() == 3
    view.stim_spin.setValue(500)

    view.write("test protocol")
    assert not view.modified
    saved = protocols.load_protocol(tmp_path, "test protocol")
    assert len(saved.conditions) == 3 and saved.blocks == 5 and saved.stim_ms == 500

    # A renamed fiber is a warning, and the names can be taken from the set.
    view.set_fibers({1: "renamed", 2: "V1 right"})
    assert "renamed" in view.warnings_label.text()
    view.use_current_names()
    assert view.warnings_label.text() == ""
    assert view.read_protocol().conditions[0].name == "renamed"
