"""The acquisition process: same camera and recorder, but in their own process."""

import time

import pytest

from fiberquest.engine import files
from fiberquest.engine.config import Config
from fiberquest.engine.engine_process import EngineProcess
from fiberquest.engine.traces import Roi

ROIS = [Roi("a", 30, 30, 10), Roi("b", 60, 40, 10)]


@pytest.fixture
def engine(tmp_path):
    config = Config(
        save_folder=str(tmp_path / "data"), stack_id_file=str(tmp_path / "data" / "stackid.txt")
    )
    engine = EngineProcess("simulated", config)
    # Small and fast, so the test is quick.
    engine.camera.set_setting("roi_width", 100)
    engine.camera.set_setting("roi_height", 80)
    engine.camera.set_setting("exposure_ms", 1)
    engine.camera.set_setting("frame_rate_hz", 100)
    yield engine
    engine.close()


def wait_for(condition, timeout=5.0):
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("waited too long")


def test_camera_settings_and_errors_cross_the_process(engine):
    assert engine.camera.get_setting("frame_rate_hz") == 100
    assert engine.camera.max_value == 65535
    assert "roi_width" in [setting.name for setting in engine.camera.list_settings()]
    with pytest.raises(ValueError):
        engine.camera.set_setting("binning", 3)


def test_unknown_camera_fails_with_its_own_error(tmp_path):
    config = Config(save_folder=str(tmp_path), stack_id_file=str(tmp_path / "id.txt"))
    with pytest.raises(RuntimeError, match="PyVCAM"):
        EngineProcess("prime95b", config)  # no camera driver on the test computer


def test_preview_gives_frames_and_traces(engine):
    recorder = engine.recorder
    recorder.set_rois(ROIS)
    recorder.start_preview()
    wait_for(lambda: recorder.latest_frame() is not None)
    frame = recorder.latest_frame()
    assert frame.shape == (80, 100) and frame.dtype.name == "uint16"
    time.sleep(0.3)
    frame_numbers, values = recorder.new_trace_samples()
    assert len(frame_numbers) > 5 and values.shape == (len(frame_numbers), 2)
    recorder.stop()
    assert not recorder.status()["running"]


def test_recording_is_complete_while_this_process_is_busy(engine, tmp_path):
    """A window process that is busy (here: a loop that never rests) costs no frame."""
    recorder = engine.recorder
    name = recorder.start_recording(ROIS, n_frames=150)

    # Keep this process fully busy for the whole recording, like a display that hangs.
    end = time.perf_counter() + 2.0
    while time.perf_counter() < end:
        sum(range(1000))

    wait_for(lambda: not recorder.status()["recording"])
    recorder.stop()
    status = recorder.status()
    assert status["frames_saved"] == 150
    assert status["frames_dropped"] == 0
    assert status["error"] is None
    movie = files.read_tif(tmp_path / "data" / f"{name}.tif")
    assert movie.shape == (150, 80, 100)


def test_closing_the_window_side_closes_the_files(engine, tmp_path):
    name = engine.recorder.start_recording(ROIS)
    time.sleep(0.5)
    engine.close()  # no stop() first
    assert not engine.is_alive()
    movie = files.read_tif(tmp_path / "data" / f"{name}.tif")
    assert movie.shape[0] > 10


# A window-side program that starts an experiment of 300 frames and then dies
# after 1 second (about 100 frames) without any clean-up.
DYING_WINDOW = """
import os, sys, time
from fiberquest.engine.config import Config
from fiberquest.engine.engine_process import EngineProcess
from fiberquest.engine.traces import Roi
folder = sys.argv[1]
engine = EngineProcess("simulated", Config(save_folder=folder, stack_id_file=folder + "/id.txt"),
                       rescue_window_module=sys.argv[2] or None)
for name, value in [("roi_width", 100), ("roi_height", 80), ("exposure_ms", 1), ("frame_rate_hz", 100)]:
    engine.camera.set_setting(name, value)
engine.recorder.start_recording([Roi("a", 30, 30, 10)], n_frames=300)
time.sleep(1.0)
os._exit(1)
"""

# Stands in for the rescue window: connects, waits for the end, closes the engine.
RESCUE_STUB = """
import os, sys, time
from fiberquest.engine.engine_process import KEY_VARIABLE, EngineLink, RemoteRecorder
link = EngineLink(int(sys.argv[1]), bytes.fromhex(os.environ[KEY_VARIABLE]))
recorder = RemoteRecorder(link)
while recorder.status()["recording"]:
    time.sleep(0.1)
recorder.stop()
link.close()
"""


def run_dying_window(tmp_path, rescue_module):
    import os
    import subprocess
    import sys

    (tmp_path / "rescue_stub.py").write_text(RESCUE_STUB)
    data = tmp_path / "data"
    data.mkdir()
    environment = dict(os.environ, PYTHONPATH=str(tmp_path))
    subprocess.run([sys.executable, "-c", DYING_WINDOW, str(data), rescue_module], env=environment)
    return data


def frames_in_config(path):
    """frames_saved of a _config.h5, or None while the file is missing or being written."""
    try:
        values = files.read_h5(path)
    except OSError:
        return None
    return values["frames_saved"] if values["finished"] else None


def test_experiment_finishes_after_the_window_died(tmp_path):
    data = run_dying_window(tmp_path, "rescue_stub")
    wait_for(lambda: frames_in_config(data / "S1-T1_config.h5") == 300, timeout=15)
    assert files.read_tif(data / "S1-T1.tif").shape == (300, 80, 100)


def test_without_rescue_window_the_recording_is_closed_cleanly(tmp_path):
    data = run_dying_window(tmp_path, "")
    wait_for(lambda: frames_in_config(data / "S1-T1_config.h5") is not None, timeout=15)
    movie = files.read_tif(data / "S1-T1.tif")
    assert 50 < movie.shape[0] < 300  # stopped early, but only whole frames
    assert frames_in_config(data / "S1-T1_config.h5") == movie.shape[0]
    aux = files.read_h5(data / "S1-T1_aux.h5")
    assert aux["frames"]["computer_time_s"].shape[0] == movie.shape[0]


def test_board_commands_cross_the_process(engine):
    board = engine.board
    status = board.status()
    assert status["open"] and status["board"] == "Simulated board" and not status["laser_on"]
    board.go_to(1.0, -1.0)
    assert (board.status()["x_v"], board.status()["y_v"]) == (1.0, -1.0)
    with pytest.raises(ValueError, match="limit"):
        board.go_to(9.0, 0)
    board.start_waveform("circle", frequency_hz=20, x_amplitude_v=1, y_amplitude_v=1)
    assert board.status()["scanning"]
    x, y = board.waveform_path()
    assert len(x) == len(y) == 500

    # New settings: the board is closed and opened again with them.
    board.configure({"board": "simulated", "laser_gate_line": "port1/line0", "galvo_x_limit_v": 2.0})
    status = board.status()
    assert not status["scanning"] and status["x_limit_v"] == 2.0 and status["has_laser_gate"]
    board.set_laser(True)
    assert board.status()["laser_on"]
    board.make_safe()
    assert not board.status()["laser_on"]

    # A board that cannot be opened reports why and leaves the camera alone.
    with pytest.raises(RuntimeError):
        board.configure({"board": "ni", "device": "NoSuchDevice"})
    status = board.status()
    assert not status["open"] and status["error"]
    assert engine.camera.get_setting("frame_rate_hz") == 100


def test_laser_commands_cross_the_process(engine):
    laser = engine.laser
    assert laser.status()["laser"] == "none"
    laser.configure({"laser": "simulated", "laser_max_power_mw": 5.0})
    status = laser.status()
    assert status["connected"] and not status["emission_on"]
    laser.set_power_mw(3.0)
    with pytest.raises(ValueError, match="maximum"):
        laser.set_power_mw(8.0)
    laser.set_emission(True)
    wait_for(lambda: laser.status()["emission_on"], timeout=3.0)

    # Power changes only while the gate is closed.
    engine.board.configure({"board": "simulated", "laser_gate_line": "port0/line0"})
    engine.board.set_laser(True)
    with pytest.raises(RuntimeError, match="gate"):
        laser.set_power_mw(1.0)

    # Stop closes the gate but keeps the emission; the laser's make_safe switches it off too.
    engine.board.make_safe()
    assert not engine.board.status()["laser_on"] and laser.status()["emission_on"]
    laser.make_safe()
    assert not laser.status()["emission_on"]


def test_gate_stays_closed_while_the_laser_is_not_connected(engine):
    # An OBIS on a port that does not exist: not connected.
    with pytest.raises(RuntimeError):
        engine.laser.configure({"laser": "obis", "laser_port": "COM_NONE"})
    assert not engine.laser.status()["connected"]
    # The check must survive a new board.
    engine.board.configure({"board": "simulated", "laser_gate_line": "port0/line0"})
    with pytest.raises(RuntimeError, match="not connected"):
        engine.board.set_laser(True)
    assert not engine.board.status()["laser_on"]
    # Gate only (no USB link): the gate works as before.
    engine.laser.configure({"laser": "none"})
    engine.board.set_laser(True)
    assert engine.board.status()["laser_on"]
    engine.board.make_safe()
