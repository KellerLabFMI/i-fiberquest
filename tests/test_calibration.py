import time

import numpy as np
import pytest

from fiberquest.engine import calibration, files
from fiberquest.engine.calibration import FiberScan, apply_affine, find_peak, fit_affine
from fiberquest.engine.camera import create_camera
from fiberquest.engine.config import Config
from fiberquest.engine.daq import create_board
from fiberquest.engine.recording import Recorder
from fiberquest.engine.traces import Roi


def test_find_peak_gives_the_centre_of_a_flat_blob():
    x_values = np.linspace(-1, 1, 21)
    y_values = np.linspace(-1, 1, 21)
    grid_x, grid_y = np.meshgrid(x_values, y_values)
    rng = np.random.default_rng(1)
    fiber_map = 100 + rng.normal(0, 1, grid_x.shape)
    fiber_map[np.hypot(grid_x - 0.3, grid_y + 0.4) < 0.25] += 200
    peak = find_peak(x_values, y_values, fiber_map)
    assert peak["found"]
    assert abs(peak["x_v"] - 0.3) < 0.03 and abs(peak["y_v"] + 0.4) < 0.03
    assert 0.15 < peak["half_width_v"] < 0.35
    # A map with noise only has no fiber.
    assert not find_peak(x_values, y_values, 100 + rng.normal(0, 1, grid_x.shape))["found"]
    assert not find_peak(x_values, y_values, np.full(grid_x.shape, np.nan))["found"]


def test_fit_affine():
    volts = np.array([[0, 0], [1, 0], [0, 1], [1, 1]])
    true_matrix = np.array([[300.0, -15.0, 600.0], [15.0, 300.0, 590.0]])
    pixels = apply_affine(true_matrix, volts)
    matrix, error = fit_affine(volts, pixels)
    assert np.allclose(matrix, true_matrix) and error < 1e-6
    assert fit_affine(volts[:2], pixels[:2]) == (None, None)  # too few
    assert fit_affine([[0, 0], [1, 1], [2, 2]], [[0, 0], [1, 1], [2, 2]]) == (None, None)  # one line


def test_fiber_scan_finds_the_simulated_fibers(tmp_path):
    camera = create_camera("simulated")
    camera.open()
    camera.set_setting("exposure_ms", 1)
    camera.set_setting("frame_rate_hz", 200)
    camera.set_setting("simulated_stim", False)
    config = Config(save_folder=str(tmp_path), stack_id_file=str(tmp_path / "id.txt"))
    recorder = Recorder(camera, config)
    board = create_board({"scan_points": 14, "scan_fine_points": 9, "scan_half_width_v": 0.7})
    board.open()
    camera.laser_spot = lambda: (*board.position(), board.laser_on or board.laser_assumed_on)
    scan = FiberScan(lambda: board, recorder, camera)

    with pytest.raises(RuntimeError, match="Live"):
        scan.start()  # the camera is not running

    # ROIs on four of the simulated fibers (not on one line), plus one on no fiber.
    centres = [camera._fiber_centres[index] for index in (0, 2, 4, 7)]
    rois = [Roi(f"f{i}", x, y, 20, number=i + 1) for i, (x, y) in enumerate(centres)]
    rois.append(Roi("empty", 100, 100, 30, number=9))
    recorder.set_rois(rois)
    recorder.start_preview()
    try:
        deadline = time.perf_counter() + 5
        while recorder.latest_roi_means()[0] == 0 and time.perf_counter() < deadline:
            time.sleep(0.01)
        scan.start()
        with pytest.raises(RuntimeError, match="already"):
            scan.start()
        deadline = time.perf_counter() + 60
        while scan.is_running() and time.perf_counter() < deadline:
            time.sleep(0.05)
        status = scan.status()
    finally:
        scan.stop()
        recorder.close()

    assert status["error"] == "" and status["phase"] == "done"
    result = status["result"]
    assert [fiber["found"] for fiber in result["fibers"]] == [True, True, True, True, False]
    for fiber, (x, y) in zip(result["fibers"], centres):
        # The voltage found must put the simulated spot on the fiber centre.
        spot_x, spot_y = camera.spot_pixel(fiber["x_v"], fiber["y_v"])
        assert np.hypot(spot_x - x, spot_y - y) < 15
    assert result["fit_error_px"] < 8
    # The fit predicts the voltages of a fiber that was not used.
    other_x, other_y = camera._fiber_centres[8]
    x_v, y_v = apply_affine(result["sensor_to_volts"], [other_x, other_y])[0]
    spot_x, spot_y = camera.spot_pixel(x_v, y_v)
    assert np.hypot(spot_x - other_x, spot_y - other_y) < 20
    # Afterwards: laser off, mirrors parked.
    assert not board.laser_on and not board.laser_assumed_on and board.position() == (0.0, 0.0)

    # The result goes into the _config.h5 as its own group.
    path = tmp_path / "test_config.h5"
    files.write_config_h5(
        path, "test", 50, "", {}, "simulated",
        sections={"galvo_calibration": calibration.result_for_config(result)},
    )
    saved = files.read_h5(path)["galvo_calibration"]
    assert saved["fiber_number"][0] == 1 and saved["fiber_name"][0] == "f0"
    assert saved["fiber_found"][0] and np.isfinite(saved["x_v"][0])
    last = saved["fiber_name"].index("empty")
    assert saved["fiber_number"][last] == 9 and not saved["fiber_found"][last]
    assert np.isnan(saved["x_v"][last])
    assert saved["sensor_to_volts"].shape == (2, 3)
