import json
import shutil
from datetime import datetime

import h5py
import numpy as np
import pytest
import tifffile

from fiberquest.engine import files
from fiberquest.engine.camera import create_camera
from fiberquest.engine.traces import Roi


def test_tif_round_trip(tmp_path):
    rng = np.random.default_rng(0)
    frames = rng.integers(0, 65535, (5, 6, 4), dtype=np.uint16)  # 5 frames, 6 high, 4 wide
    path = tmp_path / "movie.tif"

    writer = files.TifWriter(path, fps=50)
    for frame in frames:
        writer.write(frame)
    writer.close()
    writer.close()  # closing twice is fine

    assert writer.n_frames == 5
    assert np.array_equal(files.read_tif(path), frames)


def test_tif_header_says_how_it_was_recorded(tmp_path):
    path = tmp_path / "movie.tif"
    writer = files.TifWriter(path, fps=50, acquisition_start="2026-12-21T14:43:40.123")
    writer.write(np.zeros((3, 3), dtype=np.uint16))
    writer.write(np.zeros((3, 3), dtype=np.uint16))
    writer.close()

    header = files.read_tif_header(path)
    assert header["technique"] == "fiber_photometry"
    assert header["fps"] == 50.0
    assert header["acquisition_start"] == "2026-12-21T14:43:40.123"
    assert header["software"].startswith("FiberQuest")

    with tifffile.TiffFile(path) as tif:
        assert tif.is_bigtiff
        # Plain JSON in the standard tag of the first page, nothing on the others.
        assert set(json.loads(tif.pages[0].description)) == {"technique", "fps", "acquisition_start"}
        assert tif.pages[1].description == ""
        assert tif.pages[0].dtype == np.uint16


def test_tif_start_time_is_local_time_without_a_time_zone(tmp_path):
    path = tmp_path / "movie.tif"
    writer = files.TifWriter(path, fps=50)
    writer.write(np.zeros((3, 3), dtype=np.uint16))
    writer.close()
    text = files.read_tif_header(path)["acquisition_start"]
    start = datetime.fromisoformat(text)
    assert start.tzinfo is None and len(text) == len("2026-12-21T14:43:40.123")
    assert abs((datetime.now() - start).total_seconds()) < 60


def test_tif_is_complete_while_still_open(tmp_path):
    # Like a program that crashes: the file is never closed, a copy of it must be a movie.
    path = tmp_path / "movie.tif"
    writer = files.TifWriter(path, fps=50)
    writer.write(np.full((3, 3), 7, dtype=np.uint16))
    writer.write(np.full((3, 3), 8, dtype=np.uint16))
    copy = tmp_path / "copy.tif"
    shutil.copy(path, copy)
    writer.close()
    movie = files.read_tif(copy)
    assert movie.shape == (2, 3, 3) and movie[1, 0, 0] == 8
    assert files.read_tif_header(copy)["fps"] == 50.0


def test_tif_without_frames_is_an_empty_movie(tmp_path):
    path = tmp_path / "movie.tif"
    files.TifWriter(path, fps=50).close()
    assert files.read_tif(path).shape[0] == 0
    assert files.read_tif_header(path) == {}


def test_config_h5_holds_everything(tmp_path):
    camera = create_camera("simulated")
    rois = [
        Roi("fiber 1", 10.5, 20.25, 8.0, color="#4dd0e1", number=3),
        Roi("background, far", 100.0, 5.0, 12.5, is_background=True, number=1),
    ]
    path = tmp_path / "S1-T7_config.h5"
    files.write_config_h5(
        path, "S1-T7", 50, "2026-12-21T14:43:40.123", camera.list_settings(), camera.model,
        "internal", "cable A", rois,
        sections={
            "galvo_calibration": {"summary": "ok", "x_v": [0.1, float("nan")], "fit": np.eye(2)},
            "protocol": {"seed": 4, "tables": {"trials": {"trial": [1, 2], "name": ["a", "b"]}}},
            "settings": {"hardware": {"board": "simulated"}, "presets": [1.0, 2.5]},
            "empty": {},
        },
    )
    values = files.read_h5(path)
    assert values["stack_name"] == "S1-T7" and values["technique"] == "fiber_photometry"
    assert values["fps"] == 50.0 and values["acquisition_start"] == "2026-12-21T14:43:40.123"
    assert values["movie_file"] == "S1-T7.tif" and values["aux_file"] == "S1-T7_aux.h5"
    assert values["frames_saved"] == 0 and not values["finished"]
    assert values["trigger_mode"] == "internal" and values["fiber_set"] == "cable A"
    for name in [
        "frame_rate_hz", "exposure_ms", "roi_x", "roi_y", "roi_width", "roi_height",
        "binning", "bit_depth", "camera_model",
    ]:
        assert name in values["camera"]
    assert values["camera"]["camera_model"] == camera.model
    assert files.rois_from_config(values) == rois
    assert values["galvo_calibration"]["summary"] == "ok"
    assert np.isnan(values["galvo_calibration"]["x_v"][1])
    assert values["galvo_calibration"]["fit"].shape == (2, 2)
    assert values["protocol"]["seed"] == 4
    assert values["protocol"]["trials"]["name"] == ["a", "b"]
    assert list(values["protocol"]["trials"]["trial"]) == [1, 2]
    assert values["settings"]["hardware"]["board"] == "simulated"
    # True and false are saved as 1 and 0, which MATLAB reads as numbers.
    with h5py.File(path, "r") as f:
        assert f.attrs["finished"].dtype == np.uint8
        assert f["rois/is_background"].dtype == np.uint8
    assert "empty" not in values

    files.finish_config_h5(path, 123, 2)
    values = files.read_h5(path)
    assert values["frames_saved"] == 123 and values["frames_dropped"] == 2 and values["finished"]
    assert "acquisition_end" in values

    # Never replaces a file that exists.
    with pytest.raises(OSError):
        files.write_config_h5(path, "S1-T7", 50, "", {}, "x")


def test_config_h5_accepts_a_settings_dictionary_and_no_rois(tmp_path):
    path = tmp_path / "config.h5"
    files.write_config_h5(path, "S1-T1", 50, "", {"exposure_ms": 5.0, "odd": None}, "some camera")
    values = files.read_h5(path)
    assert values["camera"]["exposure_ms"] == 5.0
    assert files.rois_from_config(values) == []


def test_aux_h5_signals_are_described(tmp_path):
    rois = [Roi("a", 1, 1, 1, number=1), Roi("b", 2, 2, 1, number=2)]
    path = tmp_path / "S1-T7_aux.h5"
    writer = files.AuxWriter(path, "S1-T7", 50, "2026-12-21T14:43:40.123", rois)
    writer.write(100.0, {"camera_frame_number": 1, "camera_time_s": 0.5}, [1.5, 2.0])
    writer.write(100.02, {}, [3.0, float("nan")])
    writer.close()
    writer.close()  # closing twice is fine
    assert writer.n_rows == 2

    with h5py.File(path, "r") as f:
        assert f.attrs["stack_name"] == "S1-T7"
        assert f.attrs["config_file"] == "S1-T7_config.h5"
        for name in [
            "frames/computer_time_s", "frames/camera_frame_number", "frames/camera_time_s",
            "roi_traces/values",
        ]:
            signal = f[name]
            assert signal.shape[0] == 2
            assert signal.attrs["description"] and signal.attrs["unit"]
            assert signal.attrs["sampling_rate_hz"] == 50.0
        assert np.allclose(f["frames/computer_time_s"][()], [0.0, 0.02])
        assert f["frames/camera_frame_number"][()].tolist() == [1, -1]
        assert f["frames/camera_time_s"][0] == 0.5 and np.isnan(f["frames/camera_time_s"][1])
        values = f["roi_traces/values"]
        assert values.shape == (2, 2) and values[0].tolist() == [1.5, 2.0]
        assert list(values.attrs["roi_names"]) == ["a", "b"]
        assert values.attrs["roi_numbers"].tolist() == [1, 2]


def test_aux_h5_writes_while_recording(tmp_path, monkeypatch):
    monkeypatch.setattr(files.AuxWriter, "WRITE_EVERY_S", 0.0)  # write every row at once
    writer = files.AuxWriter(tmp_path / "S1-T1_aux.h5", "S1-T1", 50, "", [])
    writer.write(1.0, {}, [])
    writer.write(1.1, {}, [])
    assert writer.n_rows == 2  # on disk before the file is closed
    writer.close()
    saved = files.read_h5(tmp_path / "S1-T1_aux.h5")
    assert saved["frames"]["computer_time_s"].shape == (2,)
    assert "roi_traces" not in saved  # no ROIs, no traces


def test_stack_id_increments(tmp_path):
    stack_id_file = tmp_path / "new_folder" / "stackid.txt"
    assert files.next_stack_id(stack_id_file) == 1
    assert files.next_stack_id(stack_id_file) == 2
    stack_id_file.write_text("41\n")
    assert files.next_stack_id(stack_id_file) == 42
    assert stack_id_file.read_text().strip() == "42"


def test_stack_id_errors_are_clear(tmp_path):
    bad_file = tmp_path / "stackid.txt"
    bad_file.write_text("not a number")
    with pytest.raises(RuntimeError, match="stackID"):
        files.next_stack_id(bad_file)

    # A folder that cannot be made: its "parent" is a file.
    with pytest.raises(RuntimeError, match="stackID"):
        files.next_stack_id(bad_file / "sub" / "stackid.txt")


def test_stack_name():
    assert files.stack_name("S1-T", 123) == "S1-T123"


def test_rois_round_trip(tmp_path):
    rois = [
        Roi("fiber 1", 10.5, 20.25, 8.0, color="#4dd0e1", number=3),
        Roi("background, far", 100.0, 5.0, 12.5, is_background=True, number=1),
    ]
    path = tmp_path / "rois.csv"
    files.save_rois(path, rois)
    assert files.load_rois(path) == rois
    assert path.read_text().splitlines()[0] == "name,x,y,radius,is_background,color,number"


def test_roi_file_without_color_column_still_loads(tmp_path):
    path = tmp_path / "old_rois.csv"
    path.write_text("name,x,y,radius,is_background\nfiber1,10,20,8,0\n")
    # No number column either: numbered in file order.
    assert files.load_rois(path) == [Roi("fiber1", 10.0, 20.0, 8.0, number=1)]


def test_config_h5_is_finished_even_if_someone_reads_it(tmp_path):
    import threading

    path = tmp_path / "S1-T1_config.h5"
    files.write_config_h5(path, "S1-T1", 50, "", {}, "some camera")
    reader = h5py.File(path, "r")  # for example a viewer that has the file open
    threading.Timer(0.5, reader.close).start()
    files.finish_config_h5(path, 10)
    assert files.read_h5(path)["frames_saved"] == 10
