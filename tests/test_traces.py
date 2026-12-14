import numpy as np

from zapmap.engine.traces import Roi, roi_means


def test_roi_means_on_known_frame():
    frame = np.zeros((50, 60), dtype=np.uint16)
    frame[:, 30:] = 100  # right half bright
    rois = [
        Roi("left", x=10, y=25, radius=5),
        Roi("right", x=45, y=25, radius=5),
        Roi("outside", x=500, y=500, radius=5),
        Roi("on the edge", x=29.5, y=25, radius=4),  # half dark, half bright
    ]
    means = roi_means(frame, rois)
    assert means.shape == (4,)
    assert means[0] == 0
    assert means[1] == 100
    assert np.isnan(means[2])
    assert means[3] == 50


def test_roi_uses_pixels_inside_the_circle_only():
    frame = np.zeros((21, 21), dtype=np.uint16)
    frame[10, 10] = 90
    # radius 1 around (10, 10): the centre pixel and its 4 neighbours
    assert roi_means(frame, [Roi("r", 10, 10, 1)])[0] == 90 / 5


def test_roi_partly_outside_the_frame():
    frame = np.full((20, 20), 7, dtype=np.uint16)
    assert roi_means(frame, [Roi("corner", 0, 0, 5)])[0] == 7


def test_no_rois():
    assert roi_means(np.zeros((5, 5), dtype=np.uint16), []).shape == (0,)


def test_dff_uses_low_percentile_as_baseline():
    from zapmap.engine.traces import dff

    values = np.full((100, 2), 200.0)
    values[50:55, 0] = 300.0
    result = dff(values)
    assert result.shape == (100, 2)
    assert result[0, 0] == 0.0
    assert result[50, 0] == 0.5
    assert np.all(result[:, 1] == 0.0)
