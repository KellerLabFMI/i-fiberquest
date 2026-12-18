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
