"""Fiber scan: find the galvo voltages that put the laser on each fiber.

The camera cannot see the blue laser spot (the emission filter blocks it), but
a fiber glows when the laser hits it (autofluorescence). So the mirrors are
stepped over a square grid and, at every grid point, the mean of each fiber
ROI is read from the camera. That gives one map per fiber, and the place of
the bright blob in the map is the galvo voltage of that fiber.

Steps of one scan (FiberScan):
1. Coarse grid over the whole square.
2. For every fiber found, a finer grid around its coarse position.
3. With three or more fibers that are not on one line: fit the straight
   (affine) relation between galvo volts and sensor pixels, from the fiber
   voltages and the ROI centres. This lets the laser be aimed at any pixel.

Timing: there is no hardware link between the mirrors and the camera frames
yet. The scan therefore moves the mirrors, lets a few frames pass, and then
uses one frame that was fully exposed with the mirrors at rest. This is slow
(about 3 frames per grid point) but needs nothing from the board's timing.

The laser gate is opened for the scan and closed at its end, also after a
stop or an error. Without a gate line the user switches the laser on by hand.
"""

import logging
import threading
import time
from datetime import datetime

import numpy as np

log = logging.getLogger("fiberquest.calibration")

# A fiber counts as found if its blob stands out from the rest of its map by
# at least this many times the scatter of the map.
MIN_CONTRAST = 5.0
# Seconds to wait for a new camera frame before giving up.
FRAME_TIMEOUT_S = 5.0


# --- arithmetic, usable without any hardware ---------------------------------


def grid_values(centre, half_width, points):
    """Evenly spaced voltages from centre - half_width to centre + half_width."""
    return np.linspace(centre - half_width, centre + half_width, int(points))


def find_peak(x_values, y_values, fiber_map, baseline=None):
    """Find the bright blob in the map of one fiber.

    fiber_map[row, column] is the ROI mean with the mirrors at
    (x_values[column], y_values[row]). Returns a dictionary:
    found, x_v, y_v (centre of the blob), contrast, baseline, amplitude and
    half_width_v (how far the blob reaches from its centre).

    A fiber is wider than the laser spot, so the blob is a flat disc and its
    highest point is anywhere on it. The centre is therefore taken as the
    middle of all points above half the height.
    """
    fiber_map = np.asarray(fiber_map, dtype=float)
    valid = np.isfinite(fiber_map)
    if not valid.any():
        return {"found": False, "contrast": 0.0}
    values = fiber_map[valid]
    if baseline is None:
        baseline = float(np.median(values))  # most grid points miss the fiber
    scatter = 1.4826 * float(np.median(np.abs(values - np.median(values))))
    amplitude = float(values.max() - baseline)
    contrast = amplitude / max(scatter, 1e-9)

    # The blob: the brightest point and every point connected to it that is above
    # half the height. Bright points elsewhere in the map (the fiber signal also
    # changes by itself while the scan runs) do not belong to it.
    above = np.where(valid, fiber_map - baseline, 0.0)
    weights = np.zeros_like(above)
    if amplitude > 0:
        blob = _connected_region(above >= 0.5 * amplitude, np.unravel_index(np.argmax(above), above.shape))
        # Points next to the blob are on its edge: they count by how bright they are.
        edge = _grown_by_one(blob) & ~blob
        weights[blob] = 1.0
        weights[edge] = np.clip(above[edge] / (0.5 * amplitude), 0.0, 1.0)
    result = {
        "found": bool(amplitude > 0 and contrast >= MIN_CONTRAST),
        "contrast": float(min(contrast, 1e6)),
        "baseline": baseline,
        "amplitude": amplitude,
    }
    if amplitude <= 0 or weights.sum() <= 0:
        result["found"] = False
        return result
    grid_x, grid_y = np.meshgrid(x_values, y_values)
    x_v = float((weights * grid_x).sum() / weights.sum())
    y_v = float((weights * grid_y).sum() / weights.sum())
    lit = weights > 0
    reach = max(
        float(np.abs(grid_x[lit] - x_v).max()), float(np.abs(grid_y[lit] - y_v).max())
    )
    result.update(x_v=x_v, y_v=y_v, half_width_v=reach)
    return result


def _grown_by_one(region):
    """The region plus the points directly left, right, above and below it."""
    grown = region.copy()
    grown[1:, :] |= region[:-1, :]
    grown[:-1, :] |= region[1:, :]
    grown[:, 1:] |= region[:, :-1]
    grown[:, :-1] |= region[:, 1:]
    return grown


def _connected_region(allowed, start):
    """All points of `allowed` that can be reached from `start` in steps to a neighbour."""
    region = np.zeros_like(allowed, dtype=bool)
    region[start] = True
    while True:
        grown = _grown_by_one(region) & allowed
        if grown.sum() == region.sum():
            return region
        region = grown


def fit_affine(source_points, target_points):
    """Fit target = matrix * [source x, source y, 1] by least squares.

    Returns (matrix as a 2 x 3 array, rms error in target units), or
    (None, None) if there are fewer than 3 points or they lie on one line.
    """
    source = np.asarray(source_points, dtype=float)
    target = np.asarray(target_points, dtype=float)
    if len(source) < 3:
        return None, None
    design = np.column_stack([source, np.ones(len(source))])
    if np.linalg.matrix_rank(design, tol=1e-6 * max(np.abs(design).max(), 1.0)) < 3:
        return None, None  # all points on one line
    solution, _residuals, _rank, _singular = np.linalg.lstsq(design, target, rcond=None)
    matrix = solution.T
    error = design @ solution - target
    rms = float(np.sqrt((error**2).sum(axis=1).mean()))
    return matrix, rms


def apply_affine(matrix, points):
    """Apply a 2 x 3 matrix from fit_affine to points (n, 2)."""
    points = np.atleast_2d(np.asarray(points, dtype=float))
    return points @ np.asarray(matrix)[:, :2].T + np.asarray(matrix)[:, 2]


# --- the scan -----------------------------------------------------------------


class FiberScan:
    """Runs the fiber scan in its own thread, next to the camera and the board."""

    def __init__(self, get_board, recorder, camera):
        """get_board: a function that returns the board in use (it can be replaced
        when the hardware settings change)."""
        self._get_board = get_board
        self.recorder = recorder
        self.camera = camera
        self._thread = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._state = {"running": False, "phase": "", "done": 0, "total": 0, "error": ""}
        self._result = None  # filled while the scan runs, kept afterwards

    # --- commands ---------------------------------------------------------

    def is_running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        """Start a scan with the settings of the board. Raises if it cannot start."""
        if self.is_running():
            raise RuntimeError("A fiber scan is already running.")
        board = self._get_board()
        if not board.is_open:
            raise RuntimeError("The board is not connected.")
        frame_id, _means, rois = self.recorder.latest_roi_means()
        if not self.recorder.status()["running"] or frame_id == 0:
            raise RuntimeError("The camera is not running. Start Live first.")
        if not rois:
            raise RuntimeError("There are no ROIs. Draw one ROI per fiber first.")
        h = board.hardware
        x_values = grid_values(h["scan_centre_x_v"], h["scan_half_width_v"], h["scan_points"])
        y_values = grid_values(h["scan_centre_y_v"], h["scan_half_width_v"], h["scan_points"])
        board._check_limits(x_values, y_values)  # refuse before anything moves

        self._stop_event.clear()
        with self._lock:
            self._state = {
                "running": True, "phase": "coarse scan", "done": 0,
                "total": len(x_values) * len(y_values), "error": "",
            }
            self._result = None
        self._thread = threading.Thread(
            target=self._run, args=(board, list(rois), x_values, y_values), name="fiberquest-fiber-scan"
        )
        self._thread.start()

    def stop(self):
        """Ask the scan to stop and wait until the laser is off and the mirrors parked."""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def status(self):
        """Progress, and the result so far (maps are filled in while the scan runs)."""
        with self._lock:
            status = dict(self._state)
            status["result"] = self._result
        status["running"] = self.is_running()
        return status

    def result(self):
        with self._lock:
            return self._result

    # --- the thread ---------------------------------------------------------

    def _run(self, board, rois, x_values, y_values):
        use_gate = board.has_laser_gate()
        try:
            if use_gate:
                board.set_laser(True)
            else:
                board.laser_assumed_on = True  # the user switched the laser on by hand
            result = self._scan(board, rois, x_values, y_values)
            with self._lock:
                self._result = result
                self._state["phase"] = "stopped" if self._stop_event.is_set() else "done"
            log.info("Fiber scan %s: %s", self._state["phase"], result["message"])
        except Exception as error:
            log.exception("Fiber scan failed")
            with self._lock:
                self._state["error"] = str(error)
                self._state["phase"] = "failed"
        finally:
            board.laser_assumed_on = False
            board.make_safe()  # laser gate off, mirrors parked
            with self._lock:
                self._state["running"] = False

    def _measure(self, board, rois, x_v, y_v):
        """Move the mirrors and return the ROI means of a frame exposed after the move."""
        board.go_to(x_v, y_v)
        first_id = self.recorder.latest_roi_means()[0]
        # The frames already on their way were exposed, at least partly, before the move.
        wanted_id = first_id + int(board.hardware["scan_frames_skipped"]) + 1
        deadline = time.perf_counter() + FRAME_TIMEOUT_S
        while True:
            frame_id, means, current_rois = self.recorder.latest_roi_means()
            if current_rois is not rois and list(current_rois) != rois:
                raise RuntimeError("The ROIs were changed during the scan.")
            if frame_id >= wanted_id:
                return means
            if time.perf_counter() > deadline:
                raise RuntimeError("No camera frames arrive. Is Live still running?")
            time.sleep(0.001)

    def _scan_grid(self, board, rois, x_values, y_values, maps, phase):
        """Fill maps[:, row, column] by visiting every grid point, row by row,
        back and forth so the mirrors only make small steps. False if stopped."""
        for row, y_v in enumerate(y_values):
            columns = range(len(x_values))
            if row % 2 == 1:
                columns = reversed(columns)
            for column in columns:
                if self._stop_event.is_set():
                    return False
                maps[:, row, column] = self._measure(board, rois, x_values[column], y_v)
                with self._lock:
                    self._state["phase"] = phase
                    self._state["done"] += 1
        return True

    def _scan(self, board, rois, x_values, y_values):
        h = board.hardware
        n_rois = len(rois)
        maps = np.full((n_rois, len(y_values), len(x_values)), np.nan)
        fibers = [
            {"number": roi.number, "name": roi.name, "color": roi.color, "found": False}
            for roi in rois
        ]
        result = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "x_values": x_values,
            "y_values": y_values,
            "maps": maps,
            "fibers": fibers,
            "volts_to_sensor": None,
            "sensor_to_volts": None,
            "fit_error_px": None,
            "laser_gate_used": board.has_laser_gate(),
            "message": "",
        }
        with self._lock:
            self._result = result  # the window shows the maps while they fill

        finished = self._scan_grid(board, rois, x_values, y_values, maps, "coarse scan")

        # Where is each fiber in the coarse maps?
        coarse_step = float(x_values[1] - x_values[0]) if len(x_values) > 1 else 0.0
        peaks = [find_peak(x_values, y_values, maps[index]) for index in range(n_rois)]
        for fiber, peak in zip(fibers, peaks):
            fiber.update({name: peak[name] for name in ("found", "contrast")})
            if peak["found"]:
                fiber.update(x_v=peak["x_v"], y_v=peak["y_v"])

        # A finer grid around each fiber that was found.
        fine_points = int(h["scan_fine_points"])
        found = [index for index in range(n_rois) if peaks[index]["found"]]
        if finished and fine_points >= 3 and found:
            with self._lock:
                self._state["total"] += len(found) * fine_points**2
            for index in found:
                peak = peaks[index]
                half_width = peak["half_width_v"] + coarse_step
                x_limit = float(h["galvo_x_limit_v"])
                y_limit = float(h["galvo_y_limit_v"])
                fine_x = np.clip(grid_values(peak["x_v"], half_width, fine_points), -x_limit, x_limit)
                fine_y = np.clip(grid_values(peak["y_v"], half_width, fine_points), -y_limit, y_limit)
                fine_maps = np.full((n_rois, fine_points, fine_points), np.nan)
                name = fibers[index]["name"]
                finished = self._scan_grid(board, rois, fine_x, fine_y, fine_maps, f"fine scan of {name}")
                if not finished:
                    break
                fine_peak = find_peak(fine_x, fine_y, fine_maps[index], baseline=peak["baseline"])
                if "x_v" in fine_peak:
                    fibers[index].update(x_v=fine_peak["x_v"], y_v=fine_peak["y_v"])
                fibers[index]["fine"] = {"x_values": fine_x, "y_values": fine_y, "map": fine_maps[index]}

        # ROI centres in sensor pixels: they do not depend on the camera ROI or binning.
        x0 = self.camera.get_setting("roi_x")
        y0 = self.camera.get_setting("roi_y")
        binning = self.camera.get_setting("binning")
        for fiber, roi in zip(fibers, rois):
            fiber["sensor_x"] = float(x0 + roi.x * binning)
            fiber["sensor_y"] = float(y0 + roi.y * binning)

        # Volts <-> sensor pixels, from all fibers found.
        used = [fiber for fiber in fibers if fiber["found"]]
        volts = [(fiber["x_v"], fiber["y_v"]) for fiber in used]
        pixels = [(fiber["sensor_x"], fiber["sensor_y"]) for fiber in used]
        to_sensor, error_px = fit_affine(volts, pixels)
        to_volts, _error_v = fit_affine(pixels, volts)
        if to_sensor is not None and to_volts is not None:
            result.update(volts_to_sensor=to_sensor, sensor_to_volts=to_volts, fit_error_px=error_px)

        missing = [fiber["name"] for fiber in fibers if not fiber["found"]]
        parts = [f"{len(used)} of {n_rois} fibers found"]
        if missing:
            parts.append("not found: " + ", ".join(missing))
        if to_sensor is None:
            parts.append("no volts-to-pixels fit (needs 3 fibers that are not on one line)")
        else:
            parts.append(f"volts-to-pixels fit error {error_px:.1f} px")
        if not finished:
            parts.insert(0, "stopped early")
        result["message"] = "; ".join(parts)
        return result


def result_for_config(result):
    """The scan result as {name: value}, for the group "galvo_calibration" of the _config.h5.

    Per fiber there is one entry in each of fiber_number, fiber_name, fiber_found,
    x_v and y_v (NaN where the fiber was not found). The two fits are 2 x 3 matrices.
    """
    if result is None:
        return {}
    fibers = result["fibers"]
    values = {
        "time": result["time"],
        "summary": result["message"],
        "fiber_number": [int(fiber["number"]) for fiber in fibers],
        "fiber_name": [str(fiber["name"]) for fiber in fibers],
        "fiber_found": [bool(fiber["found"]) for fiber in fibers],
        "x_v": [float(fiber["x_v"]) if fiber["found"] else float("nan") for fiber in fibers],
        "y_v": [float(fiber["y_v"]) if fiber["found"] else float("nan") for fiber in fibers],
    }
    for name in ("volts_to_sensor", "sensor_to_volts"):
        if result[name] is not None:
            values[name] = np.asarray(result[name], dtype=float)
    if result["fit_error_px"] is not None:
        values["fit_error_px"] = float(result["fit_error_px"])
    return values
