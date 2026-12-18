"""Output files: stackID, file names, .pid movie, .pii settings, ROI and trace text files.

Formats are described in docs/specification.md section 6 and
.claude/rules/file-formats.md.
"""

import configparser
import csv
from datetime import datetime
from pathlib import Path

import numpy as np

from fiberquest.engine.traces import Roi, number_rois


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


# --- .pid movie --------------------------------------------------------------


class PidWriter:
    """Writes a .pid movie frame by frame.

    Each frame: height and width as little-endian uint16, then all pixels as
    little-endian uint16 in column order (MATLAB order). No file header.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.n_frames = 0
        self._file = open(self.path, "wb")

    def write(self, frame):
        """Append one frame (2D array, height x width)."""
        height, width = frame.shape
        data = np.array([height, width], dtype="<u2").tobytes()
        data += frame.astype("<u2", copy=False).tobytes(order="F")
        # One write per frame, then flush, so the file never ends with half a frame
        # in Python's buffer if the recording is stopped early.
        self._file.write(data)
        self._file.flush()
        self.n_frames += 1

    def close(self):
        if not self._file.closed:
            self._file.close()


def read_pid(path):
    """Read a .pid movie. Returns a uint16 array (n_frames, height, width).

    Meant for tests and checks, not for large movies. An incomplete last frame
    (for example after a crash) is ignored.
    """
    data = np.fromfile(path, dtype="<u2")
    frames = []
    position = 0
    while position + 2 <= data.size:
        height = int(data[position])
        width = int(data[position + 1])
        start = position + 2
        stop = start + height * width
        if stop > data.size:
            break
        frames.append(data[start:stop].reshape((height, width), order="F"))
        position = stop
    if not frames:
        return np.zeros((0, 0, 0), dtype=np.uint16)
    return np.stack(frames).astype(np.uint16)


# --- .pii camera settings ----------------------------------------------------


def write_pii(
    path, settings, n_frames, camera_model, trigger_mode="internal", fiber_set="", sections=None
):
    """Write the camera settings text file (.wii style: [section], name = value).

    sections: more sections to add, {section name: {name: text}}.

    settings: a dictionary {name: value} or the list from camera.list_settings().
    All settings are written, so frame rate, exposure, camera ROI, binning and
    bit depth are in the file under the names the camera uses.
    """
    if not isinstance(settings, dict):
        settings = {setting.name: setting.value for setting in settings}

    pii = configparser.ConfigParser()
    pii["camera"] = {
        "camera_model": str(camera_model),
        "trigger_mode": str(trigger_mode),
        "frames_saved": str(int(n_frames)),
        "fiber_set": str(fiber_set),  # name of the fiber set in use, "" if none
        "written": datetime.now().isoformat(timespec="seconds"),
    }
    for name, value in settings.items():
        pii["camera"][name] = str(value)
    for section_name, lines in (sections or {}).items():
        if lines:
            pii[section_name] = {str(name): str(value) for name, value in lines.items()}

    with open(path, "w", encoding="utf-8") as f:
        pii.write(f)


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


# --- ROI traces text file ----------------------------------------------------


class FrameLogWriter:
    """Writes one line per saved frame with what is known about its timing.

    Columns:
    frame                position in the .pid file, counted from 1
    computer_time_s      when the frame reached this program, seconds since the first frame
    camera_frame_number  the camera's own count; a jump means the camera lost frames
    camera_time_s        start of exposure on the camera's clock, empty if not reported
    The NI board stays the time base of an experiment; this file is a second,
    independent check that no frame is missing.
    """

    def __init__(self, path):
        self.path = Path(path)
        self._file = open(self.path, "w", newline="", encoding="utf-8")
        self._writer = csv.writer(self._file)
        self._writer.writerow(["frame", "computer_time_s", "camera_frame_number", "camera_time_s"])
        self._file.flush()
        self._first_time = None

    def write(self, frame_number, computer_time, frame_info):
        if self._first_time is None:
            self._first_time = computer_time
        camera_time = frame_info.get("camera_time_s")
        self._writer.writerow(
            [
                int(frame_number),
                f"{computer_time - self._first_time:.6f}",
                frame_info.get("camera_frame_number", ""),
                "" if camera_time is None else f"{camera_time:.6f}",
            ]
        )
        self._file.flush()

    def close(self):
        if not self._file.closed:
            self._file.close()


class TraceWriter:
    """Writes ROI means as CSV text, one line per frame, during the recording.

    Header: frame, then the ROI names. "frame" counts from 1, like MATLAB:
    frame 1 is the first frame in the .pid file.
    """

    def __init__(self, path, roi_names):
        self.path = Path(path)
        self._file = open(self.path, "w", newline="", encoding="utf-8")
        self._writer = csv.writer(self._file)
        self._writer.writerow(["frame"] + list(roi_names))
        self._file.flush()

    def write(self, frame_number, values):
        self._writer.writerow([int(frame_number)] + [f"{value:.3f}" for value in values])
        self._file.flush()

    def close(self):
        if not self._file.closed:
            self._file.close()
