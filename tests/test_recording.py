import collections
import time

import numpy as np
import pytest

from fiberquest.engine import files, recording
from fiberquest.engine.camera import create_camera
from fiberquest.engine.config import Config
from fiberquest.engine.recording import Recorder
from fiberquest.engine.traces import Roi, number_rois, roi_means

ROIS = [Roi("a", 30, 30, 10), Roi("b", 60, 40, 10), Roi("bg", 5, 5, 3, is_background=True)]


@pytest.fixture
def recorder(tmp_path):
    camera = create_camera("simulated")
    camera.open()
    # Small and fast, so the test is quick. This part contains one fiber.
    camera.set_setting("roi_width", 100)
    camera.set_setting("roi_height", 80)
    camera.set_setting("exposure_ms", 1)
    camera.set_setting("frame_rate_hz", 100)
    config = Config(
        save_folder=str(tmp_path / "data"), stack_id_file=str(tmp_path / "data" / "stackid.txt")
    )
    recorder = Recorder(camera, config)
    yield recorder
    recorder.close()


def wait_for(condition, timeout=3.0):
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("waited too long")


def test_recording_makes_all_files(recorder, tmp_path):
    name = recorder.start_recording(ROIS)
    assert name == "S1-T1"
    time.sleep(1.0)
    status = recorder.status()
    assert status["running"] and status["recording"]
    assert status["stack_name"] == name
    assert 80 < status["frame_rate_hz"] < 120
    assert status["disk_free_gb"] > 0
    assert status["error"] is None
    recorder.stop()
    recorder.stop()  # twice is fine

    status = recorder.status()
    assert not status["running"] and not status["recording"]
    assert status["frames_dropped"] == 0
    assert status["error"] is None
    n_frames = status["frames_saved"]
    assert 60 < n_frames < 130

    folder = tmp_path / "data"
    movie = files.read_tif(folder / f"{name}.tif")
    assert movie.shape == (n_frames, 80, 100)
    header = files.read_tif_header(folder / f"{name}.tif")
    assert header["technique"] == "fiber_photometry" and header["fps"] == 100.0

    config = files.read_h5(folder / f"{name}_config.h5")
    assert config["frames_saved"] == n_frames and config["finished"]
    assert config["stack_name"] == name and config["fps"] == 100.0
    assert config["acquisition_start"] == header["acquisition_start"]
    assert config["trigger_mode"] == "internal"
    assert config["camera"]["roi_width"] == 100
    assert files.rois_from_config(config) == number_rois(list(ROIS))
    # The program settings are in the file too.
    assert config["settings"]["file_prefix"] == "S1-T"

    aux = files.read_h5(folder / f"{name}_aux.h5")
    assert aux["frames"]["computer_time_s"].shape == (n_frames,)
    values = aux["roi_traces"]["values"]
    assert values.shape == (n_frames, 3)
    # The saved trace is the ROI mean of the saved frame.
    assert np.allclose(values[0], roi_means(movie[0], ROIS))
    assert np.allclose(values[-1], roi_means(movie[-1], ROIS))

    # Three files and the stackID counter, nothing else.
    assert sorted(path.name for path in folder.iterdir()) == [
        f"{name}.tif", f"{name}_aux.h5", f"{name}_config.h5", "stackid.txt",
    ]

    # The next recording gets the next stackID.
    assert recorder.start_recording(ROIS) == "S1-T2"
    recorder.stop()


def test_movie_is_readable_during_the_recording(recorder, tmp_path):
    name = recorder.start_recording(ROIS)
    wait_for(lambda: recorder.status()["frames_saved"] >= 10)
    movie = files.read_tif(tmp_path / "data" / f"{name}.tif")  # file still open
    assert movie.shape[0] >= 10
    assert movie.shape[1:] == (80, 100)
    recorder.stop()


def test_preview_saves_nothing_and_gives_traces(recorder, tmp_path):
    frames, values = recorder.new_trace_samples()
    assert frames.shape == (0,) and values.shape == (0, 0)

    recorder.set_rois(ROIS)
    recorder.start_preview()
    recorder.start_preview()  # already running: nothing happens
    wait_for(lambda: recorder.latest_frame() is not None)
    time.sleep(0.2)
    frame = recorder.latest_frame()
    assert frame.dtype == np.uint16 and frame.shape == (80, 100)

    frames, values = recorder.new_trace_samples()
    assert frames.ndim == 1 and len(frames) > 5
    assert values.shape == (len(frames), 3)
    assert np.all(np.diff(frames) == 1)  # no frame skipped

    # Changing the ROIs drops the old samples, so every row has the new width.
    recorder.set_rois(ROIS[:2])
    time.sleep(0.1)
    frames, values = recorder.new_trace_samples()
    assert values.shape == (len(frames), 2)

    status = recorder.status()
    assert status["running"] and not status["recording"]
    assert status["stack_name"] is None
    recorder.stop()
    assert not (tmp_path / "data").exists() or list((tmp_path / "data").glob("*.tif")) == []

    frames, values = recorder.new_trace_samples()
    frames, values = recorder.new_trace_samples()
    assert frames.shape == (0,) and values.shape == (0, 2)


def test_recording_starts_while_preview_runs(recorder):
    recorder.start_preview()
    wait_for(lambda: recorder.latest_frame() is not None)
    name = recorder.start_recording(ROIS)
    with pytest.raises(RuntimeError):
        recorder.start_recording(ROIS)
    with pytest.raises(RuntimeError):
        recorder.start_preview()
    wait_for(lambda: recorder.status()["frames_saved"] >= 5)
    recorder.stop()
    assert recorder.status()["stack_name"] == name


def test_changed_config_is_used_at_next_recording(recorder, tmp_path):
    recorder.config.save_folder = str(tmp_path / "other")
    recorder.config.stack_id_file = str(tmp_path / "other_id" / "id.txt")
    (tmp_path / "other_id").mkdir()
    (tmp_path / "other_id" / "id.txt").write_text("99")
    name = recorder.start_recording(ROIS)
    wait_for(lambda: recorder.status()["frames_saved"] >= 3)
    recorder.stop()
    assert name == "S1-T100"
    assert (tmp_path / "other" / "S1-T100.tif").exists()


def test_low_disk_space_refuses_to_record(recorder, tmp_path, monkeypatch):
    Usage = collections.namedtuple("Usage", "total used free")
    monkeypatch.setattr(recording.shutil, "disk_usage", lambda path: Usage(100e9, 99e9, 1e9))
    with pytest.raises(RuntimeError, match="disk space"):
        recorder.start_recording(ROIS)
    assert not recorder.status()["recording"]
    assert not (tmp_path / "data" / "stackid.txt").exists()  # no stackID was used


def test_external_trigger_fails_cleanly_with_simulated_camera(recorder, tmp_path):
    with pytest.raises(RuntimeError, match="NI board"):
        recorder.start_recording(ROIS, trigger_mode="external")
    status = recorder.status()
    assert not status["running"] and not status["recording"]
    # Files are closed and valid (empty movie), and a new recording works.
    assert files.read_tif(tmp_path / "data" / "S1-T1.tif").shape[0] == 0
    assert recorder.start_recording(ROIS) == "S1-T2"
    recorder.stop()


def test_camera_error_is_reported_and_files_are_closed(recorder, tmp_path):
    name = recorder.start_recording(ROIS)
    wait_for(lambda: recorder.status()["frames_saved"] >= 5)

    def broken_get_frame():
        raise RuntimeError("camera unplugged")

    recorder.camera.get_frame = broken_get_frame
    wait_for(lambda: not recorder.status()["running"])
    wait_for(lambda: not recorder.status()["recording"])
    status = recorder.status()
    assert "camera unplugged" in status["error"]
    del recorder.camera.get_frame
    recorder.stop()

    movie = files.read_tif(tmp_path / "data" / f"{name}.tif")
    config = files.read_h5(tmp_path / "data" / f"{name}_config.h5")
    assert config["frames_saved"] == movie.shape[0] >= 5
    aux = files.read_h5(tmp_path / "data" / f"{name}_aux.h5")
    assert aux["roi_traces"]["values"].shape[0] == movie.shape[0]


def test_write_error_is_reported(recorder, monkeypatch):
    def broken_write(self, frame):
        raise OSError("disk full")

    monkeypatch.setattr(files.TifWriter, "write", broken_write)
    recorder.start_recording(ROIS)
    wait_for(lambda: recorder.status()["error"] is not None)
    wait_for(lambda: recorder.status()["frames_dropped"] > 0)
    recorder.stop()
    status = recorder.status()
    assert "disk full" in status["error"]
    assert status["frames_saved"] == 0


def test_recording_with_fixed_length_stops_by_itself(recorder, tmp_path):
    name = recorder.start_recording(ROIS, n_frames=30)
    wait_for(lambda: not recorder.status()["recording"])
    recorder.stop()
    assert recorder.status()["frames_saved"] == 30
    movie = files.read_tif(tmp_path / "data" / f"{name}.tif")
    assert movie.shape[0] == 30


def test_aux_file_has_one_row_per_saved_frame(recorder, tmp_path):
    name = recorder.start_recording(ROIS, n_frames=20)
    wait_for(lambda: not recorder.status()["recording"])
    recorder.stop()
    frames = files.read_h5(tmp_path / "data" / f"{name}_aux.h5")["frames"]
    assert frames["computer_time_s"].shape == (20,)
    # No gap: the camera lost no frame.
    assert frames["camera_frame_number"].tolist() == list(range(1, 21))


def test_frame_rate_for_the_files_can_be_given(recorder, tmp_path):
    name = recorder.start_recording(ROIS, n_frames=5, fps=50)
    wait_for(lambda: not recorder.status()["recording"])
    recorder.stop()
    assert files.read_tif_header(tmp_path / "data" / f"{name}.tif")["fps"] == 50.0


def test_aux_write_error_does_not_stop_the_movie(recorder, tmp_path, monkeypatch):
    def broken_write(self, computer_time, frame_info, roi_values):
        raise OSError("aux disk problem")

    monkeypatch.setattr(files.AuxWriter, "write", broken_write)
    name = recorder.start_recording(ROIS, n_frames=30)
    wait_for(lambda: not recorder.status()["recording"])
    recorder.stop()
    status = recorder.status()
    assert "aux disk problem" in status["error"] and "movie is still being saved" in status["error"]
    assert status["frames_saved"] == 30 and status["frames_dropped"] == 0
    assert files.read_tif(tmp_path / "data" / f"{name}.tif").shape[0] == 30
    assert files.read_h5(tmp_path / "data" / f"{name}_config.h5")["frames_saved"] == 30
