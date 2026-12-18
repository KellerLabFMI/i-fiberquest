"""Named fiber sets: the ROIs of one fiber bundle, saved under a name.

The fiber positions belong to the patch cable on the rig, not to one mouse or
one recording. A fiber set is the list of ROIs (name, position, radius,
color) of one cable, for example "standard patch cable" or "two fiber test".

Each set is one text file <name>.csv in the fiber set folder (see the
configuration file), in the same format as the ROI file of a recording.
Saving over a set replaces it; no older versions are kept. Every recording
has its own copy of the ROIs it used, so old data stay traceable.

Positions in a set are in pixels of the whole sensor, so the same set is
right for any camera region (the recorded region or the full frame). The file
says so in its first line. The ROI file of a recording is in pixels of the
saved movie instead. A region is (x, y, binning): the corner of the camera
region on the sensor and the binning. Older sets have no first line; they are
in pixels of the image they were made on and are loaded as they are.
"""

from dataclasses import replace
from pathlib import Path

from fiberquest.engine.files import load_rois, save_rois

SENSOR_PIXELS_NOTE = "positions in sensor pixels"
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


def to_sensor(rois, region):
    """Copies of the ROIs with image pixels turned into sensor pixels."""
    x0, y0, binning = region
    return [
        replace(roi, x=x0 + roi.x * binning, y=y0 + roi.y * binning, radius=roi.radius * binning)
        for roi in rois
    ]


def to_image(rois, region):
    """Copies of the ROIs with sensor pixels turned into pixels of the image of this region."""
    x0, y0, binning = region
    return [
        replace(roi, x=(roi.x - x0) / binning, y=(roi.y - y0) / binning, radius=roi.radius / binning)
        for roi in rois
    ]


def load_fiber_set(folder, name, region=None):
    """Return the ROIs of a fiber set as a list of Roi.

    region: the camera region in use. With it the ROIs come back in pixels of
    the image; without it as they are in the file.
    """
    path = _path(folder, name)
    rois = load_rois(path)
    with open(path, "r", encoding="utf-8") as f:
        in_sensor_pixels = f.readline().strip() == f"# {SENSOR_PIXELS_NOTE}"
    if in_sensor_pixels and region is not None:
        rois = to_image(rois, region)
    return rois


def save_fiber_set(folder, name, rois, region=None):
    """Save ROIs under this name. A set with the same name is replaced.

    region: the camera region the ROIs were drawn on. With it the set is
    saved in sensor pixels.
    """
    path = _path(folder, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    if region is None:
        save_rois(path, rois)
    else:
        save_rois(path, to_sensor(rois, region), comment=SENSOR_PIXELS_NOTE)
    return path


def delete_fiber_set(folder, name):
    """Delete the file of a fiber set. Recordings keep their own copy of the ROIs."""
    _path(folder, name).unlink(missing_ok=True)
