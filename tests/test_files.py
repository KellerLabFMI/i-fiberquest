import configparser

import numpy as np
import pytest

from fiberquest.engine import files
from fiberquest.engine.camera import create_camera
from fiberquest.engine.traces import Roi


def test_pid_round_trip(tmp_path):
    rng = np.random.default_rng(0)
    frames = rng.integers(0, 65535, (5, 6, 4), dtype=np.uint16)  # 5 frames, 6 high, 4 wide
    path = tmp_path / "movie.pid"

    writer = files.PidWriter(path)
    for frame in frames:
        writer.write(frame)
    writer.close()
    writer.close()  # closing twice is fine

    assert writer.n_frames == 5
    assert np.array_equal(files.read_pid(path), frames)


def test_pid_raw_bytes(tmp_path):
    frame = np.array([[1, 2, 3], [4, 5, 6]], dtype=np.uint16)  # 2 high, 3 wide
    path = tmp_path / "movie.pid"
    writer = files.PidWriter(path)
    writer.write(frame)
    writer.close()

    raw = np.frombuffer(path.read_bytes(), dtype="<u2")
    # height, width, then the pixels column by column
    assert raw.tolist() == [2, 3, 1, 4, 2, 5, 3, 6]


def test_pid_is_readable_while_still_open(tmp_path):
    # Like a recording that is stopped early or a program that crashes.
    path = tmp_path / "movie.pid"
    writer = files.PidWriter(path)
    writer.write(np.full((3, 3), 7, dtype=np.uint16))
    writer.write(np.full((3, 3), 8, dtype=np.uint16))
    movie = files.read_pid(path)
    writer.close()
    assert movie.shape == (2, 3, 3)


def test_read_pid_ignores_incomplete_last_frame(tmp_path):
    path = tmp_path / "movie.pid"
    writer = files.PidWriter(path)
    writer.write(np.ones((3, 3), dtype=np.uint16))
    writer.close()
    with open(path, "ab") as f:
        f.write(np.array([3, 3, 1, 1], dtype="<u2").tobytes())
    assert files.read_pid(path).shape == (1, 3, 3)


def test_pii_has_required_fields(tmp_path):
    camera = create_camera("simulated")
    path = tmp_path / "movie.pii"
    files.write_pii(path, camera.list_settings(), 123, camera.model, "internal")

    pii = configparser.ConfigParser()
    pii.read(path)
    section = pii["camera"]
    for name in [
        "frame_rate_hz", "exposure_ms", "roi_x", "roi_y", "roi_width", "roi_height",
        "binning", "bit_depth", "frames_saved", "camera_model", "trigger_mode",
    ]:
        assert name in section
    assert section["frames_saved"] == "123"
    assert section["camera_model"] == camera.model
    assert section["trigger_mode"] == "internal"


def test_pii_accepts_a_dictionary(tmp_path):
    path = tmp_path / "movie.pii"
    files.write_pii(path, {"exposure_ms": 5.0}, 1, "some camera")
    pii = configparser.ConfigParser()
    pii.read(path)
    assert pii["camera"]["exposure_ms"] == "5.0"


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


def test_trace_writer(tmp_path):
    path = tmp_path / "traces.csv"
    writer = files.TraceWriter(path, ["a", "b"])
    writer.write(1, [1.5, 2.0])
    writer.write(2, [3.0, float("nan")])
    writer.close()
    lines = path.read_text().splitlines()
    assert lines == ["frame,a,b", "1,1.500,2.000", "2,3.000,nan"]
