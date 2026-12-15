import pytest

from zapmap.engine import fiber_sets
from zapmap.engine.traces import Roi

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


def test_saving_again_keeps_the_old_version(tmp_path):
    fiber_sets.save_fiber_set(tmp_path, "cable", ROIS)
    fiber_sets.save_fiber_set(tmp_path, "cable", ROIS[:1])
    fiber_sets.save_fiber_set(tmp_path, "cable", [])
    assert fiber_sets.load_fiber_set(tmp_path, "cable") == []
    old = sorted((tmp_path / "history").glob("cable_*.csv"))
    assert len(old) == 2  # also when both saves fall in the same second
    assert fiber_sets.list_fiber_sets(tmp_path) == ["cable"]  # history is not listed


def test_rename_and_delete(tmp_path):
    fiber_sets.save_fiber_set(tmp_path, "a", ROIS)
    fiber_sets.save_fiber_set(tmp_path, "b", ROIS)
    with pytest.raises(ValueError):
        fiber_sets.rename_fiber_set(tmp_path, "a", "b")
    fiber_sets.rename_fiber_set(tmp_path, "a", "c")
    assert fiber_sets.list_fiber_sets(tmp_path) == ["b", "c"]
    fiber_sets.delete_fiber_set(tmp_path, "b")
    assert fiber_sets.list_fiber_sets(tmp_path) == ["c"]
    assert len(list((tmp_path / "history").glob("b_*_deleted.csv"))) == 1  # kept, not thrown away


def test_bad_names_are_refused(tmp_path):
    for name in ["", "  ", "a/b", "..\\x", ".hidden", "what?"]:
        with pytest.raises(ValueError):
            fiber_sets.save_fiber_set(tmp_path, name, ROIS)
