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


def test_gui_preview_rois_and_recording(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    import pyqtgraph as pg
    from PyQt6 import QtWidgets

    from zapmap.engine.camera import create_camera
    from zapmap.engine.config import Config
    from zapmap.engine.traces import Roi
    from zapmap.gui.main_window import MainWindow

    pg.setConfigOptions(imageAxisOrder="row-major")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    config = Config(
        save_folder=str(tmp_path / "data"),
        stack_id_file=str(tmp_path / "stackid.txt"),
        default_camera="simulated",
    )
    camera = create_camera("simulated")
    camera.open()
    window = MainWindow(config, camera, "simulated")
    window.show()
    try:
        # The settings form has one row per setting the camera reports.
        setting_names = [setting.name for setting in camera.list_settings()]
        assert list(window.settings_form.rows) == setting_names

        # Live view
        window.start_preview()
        process_events_for(app, 1.0)
        assert window.recorder.status()["running"]
        frame = window.image_panel.image_item.image
        assert frame is not None and frame.ndim == 2

        # Two fiber ROIs and one background ROI
        panel = window.image_panel
        panel.add_fiber_roi()
        panel.add_fiber_roi()
        panel.add_background_roi()
        rois = panel.get_rois()
        assert [roi.name for roi in rois] == ["fiber1", "fiber2", "background"]
        assert rois[2].is_background

        # Circle position and size turn back into the same centre and radius.
        panel.set_rois([Roi("fiber1", x=300, y=200, radius=40), rois[1], rois[2]])
        first = panel.get_rois()[0]
        assert (first.x, first.y, first.radius) == (300, 200, 40)

        process_events_for(app, 1.0)
        traces = window.trace_panel
        assert traces.values.shape[1] == 3
        assert len(traces.frame_numbers) > 5
        assert len(traces.curves) == 3

        # Recording
        window.start_recording()
        process_events_for(app, 1.0)
        status = window.recorder.status()
        assert status["recording"], status
        assert status["error"] is None
        assert window.state_label.text() == "RECORDING"
        assert not window.settings_form.isEnabled()
        assert not window.camera_combo.isEnabled()
        assert not panel.circles[0].translatable
        stack_name = status["stack_name"]

        window.stop()
        process_events_for(app, 0.1)
        status = window.recorder.status()
        assert not status["running"] and not status["recording"]
        assert status["frames_saved"] > 5
        assert window.settings_form.isEnabled()
        assert panel.circles[0].translatable

        save_folder = tmp_path / "data"
        for ending in [".pid", ".pii", "_rois.csv", "_traces.csv"]:
            path = save_folder / f"{stack_name}{ending}"
            assert path.exists(), path
        assert (save_folder / f"{stack_name}.pid").stat().st_size > 0
    finally:
        window.close()
        process_events_for(app, 0.1)

    assert not camera.is_open
