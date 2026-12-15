"""Named fiber sets: the ROIs of one fiber bundle, saved under a name.

The fiber positions belong to the patch cable on the rig, not to one mouse or
one recording. A fiber set is the list of ROIs (name, position, radius,
color) of one cable, for example "standard patch cable" or "two fiber test".

Each set is one text file <name>.csv in the fiber set folder (see the
configuration file), in the same format as the ROI file of a recording.
Nothing is ever thrown away: saving over a set, or deleting one, first moves
the old file to the subfolder "history" with the date and time in its name.

Later the laser aim of each fiber will be computed from the centre of its ROI
(galvo calibration against the camera). Nothing for that is stored here yet.
"""

import shutil
from datetime import datetime
from pathlib import Path

from zapmap.engine.files import load_rois, save_rois

HISTORY_FOLDER_NAME = "history"
_FORBIDDEN_CHARACTERS = '\\/:*?"<>|'


def check_name(name):
    """Return the name without spaces around it. Raises ValueError if it cannot be a file name."""
    name = str(name).strip()
    if name == "" or name.startswith(".") or any(c in _FORBIDDEN_CHARACTERS for c in name):
        raise ValueError(
            f"'{name}' cannot be used as the name of a fiber set. "
            f"Use letters, digits, spaces, - and _ (not {_FORBIDDEN_CHARACTERS})."
        )
    return name


def _path(folder, name):
    return Path(folder) / f"{check_name(name)}.csv"


def list_fiber_sets(folder):
    """Names of all saved fiber sets, in alphabetical order."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    return sorted((path.stem for path in folder.glob("*.csv")), key=str.lower)


def load_fiber_set(folder, name):
    """Return the ROIs of a fiber set as a list of Roi."""
    return load_rois(_path(folder, name))


def _move_to_history(path, note=""):
    """Keep an old file: move it to the history folder with the date and time in its name."""
    history = path.parent / HISTORY_FOLDER_NAME
    history.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    target = history / f"{path.stem}_{stamp}{note}.csv"
    number = 2
    while target.exists():  # two saves within the same second
        target = history / f"{path.stem}_{stamp}_{number}{note}.csv"
        number += 1
    shutil.move(str(path), str(target))
    return target


def save_fiber_set(folder, name, rois):
    """Save ROIs under this name. An older version of the set is kept in the history folder."""
    path = _path(folder, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        _move_to_history(path)
    save_rois(path, rois)
    return path


def rename_fiber_set(folder, old_name, new_name):
    old_path = _path(folder, old_name)
    new_path = _path(folder, new_name)
    if new_path.exists():
        raise ValueError(f"There is already a fiber set called '{check_name(new_name)}'.")
    old_path.rename(new_path)


def delete_fiber_set(folder, name):
    """Take a set out of the list. Its file is kept in the history folder."""
    path = _path(folder, name)
    if path.exists():
        _move_to_history(path, note="_deleted")
