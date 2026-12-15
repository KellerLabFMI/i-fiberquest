"""Standard waveforms for the two galvo mirrors, as arrays of volts.

One call gives one repeat of the waveform for X and for Y. The board plays
it again and again with its own clock.
"""

import numpy as np

# name used in code -> text shown to the user
WAVEFORM_KINDS = {
    "sine": "Sine (line)",
    "triangle": "Triangle (line)",
    "step": "Step between two points",
    "circle": "Circle",
    "raster": "Raster",
}
MIN_SAMPLES_PER_PERIOD = 10
MAX_SAMPLES = 2_000_000


def make_waveform(
    kind,
    frequency_hz,
    rate_hz,
    x_amplitude_v,
    y_amplitude_v,
    x_offset_v=0.0,
    y_offset_v=0.0,
    lines=10,
):
    """Return (x, y): one repeat of the waveform in volts, sampled at rate_hz.

    The mirrors move between offset - amplitude and offset + amplitude.
    sine, triangle, step: X and Y move together, so the spot draws a line
    (set one amplitude to 0 to move one mirror only). "step" jumps between
    the two ends of that line.
    circle: an ellipse with the two amplitudes as radii.
    raster: X is a triangle at frequency_hz; Y goes up one step after each
    X period, `lines` steps from bottom to top, then jumps back.
    The frequency really played is rate_hz / (samples per period), which can
    differ a little from frequency_hz.
    """
    if kind not in WAVEFORM_KINDS:
        raise ValueError(f"Unknown waveform '{kind}'. Use one of {list(WAVEFORM_KINDS)}.")
    if frequency_hz <= 0 or rate_hz <= 0:
        raise ValueError("Frequency and output rate must be above 0.")
    samples = int(round(rate_hz / frequency_hz))
    if samples < MIN_SAMPLES_PER_PERIOD:
        raise ValueError(
            f"{frequency_hz:g} Hz is too fast for an output rate of {rate_hz:g} samples/s "
            f"(fewer than {MIN_SAMPLES_PER_PERIOD} samples per period)."
        )
    phase = np.arange(samples) / samples  # 0 to 1 over one period

    if kind == "circle":
        x_shape = np.cos(2 * np.pi * phase)
        y_shape = np.sin(2 * np.pi * phase)
    elif kind == "raster":
        lines = int(lines)
        if lines < 2:
            raise ValueError("A raster needs at least 2 lines.")
        if samples * lines > MAX_SAMPLES:
            raise ValueError("This raster is too long. Use fewer lines or a higher frequency.")
        x_shape = np.tile(_triangle(phase), lines)
        y_shape = np.repeat(np.linspace(-1.0, 1.0, lines), samples)
    else:
        if samples > MAX_SAMPLES:
            raise ValueError(f"{frequency_hz:g} Hz is too slow for this output rate.")
        if kind == "sine":
            shape = np.sin(2 * np.pi * phase)
        elif kind == "triangle":
            shape = _triangle(phase)
        else:  # step
            shape = np.where(phase < 0.5, -1.0, 1.0)
        x_shape = shape
        y_shape = shape

    x = x_offset_v + x_amplitude_v * x_shape
    y = y_offset_v + y_amplitude_v * y_shape
    return x.astype(float), y.astype(float)


def _triangle(phase):
    """Triangle between -1 and 1: starts at -1, reaches 1 at half the period."""
    return 1.0 - 4.0 * np.abs(phase - 0.5)
