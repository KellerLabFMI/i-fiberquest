import pytest

from fiberquest.engine import fiber_sets
from fiberquest.engine.traces import Roi

ROIS = [
    Roi("fiber1", 10, 20, 5, color="#ff0000", number=1),
    Roi("background", 50, 60, 8, is_background=True, number=2),
]


def test_save_list_and_load(tmp_path):
    assert fiber_sets.list_fiber_sets(tmp_path / "missing") == []
    fiber_sets.save_fiber_set(tmp_path, "two fiber test", ROIS)
    fiber_sets.save_fiber_set(tmp_path, "Standard cable", ROIS[:1])
    assert fiber_sets.list_fiber_sets(tmp_path) == ["Standard cable", "two fiber test"]
    assert fiber_sets.load_fiber_set(tmp_path, "two fiber test") == ROIS


def test_saving_again_replaces_the_set(tmp_path):
    fiber_sets.save_fiber_set(tmp_path, "cable", ROIS)
    fiber_sets.save_fiber_set(tmp_path, "cable", ROIS[:1])
    assert fiber_sets.load_fiber_set(tmp_path, "cable") == ROIS[:1]
    assert [path.name for path in tmp_path.iterdir()] == ["cable.csv"]  # no old versions kept


def test_delete(tmp_path):
    fiber_sets.save_fiber_set(tmp_path, "a", ROIS)
    fiber_sets.save_fiber_set(tmp_path, "b", ROIS)
    fiber_sets.delete_fiber_set(tmp_path, "b")
    assert fiber_sets.list_fiber_sets(tmp_path) == ["a"]
    fiber_sets.delete_fiber_set(tmp_path, "b")  # deleting twice is not an error


def test_bad_names_are_refused(tmp_path):
    for name in ["", "  ", "a/b", "..\\x", ".hidden", "what?"]:
        with pytest.raises(ValueError):
            fiber_sets.save_fiber_set(tmp_path, name, ROIS)


def test_sets_are_kept_in_sensor_pixels(tmp_path):
    # Drawn on the 160 x 400 region in the middle of a 1200 x 1200 sensor.
    recorded = (400, 520, 1)
    fiber_sets.save_fiber_set(tmp_path, "cable", ROIS, region=recorded)
    in_file = fiber_sets.load_fiber_set(tmp_path, "cable")
    assert (in_file[0].x, in_file[0].y, in_file[0].radius) == (410, 540, 5)
    # The same set on the same region, and on the full frame.
    assert fiber_sets.load_fiber_set(tmp_path, "cable", region=recorded) == ROIS
    full = fiber_sets.load_fiber_set(tmp_path, "cable", region=(0, 0, 1))
    assert (full[0].x, full[0].y) == (410, 540)
    # With 2 x 2 binning everything is half as large.
    binned = fiber_sets.load_fiber_set(tmp_path, "cable", region=(400, 520, 2))
    assert (binned[0].x, binned[0].y, binned[0].radius) == (5, 10, 2.5)


def test_older_sets_without_the_note_load_as_they_are(tmp_path):
    fiber_sets.save_fiber_set(tmp_path, "old", ROIS)
    assert fiber_sets.load_fiber_set(tmp_path, "old", region=(400, 520, 1)) == ROIS
