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


def start_app():
    """The Qt application with the lab style, as gui/app.py sets it up."""
    from PyQt6 import QtWidgets

    from labstyle import apply_plot_style, apply_style

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    apply_style(app)
    apply_plot_style()
    return app


def close_window(window):
    """Close the main window. A recording is stopped first, because closing
    during a recording asks the user, and nobody answers in a test."""
    if window.engine.is_alive():
        window.recorder.stop()
    window.close()


def test_gui_live_rois_modes_and_experiment(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from fiberquest.engine.engine_process import EngineProcess
    from fiberquest.engine.config import Config
    from fiberquest.engine.traces import Roi
    from fiberquest.gui.main_window import MainWindow

    app = start_app()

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

        # "No stimulation" is 5 minutes long unless changed; its length is set in
        # Experiment setup and shown in the left panel with the time it would end.
        assert window.protocol_label.text() == "No stimulation"
        assert window.duration_label.text().startswith("5.0 min, until ")
        view = window.protocol_view
        assert view.no_stimulation
        assert (view.length_spin.value(), view.length_unit.currentText()) == (5, "min")
        view.length_unit.setCurrentText("s")  # another unit, the same length
        assert view.length_spin.value() == 300 and window.config.no_stimulation_ms == 300000
        view.length_unit.setCurrentText("ms")
        view.length_spin.setValue(800)
        assert window.duration_label.text().startswith("0.8 s, until ")
        assert window.config.no_stimulation_ms == 800

        # The top bar says in words what the program does. Experiment is the
        # one main action of the window; nothing is reported as a problem.
        assert window.state_text == "Idle"
        assert window.experiment_button.property("kind") == "primary"
        assert not window.live_button.property("kind")
        assert window.problems.isHidden()

        # Live view
        window.live_button.click()
        process_events_for(app, 1.0)
        assert window.recorder.status()["running"]
        assert window.state_text == "Live, not saving"
        assert window.bar_file_label.text() == ""
        frame = image_view.image_item.image
        assert frame is not None and frame.ndim == 2
        # Live shows the region of the experiment recipe.
        assert frame.shape == (160, 400)
        assert "50 Hz, 11 ms, 160 x 400" in window.experiment_button.toolTip()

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
        assert window.mode_tabs.currentWidget() is image_view
        process_events_for(app, 1.0)
        assert trace_view.values.shape[1] == 3
        assert len(trace_view.frame_numbers) > 5

        # Trace mode, with every display setting used once
        window.mode_tabs.setCurrentWidget(trace_view)
        trace_view.layout_combo.setCurrentText("Stacked")
        trace_view.samples_spin.setValue(20)
        trace_view.y_auto_check.setChecked(False)
        process_events_for(app, 0.2)
        x, y = trace_view.curves[0].getData()
        assert len(x) == 20
        assert trace_view.bottom_combo.currentText() == "Trigger-aligned traces"

        # Full frame: Live shows the whole sensor, the ROIs stay on the same sensor place,
        # and the fiber set does not count as changed by this.
        window.mode_tabs.setCurrentWidget(image_view)
        before = image_view.get_rois()[0]
        was_modified = image_view.modified
        window.full_frame_button.click()
        process_events_for(app, 1.0)
        assert image_view.image_item.image.shape == (1200, 1200)
        moved = image_view.get_rois()[0]
        assert (moved.x - before.x, moved.y - before.y) == (400, 520)
        assert image_view.recorded_region_item.isVisible()
        assert image_view.recorded_region_item.rect().width() == 400
        assert image_view.modified == was_modified
        window.full_frame_button.click()
        process_events_for(app, 1.0)
        assert image_view.image_item.image.shape == (160, 400)
        back = image_view.get_rois()[0]
        assert (back.x, back.y) == (before.x, before.y)
        assert not image_view.recorded_region_item.isVisible()
        window.mode_tabs.setCurrentWidget(trace_view)

        # While Live runs its button reads "Stop" and Experiment is disabled.
        assert window.live_button.text().strip() == "Stop" and not window.experiment_button.isEnabled()
        window.live_button.click()
        process_events_for(app, 0.2)
        assert window.live_button.text().strip() == "Live" and window.experiment_button.isEnabled()
        assert not window.recorder.status()["running"]

        # Experiment of 40 frames: it ends by itself. Pressed in full frame, it
        # goes back to the region of the recipe first.
        window.full_frame_button.click()
        assert window.camera.get_setting("roi_height") == 1200
        window.experiment_button.click()
        assert not window.full_frame_button.isChecked()
        assert window.camera.get_setting("roi_height") == 160
        process_events_for(app, 0.3)
        status = window.recorder.status()
        assert status["recording"], status
        # While recording: "Recording" in words, the stack name and a counter
        # of saved frames. The button reads Stop and is not red or accented.
        assert window.state_text == "Recording"
        assert status["stack_name"] in window.bar_file_label.text()
        assert window.bar_file_label.text().endswith("/ 40 frames saved")
        assert not window.experiment_button.property("kind")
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
        assert window.state_text == "Saved"
        assert window.bar_file_label.text() == f"{stack_name}   40 / 40 frames saved"
        assert window.problems.isHidden()
        assert window.camera_combo.isEnabled()
        assert image_view.circles[0].translatable

        save_folder = tmp_path / "data"
        for ending in [".tif", "_config.h5", "_aux.h5"]:
            path = save_folder / f"{stack_name}{ending}"
            assert path.exists(), path
        assert (save_folder / f"{stack_name}.tif").stat().st_size > 0

        window.mode_tabs.setCurrentWidget(image_view)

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

        # Lost frames and errors go to the problem strip and stay until acknowledged.
        window.problems.add("test problem")
        process_events_for(app, 0.2)
        assert window.problems.isVisible()
        window.problems.clear()
        assert window.problems.isHidden()
    finally:
        close_window(window)
        process_events_for(app, 0.1)

    assert not engine.is_alive()


def test_protocol_view_edits_checks_and_saves(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from fiberquest.engine import protocol as protocols
    from fiberquest.gui.protocol_view import ProtocolView

    start_app()

    view = ProtocolView(str(tmp_path), max_power_mw=75)
    view.set_fibers({1: "V1 left", 2: "V1 right"})
    # The view opens on "No stimulation": only a length, nothing to save.
    assert view.no_stimulation and view.length_widget.isVisibleTo(view)
    assert not view.save_button.isEnabled() and view.state_text == "Ready to run"
    view.new_protocol()
    assert not view.no_stimulation and view.trial_widget.isVisibleTo(view)
    assert "no conditions" in view.errors_label.text() and view.state_text == "Cannot run yet"

    view.set_conditions(protocols.fill_combinations([(1, "V1 left"), (2, "V1 right")], [1, 5]))
    view.set_modified(True)
    view.blocks_spin.setValue(5)
    assert view.table.rowCount() == 4
    assert view.state_text == "Ready to run"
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


def test_gui_runs_a_protocol_after_a_fiber_scan(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PyQt6 import QtWidgets

    from fiberquest.engine import protocol as protocols
    from fiberquest.engine.config import Config
    from fiberquest.engine.engine_process import EngineProcess
    from fiberquest.engine.traces import Roi
    from fiberquest.gui.main_window import MainWindow

    app = start_app()

    config = Config(
        save_folder=str(tmp_path / "data"),
        stack_id_file=str(tmp_path / "stackid.txt"),
        default_camera="simulated",
        protocol_folder=str(tmp_path / "protocols"),
        fiber_set_folder=str(tmp_path / "fiber_sets"),
        # A fast recipe and a small scan, so the test is short.
        experiment_recipe={"frame_rate_hz": 200, "exposure_ms": 0.5, "pulse_ms": 0.5, "margin_ms": 0.1},
        hardware={"laser": "simulated", "scan_points": 12, "scan_half_width_v": 0.7},
    )
    protocol = protocols.Protocol(
        name="short", baseline_before_ms=100, baseline_after_ms=100, blocks=2, pre_ms=100,
        stim_ms=50, post_min_ms=50, post_max_ms=100,
        conditions=protocols.fill_combinations([(1, "left"), (2, "middle")], [2, 5]),
    )
    protocols.save_protocol(config.protocol_folder, protocol)

    engine = EngineProcess("simulated", config)
    window = MainWindow(config, engine, "simulated")
    window.show()

    def wait_until(condition, seconds):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        return condition()

    try:
        # The experiment runs what Experiment setup shows; the left panel only displays it.
        assert window.protocol_label.text() == "No stimulation"
        window.protocol_view.new_protocol()
        assert window.protocol_label.text() == "new protocol (not saved)"
        assert window.protocol_view.open_protocol("short")
        assert window.protocol_label.text() == "short"
        assert window.duration_label.text().startswith("about 2.0 s, until ")

        # Two ROIs on simulated fibers (top left and middle of the 160 x 400 image).
        window.image_view.set_rois(
            [Roi("left", 80, 30, 14, number=1), Roi("middle", 200, 80, 14, number=2)]
        )

        # Without a fiber scan the protocol is refused: nobody knows where the fibers are.
        engine.laser.set_emission(True)
        assert wait_until(lambda: engine.laser.status()["emission_on"], 10)
        try:
            window.protocol_run.start(protocols.protocol_to_dict(protocol), window.image_view.get_rois())
            raise AssertionError("started without a fiber scan")
        except ValueError as error:
            assert "not found by the fiber scan" in str(error)

        # Fiber scan in Live.
        window.live_button.click()
        assert wait_until(lambda: window.recorder.status()["frame_rate_hz"] > 0, 5)
        engine.fiber_scan.start()
        assert wait_until(lambda: not engine.fiber_scan.status()["running"], 60)
        found = [fiber["found"] for fiber in engine.fiber_scan.status()["result"]["fibers"]]
        assert found == [True, True]

        # The fiber scan locks the ROIs. Unlocking marks the scan as out of date,
        # and a protocol is then refused until the next scan.
        image_view = window.image_view
        assert wait_until(lambda: image_view.scan_locked, 5)
        assert not image_view.circles[0].translatable and image_view.unlock_button.isVisible()
        image_view.unlock_button.click()
        assert image_view.circles[0].translatable and window.scan_out_of_date
        messages = []
        real_warning = QtWidgets.QMessageBox.warning
        QtWidgets.QMessageBox.warning = staticmethod(lambda *arguments: messages.append(arguments[2]))
        try:
            assert window.start_protocol("short") is False
        finally:
            QtWidgets.QMessageBox.warning = real_warning
        assert "Find fibers" in messages[0] and not window.recorder.status()["recording"]
        engine.fiber_scan.start()
        assert wait_until(lambda: not engine.fiber_scan.status()["running"], 60)
        assert wait_until(lambda: image_view.scan_locked and not window.scan_out_of_date, 5)
        window.live_button.click()
        assert wait_until(lambda: not window.recorder.status()["running"], 5)
        engine.laser.set_emission(True)  # Stop does not switch the emission off, but be sure
        assert wait_until(lambda: engine.laser.status()["emission_on"], 10)

        # The experiment runs the protocol to its end.
        window.experiment_button.click()
        assert wait_until(lambda: window.recorder.status()["recording"], 5)
        assert window.trial_label.isVisible()
        assert not window.protocol_view.isEnabled()
        assert wait_until(lambda: "Trial" in window.trial_label.text(), 10)
        assert wait_until(lambda: not window.recorder.status()["recording"], 30)
        process_events_for(app, 0.3)
        status = window.recorder.status()
        assert status["error"] is None
        assert status["frames_saved"] == window.planned_frames
        assert window.protocol_run.status()["trial"] == 8
        stack_name = status["stack_name"]
        folder = tmp_path / "data"
        from fiberquest.engine import files

        config = files.read_h5(folder / f"{stack_name}_config.h5")
        assert len(config["protocol"]["trials"]["trial"]) == 8
        assert "galvo_calibration" in config
        assert not engine.board.status()["laser_on"]
    finally:
        close_window(window)
        engine.close()
