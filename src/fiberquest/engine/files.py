"""Output files: stackID, file names, the TIFF movie, the two HDF5 files, ROI text files.

A recording makes three files (docs/specification.md section 6 and
.claude/rules/file-formats.md):

    <name>.tif         the movie, BigTIFF, one page per frame
    <name>_config.h5   all settings and everything else that describes the recording
    <name>_aux.h5      signals recorded during the recording, each with a
                       description, a unit and a sampling rate
"""

import csv
import json
import time
from dataclasses import asdict, is_dataclass
from datetime import datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import h5py
import numpy as np
import tifffile

from fiberquest.engine.traces import Roi, number_rois

# Written to the header of every movie, so a script can tell how a .tif was recorded.
TECHNIQUE = "fiber_photometry"

# Goes up when the layout of the .h5 files changes.
FORMAT_VERSION = 1


def software_name():
    """For example "FiberQuest 0.1.0"."""
    try:
        return f"FiberQuest {version('fiberquest')}"
    except PackageNotFoundError:
        return "FiberQuest"


def now_text():
    """Date and time now as ISO 8601 text, for example "2026-12-21T14:43:40.123".

    Local time of this computer, without a time zone (decided 21 December 2026).
    """
    return datetime.now().isoformat(timespec="milliseconds")


# --- stackID and names -------------------------------------------------------


def next_stack_id(stack_id_file):
    """Read the stackID from the text file, add one, write it back, return it.

    If the file does not exist yet it is created and the first stackID is 1.
    Raises RuntimeError with a plain message if the file cannot be reached.
    (No file lock yet; the counter is local to this computer for now.)
    """
    path = Path(stack_id_file)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            text = path.read_text(encoding="utf-8").strip()
            stack_id = int(text) + 1
        else:
            stack_id = 1
        path.write_text(f"{stack_id}\n", encoding="utf-8")
    except OSError as error:
        raise RuntimeError(
            f"Cannot reach the stackID file {path}. Not recording. ({error})"
        ) from error
    except ValueError:
        raise RuntimeError(
            f"The stackID file {path} does not contain a single whole number. Not recording."
        ) from None
    return stack_id


def stack_name(prefix, stack_id):
    """Base name of all files of one recording, for example "S1-T123"."""
    return f"{prefix}{stack_id}"


# --- .tif movie --------------------------------------------------------------


class TifWriter:
    """Writes the movie as a BigTIFF file, one page per frame, frame by frame.

    The ImageDescription tag of the first page holds a short JSON text:
    {"technique": ..., "fps": ..., "acquisition_start": ...}. The Software tag
    holds the name and version of this program. Read both with read_tif_header.
    """

    def __init__(self, path, fps, acquisition_start=None, technique=TECHNIQUE):
        self.path = Path(path)
        self.n_frames = 0
        self._description = json.dumps(
            {
                "technique": str(technique),
                "fps": float(fps),
                "acquisition_start": acquisition_start or now_text(),
            }
        )
        self._software = software_name()
        self._tif = tifffile.TiffWriter(self.path, bigtiff=True)

    def write(self, frame):
        """Append one frame (2D array, height x width)."""
        # contiguous=False: every frame is a complete page, written now. (With
        # contiguous=True tifffile writes the page list only when the file is closed,
        # so a crash would leave a movie of one frame.)
        self._tif.write(
            frame.astype(np.uint16, copy=False),
            photometric="minisblack",
            contiguous=False,
            description=self._description if self.n_frames == 0 else None,
            software=self._software,
            metadata=None,  # no text added by tifffile
        )
        # So the file on disk is complete up to this frame if the program dies.
        self._tif.filehandle.flush()
        self.n_frames += 1

    def close(self):
        if self._tif is not None:
            self._tif.close()
            self._tif = None


def read_tif(path):
    """Read a movie. Returns a uint16 array (n_frames, height, width).

    Meant for tests and checks, not for large movies.
    """
    with tifffile.TiffFile(path) as tif:
        if len(tif.pages) == 0:
            return np.zeros((0, 0, 0), dtype=np.uint16)
        return np.stack([page.asarray() for page in tif.pages]).astype(np.uint16)


def read_tif_header(path):
    """What the movie says about itself, without reading any frame.

    Returns the dictionary of the ImageDescription tag (technique, fps,
    acquisition_start) plus "software". Empty for a movie without frames.
    """
    with tifffile.TiffFile(path) as tif:
        if len(tif.pages) == 0:
            return {}
        page = tif.pages[0]
        header = json.loads(page.description)
        header["software"] = page.software
        return header


# --- HDF5: dictionaries as groups ---------------------------------------------


def _as_h5_value(value):
    """Turn a Python value into something HDF5 can hold as an attribute.

    True and False are written as the numbers 1 and 0: MATLAB reads the HDF5
    true/false type as text, which is awkward to use.
    """
    if value is None:
        return ""
    if isinstance(value, (bool, np.bool_)):
        return np.uint8(value)
    if isinstance(value, np.ndarray):
        return value.astype(np.uint8) if value.dtype == bool else value
    if isinstance(value, (int, float, str, np.generic)):
        return value
    if isinstance(value, (list, tuple)):
        if all(isinstance(item, str) for item in value):
            return np.array(list(value), dtype=h5py.string_dtype())
        try:
            array = np.asarray(value)
            if array.dtype.kind in "biuf":
                return _as_h5_value(array)
        except ValueError:
            pass
    return str(value)


def write_values(group, values):
    """Write {name: value} into an HDF5 group.

    A dictionary becomes a group of its own. Under the name "tables" every
    entry {table name: {column name: list}} becomes a group with one dataset
    per column. Everything else becomes an attribute: numbers, text and lists
    of numbers stay what they are (true and false become 1 and 0); other things
    are written as text.
    """
    for name, value in values.items():
        name = str(name)
        if name == "tables" and isinstance(value, dict):
            for table_name, columns in value.items():
                table = group.require_group(str(table_name))
                for column_name, column in columns.items():
                    if not isinstance(column, np.ndarray):
                        column = list(column)
                    table.create_dataset(str(column_name), data=_as_h5_value(column))
        elif is_dataclass(value) and not isinstance(value, type):
            write_values(group.require_group(name), asdict(value))
        elif isinstance(value, dict):
            write_values(group.require_group(name), value)
        else:
            group.attrs[name] = _as_h5_value(value)


def read_values(group):
    """Read a group written by write_values back into a dictionary.

    Attributes come back by name, groups as dictionaries, datasets as arrays
    (text columns as lists of str).
    """
    values = {}
    for name, value in group.attrs.items():
        if isinstance(value, np.ndarray) and value.dtype.kind == "O":
            value = [str(item) for item in value]
        elif isinstance(value, np.generic):
            value = value.item()
        values[name] = value
    for name, item in group.items():
        if isinstance(item, h5py.Group):
            values[name] = read_values(item)
        elif h5py.check_string_dtype(item.dtype) is not None:
            values[name] = [str(text) for text in item.asstr()[()]]
        else:
            values[name] = item[()]
    return values


def read_h5(path):
    """Read a whole _config.h5 or _aux.h5 file into a dictionary. For tests and checks."""
    with h5py.File(path, "r") as f:
        return read_values(f)


# --- _config.h5 --------------------------------------------------------------


def write_config_h5(
    path, stack_name, fps, acquisition_start, camera_settings, camera_model,
    trigger_mode="internal", fiber_set="", rois=(), sections=None,
):
    """Write the configuration file of a recording. Done before the camera starts.

    camera_settings: a dictionary {name: value} or the list from camera.list_settings().
    sections: more groups, {group name: {name: value}} (see write_values), for
    example the galvo calibration, the protocol or the program settings.

    Layout:
        /            what the recording is: stack_name, technique, fps,
                     acquisition_start, trigger_mode, fiber_set, frames_saved, ...
        /camera      camera_model and every camera setting, by the camera's names
        /rois        one dataset per column: number, name, x, y, radius,
                     is_background, color
        /<section>   the sections
    """
    if not isinstance(camera_settings, dict):
        camera_settings = {setting.name: setting.value for setting in camera_settings}
    rois = list(rois)
    text = h5py.string_dtype()
    with h5py.File(path, "x") as f:  # "x": never replace a file that exists
        write_values(
            f,
            {
                "file_type": "FiberQuest recording configuration",
                "format_version": FORMAT_VERSION,
                "software": software_name(),
                "stack_name": stack_name,
                "technique": TECHNIQUE,
                "fps": float(fps),
                "acquisition_start": acquisition_start,
                "trigger_mode": trigger_mode,
                "fiber_set": fiber_set,  # name of the fiber set in use, "" if none
                "movie_file": f"{stack_name}.tif",
                "aux_file": f"{stack_name}_aux.h5",
                "frames_saved": 0,
                "frames_dropped": 0,
                "finished": False,  # True once the recording was closed in the normal way
                "camera": {"camera_model": str(camera_model), **camera_settings},
                "tables": {
                    "rois": {
                        "number": np.array([roi.number for roi in rois], dtype="i8"),
                        "name": np.array([str(roi.name) for roi in rois], dtype=text),
                        "x": np.array([roi.x for roi in rois], dtype="f8"),
                        "y": np.array([roi.y for roi in rois], dtype="f8"),
                        "radius": np.array([roi.radius for roi in rois], dtype="f8"),
                        "is_background": np.array([roi.is_background for roi in rois], dtype=bool),
                        "color": np.array([str(roi.color) for roi in rois], dtype=text),
                    }
                },
            },
        )
        f["rois"].attrs["description"] = (
            "The ROIs of the recording: circles, x is the centre column and y the centre "
            "row in pixels of the saved frame."
        )
        write_values(f, {name: values for name, values in (sections or {}).items() if values})


def finish_config_h5(path, frames_saved, frames_dropped=0):
    """Add the final numbers once the recording is over.

    If another program has the file open just now (a viewer, a script), the
    file cannot be opened for writing; this tries again for a few seconds.
    """
    end_text = now_text()
    last_try = time.perf_counter() + 5.0
    while True:
        try:
            with h5py.File(path, "r+") as f:
                f.attrs["frames_saved"] = int(frames_saved)
                f.attrs["frames_dropped"] = int(frames_dropped)
                f.attrs["acquisition_end"] = end_text
                f.attrs["finished"] = True
            return
        except OSError:
            if time.perf_counter() > last_try:
                raise
            time.sleep(0.1)


def rois_from_config(values):
    """The ROIs of a recording, from the dictionary read_h5 returns."""
    table = values["rois"]
    return [
        Roi(
            name=table["name"][i],
            x=float(table["x"][i]),
            y=float(table["y"][i]),
            radius=float(table["radius"][i]),
            is_background=bool(table["is_background"][i]),
            color=table["color"][i],
            number=int(table["number"][i]),
        )
        for i in range(len(table["name"]))
    ]


# --- _aux.h5 -----------------------------------------------------------------


class AuxWriter:
    """Writes the signals of a recording to <name>_aux.h5 while it runs.

    Every signal is a dataset that grows, with the attributes description,
    unit and sampling_rate_hz. For now the signals are per frame:

        /frames/computer_time_s      when the frame reached this program, seconds
                                     since the first frame
        /frames/camera_frame_number  the camera's own count; a jump means the camera
                                     lost frames; -1 if not reported
        /frames/camera_time_s        start of exposure on the camera's clock; NaN if
                                     not reported
        /roi_traces/values           mean of each ROI, array (frames, ROIs); not there
                                     for a recording without ROIs

    Row i of each belongs to frame i of the movie. The signals of the NI board
    will get their own group here when that part is built.

    Rows are collected in memory and written about once a second, then the file
    is flushed, so a crash loses at most the last second of these signals and
    never a frame of the movie.
    """

    WRITE_EVERY_S = 1.0

    def __init__(self, path, stack_name, fps, acquisition_start, rois=()):
        self.path = Path(path)
        self.n_rows = 0
        rois = list(rois)
        self._n_rois = len(rois)
        self._rows = []  # (computer time, camera frame number, camera time, ROI means)
        self._first_time = None
        self._last_write = time.perf_counter()
        fps = float(fps)

        self._file = h5py.File(self.path, "x")
        f = self._file
        write_values(
            f,
            {
                "file_type": "FiberQuest recording signals",
                "format_version": FORMAT_VERSION,
                "software": software_name(),
                "stack_name": stack_name,
                "acquisition_start": acquisition_start,
                "movie_file": f"{stack_name}.tif",
                "config_file": f"{stack_name}_config.h5",
            },
        )
        frames = f.create_group("frames")
        frames.attrs["description"] = "One value per frame of the movie, in the same order."
        self._computer_time = self._signal(
            frames, "computer_time_s", "f8", (), fps, "s",
            "When the frame reached the program, on the computer clock, counted from the "
            "first frame.",
        )
        self._camera_number = self._signal(
            frames, "camera_frame_number", "i8", (), fps, "count",
            "The camera's own frame count. A jump means the camera or its driver lost "
            "frames. -1 if the camera does not report it.",
        )
        self._camera_time = self._signal(
            frames, "camera_time_s", "f8", (), fps, "s",
            "Start of exposure on the camera clock. NaN if the camera does not report it.",
        )
        self._values = None  # stays None for a recording without ROIs
        if rois:
            traces = f.create_group("roi_traces")
            self._values = self._signal(
                traces, "values", "f8", (self._n_rois,), fps, "camera counts",
                "Raw mean of each ROI for every frame of the movie, no background subtracted. "
                "One row per frame, one column per ROI, in the order of roi_names.",
            )
            self._values.attrs["roi_names"] = _as_h5_value([str(roi.name) for roi in rois])
            self._values.attrs["roi_numbers"] = np.array(
                [int(roi.number) for roi in rois], dtype="i8"
            )
        f.flush()

    @staticmethod
    def _signal(group, name, dtype, row_shape, sampling_rate_hz, unit, description):
        """A dataset that can grow along its first axis, with the three attributes."""
        chunk_rows = 1024 if not row_shape else 256
        dataset = group.create_dataset(
            name,
            shape=(0, *row_shape),
            maxshape=(None, *row_shape),
            chunks=(chunk_rows, *row_shape),
            dtype=dtype,
        )
        dataset.attrs["description"] = description
        dataset.attrs["unit"] = unit
        dataset.attrs["sampling_rate_hz"] = float(sampling_rate_hz)
        return dataset

    def write(self, computer_time, frame_info, roi_values):
        """Add the row of one saved frame."""
        if self._first_time is None:
            self._first_time = computer_time
        camera_number = frame_info.get("camera_frame_number")
        camera_time = frame_info.get("camera_time_s")
        self._rows.append(
            (
                computer_time - self._first_time,
                -1 if camera_number is None else int(camera_number),
                np.nan if camera_time is None else float(camera_time),
                np.asarray(roi_values, dtype=float),
            )
        )
        if time.perf_counter() - self._last_write >= self.WRITE_EVERY_S:
            self.write_waiting_rows()

    def write_waiting_rows(self):
        """Write the rows collected so far to the file."""
        self._last_write = time.perf_counter()
        if not self._rows:
            return
        rows, self._rows = self._rows, []
        start, stop = self.n_rows, self.n_rows + len(rows)
        for dataset, column in (
            (self._computer_time, [row[0] for row in rows]),
            (self._camera_number, [row[1] for row in rows]),
            (self._camera_time, [row[2] for row in rows]),
        ):
            dataset.resize(stop, axis=0)
            dataset[start:stop] = column
        if self._values is not None:
            self._values.resize(stop, axis=0)
            self._values[start:stop] = np.array([row[3] for row in rows]).reshape(
                len(rows), self._n_rois
            )
        self.n_rows = stop
        self._file.flush()

    def close(self):
        if self._file is not None:
            try:
                self.write_waiting_rows()
            finally:
                self._file.close()
                self._file = None


# --- ROI text file -----------------------------------------------------------

_ROI_COLUMNS = ["name", "x", "y", "radius", "is_background", "color", "number"]


def save_rois(path, rois, comment=None):
    """Write ROIs as a CSV text file with the header name,x,y,radius,is_background,color,number.

    comment: an optional first line, written after "# " (fiber sets use it).
    """
    with open(path, "w", newline="", encoding="utf-8") as f:
        if comment:
            f.write(f"# {comment}\n")
        writer = csv.writer(f)
        writer.writerow(_ROI_COLUMNS)
        for roi in rois:
            writer.writerow(
                [roi.name, roi.x, roi.y, roi.radius, int(roi.is_background), roi.color, roi.number]
            )


def load_rois(path):
    """Read a file written by save_rois. Returns a list of Roi.

    Older files have no color column; those ROIs get the color "".
    Older files have no number column; those ROIs are numbered 1, 2, ... in file order.
    """
    rois = []
    with open(path, "r", newline="", encoding="utf-8") as f:
        # Lines that start with # are comments.
        for row in csv.DictReader(line for line in f if not line.startswith("#")):
            rois.append(
                Roi(
                    name=row["name"],
                    x=float(row["x"]),
                    y=float(row["y"]),
                    radius=float(row["radius"]),
                    is_background=row["is_background"].strip().lower() in ("1", "true"),
                    color=(row.get("color") or "").strip(),
                    number=int(row.get("number") or 0),
                )
            )
    return number_rois(rois)
