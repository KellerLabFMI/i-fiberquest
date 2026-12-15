"""Mean of each ROI in a frame, for the live traces and the trace file."""

from dataclasses import dataclass

import numpy as np


@dataclass
class Roi:
    """A circular region of interest, in pixels of the frame the camera delivers."""

    name: str
    x: float  # centre column
    y: float  # centre row
    radius: float
    is_background: bool = False
    color: str = ""  # display color such as "#4dd0e1"; "" lets the display choose


# Masks already built, so the same circle is not recomputed for every frame.
# Key: (x, y, radius, frame height, frame width).
# Value: (row slice, column slice, boolean mask of that small box).
_mask_cache = {}
_MASK_CACHE_MAX_ENTRIES = 1000


def _roi_mask(x, y, radius, height, width):
    """Return the bounding box of the circle (two slices) and the mask inside it."""
    key = (x, y, radius, height, width)
    if key in _mask_cache:
        return _mask_cache[key]

    # Bounding box of the circle, cut at the frame borders.
    row_start = max(int(np.floor(y - radius)), 0)
    row_stop = min(int(np.ceil(y + radius)) + 1, height)
    col_start = max(int(np.floor(x - radius)), 0)
    col_stop = min(int(np.ceil(x + radius)) + 1, width)
    row_start = min(row_start, row_stop)  # empty box if the ROI is outside the frame
    col_start = min(col_start, col_stop)

    # A pixel belongs to the ROI if its centre is inside the circle.
    rows = np.arange(row_start, row_stop).reshape(-1, 1)
    cols = np.arange(col_start, col_stop).reshape(1, -1)
    mask = (cols - x) ** 2 + (rows - y) ** 2 <= radius**2

    if len(_mask_cache) >= _MASK_CACHE_MAX_ENTRIES:
        _mask_cache.clear()  # ROIs were moved many times; start again
    result = (slice(row_start, row_stop), slice(col_start, col_stop), mask)
    _mask_cache[key] = result
    return result


def roi_means(frame, rois):
    """Return the mean pixel value of each ROI, in the given order.

    frame: 2D array (height, width). rois: list of Roi.
    The values are raw means, without background subtraction.
    An ROI with no pixel inside the frame gives NaN.
    """
    height, width = frame.shape
    means = np.full(len(rois), np.nan)
    for i, roi in enumerate(rois):
        row_slice, col_slice, mask = _roi_mask(
            float(roi.x), float(roi.y), float(roi.radius), height, width
        )
        pixels = frame[row_slice, col_slice][mask]
        if pixels.size > 0:
            means[i] = pixels.mean()
    return means


def dff(values, baseline_percentile=10):
    """Turn raw traces into dF/F for display.

    values: array (n_samples, n_rois). The baseline F0 of each ROI is a low
    percentile of the samples given, so it follows the window that is shown.
    Returns (F - F0) / F0, same shape. This definition is a proposal
    (spec section 11, point 10) and is used only for display; files hold raw means.
    """
    values = np.asarray(values, dtype=float)
    if values.shape[0] == 0:
        return values.copy()
    baseline = np.nanpercentile(values, baseline_percentile, axis=0)
    baseline[baseline == 0] = np.nan
    return (values - baseline) / baseline
