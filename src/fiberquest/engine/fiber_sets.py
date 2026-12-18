"""Named fiber sets: the ROIs of one fiber bundle, saved under a name.

The fiber positions belong to the patch cable on the rig, not to one mouse or
one recording. A fiber set is the list of ROIs (name, position, radius,
color) of one cable, for example "standard patch cable" or "two fiber test".

Each set is one text file <name>.csv in the fiber set folder (see the
configuration file), in the same format as the ROI file of a recording.
Saving over a set replaces it; no older versions are kept. Every recording
has its own copy of the ROIs it used, so old data stay traceable.

Later the laser aim of each fiber will be computed from the centre of its ROI
(galvo calibration against the camera). Nothing for that is stored here yet.
"""

from pathlib import Path

from fiberquest.engine.files import load_rois, save_rois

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


def save_fiber_set(folder, name, rois):
    """Save ROIs under this name. A set with the same name is replaced."""
    path = _path(folder, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    save_rois(path, rois)
    return path


def delete_fiber_set(folder, name):
    """Delete the file of a fiber set. Recordings keep their own copy of the ROIs."""
    _path(folder, name).unlink(missing_ok=True)
