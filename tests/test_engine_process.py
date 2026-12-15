"""The acquisition process: same camera and recorder, but in their own process."""

import time

import pytest

from zapmap.engine import files
from zapmap.engine.config import Config
from zapmap.engine.engine_process import EngineProcess
from zapmap.engine.traces import Roi

ROIS = [Roi("a", 30, 30, 10), Roi("b", 60, 40, 10)]


@pytest.fixture
def engine(tmp_path):
    config = Config(
        save_folder=str(tmp_path / "data"), stack_id_file=str(tmp_path / "data" / "stackid.txt")
    )
    engine = EngineProcess("simulated", config)
    # Small and fast, so the test is quick.
    engine.camera.set_setting("roi_x", 250)
    engine.camera.set_setting("roi_y", 250)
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
    movie = files.read_pid(tmp_path / "data" / f"{name}.pid")
    assert movie.shape == (150, 80, 100)


def test_closing_the_window_side_closes_the_files(engine, tmp_path):
    name = engine.recorder.start_recording(ROIS)
    time.sleep(0.5)
    engine.close()  # no stop() first
    assert not engine.is_alive()
    movie = files.read_pid(tmp_path / "data" / f"{name}.pid")
    assert movie.shape[0] > 10
