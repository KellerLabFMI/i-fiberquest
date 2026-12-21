"""Cameras: one common interface, a simulated camera and the Photometrics Prime 95B.

Every camera reports its settings as a list of Setting objects. The GUI builds
its settings form from that list, so a new camera needs no GUI change.

There are two ways to time the frames (trigger modes):
- "internal": the camera runs on its own clock. Used for the live view.
- "external": every frame is started by a trigger from the NI board. Used for
  experiments. The board part is not built yet.
The trigger mode is chosen in start(); it is not one of the settings.
"""

import copy
import logging
import time
from dataclasses import dataclass

import numpy as np

CAMERA_NAMES = ["simulated", "prime95b"]
TRIGGER_MODES = ["internal", "external"]

# get_frame() waits at most this long for a new frame before it returns None.
FRAME_TIMEOUT_S = 0.1

# Messages go to the log file of the acquisition process (see engine/log.py).
log = logging.getLogger("fiberquest.camera")


@dataclass
class Setting:
    """One camera setting, with what a form needs to show and check it."""

    name: str
    label: str
    type: str  # "int", "float", "choice", "bool", "string", or "text" (read-only information)
    value: object
    minimum: object = None
    maximum: object = None
    choices: list = None  # allowed values, for type "choice"
    unit: str = ""
    read_only: bool = False
    # Hidden settings are not shown in the settings window, but they are written
    # to the _config.h5 like all others.
    hidden: bool = False


class Camera:
    """Common interface of all cameras.

    Settings are kept in this object and sent to the camera when start() is
    called. They can only be changed while the camera is not acquiring.
    """

    model = "camera"
    max_value = 65535  # largest pixel value (saturation level)

    def __init__(self):
        self.is_open = False
        self.is_acquiring = False
        self._settings = {}  # name -> Setting, in the order shown to the user
        # Frames the camera or its driver lost before get_frame() could read them,
        # counted since the last start().
        self.frames_lost = 0
        # What the camera itself says about the frame last returned by get_frame():
        # "camera_frame_number" (counts from 1 at start) and "camera_time_s"
        # (camera clock, seconds). Missing entries mean the camera does not report them.
        self.last_frame_info = {}

    # --- settings -----------------------------------------------------------

    def _add_setting(self, setting):
        self._settings[setting.name] = setting

    def list_settings(self):
        """Return all settings with their current values (copies)."""
        return [copy.copy(setting) for setting in self._settings.values()]

    def get_setting(self, name):
        if name not in self._settings:
            raise ValueError(f"Unknown camera setting '{name}'.")
        return self._settings[name].value

    def set_setting(self, name, value):
        """Change one setting. Raises ValueError if the value is not allowed."""
        if name not in self._settings:
            raise ValueError(f"Unknown camera setting '{name}'.")
        if self.is_acquiring:
            raise ValueError("Stop the camera before changing settings.")
        setting = self._settings[name]
        if setting.read_only:
            raise ValueError(f"'{setting.label}' cannot be changed.")

        if setting.type == "bool":
            value = bool(value)
        elif setting.type == "choice":
            if value not in setting.choices:
                raise ValueError(
                    f"'{setting.label}' must be one of {setting.choices}, not {value!r}."
                )
        else:
            try:
                value = int(value) if setting.type == "int" else float(value)
            except (TypeError, ValueError):
                raise ValueError(f"'{setting.label}' must be a number, not {value!r}.") from None
            if setting.minimum is not None and value < setting.minimum:
                raise ValueError(
                    f"'{setting.label}' must be at least {setting.minimum} {setting.unit}".strip()
                    + f" (got {value})."
                )
            if setting.maximum is not None and value > setting.maximum:
                raise ValueError(
                    f"'{setting.label}' must be at most {setting.maximum} {setting.unit}".strip()
                    + f" (got {value})."
                )
        setting.value = value
        if name in ("roi_width", "roi_height"):
            self._centre_roi()

    def _add_centred_roi_settings(self):
        """ROI x and y: not chosen by the user, always computed (see _centre_roi)."""
        for name, label in [("roi_x", "ROI x (computed)"), ("roi_y", "ROI y (computed)")]:
            self._add_setting(Setting(name, label, "int", 0, unit="px", read_only=True, hidden=True))

    def _centre_roi(self):
        """Put the camera ROI in the middle of the sensor.

        The centre of the field of view is the best part of the image, so the
        user only chooses width and height. The corner is kept on an even pixel,
        so it also falls on a whole pixel with binning 2.
        """
        if "roi_x" not in self._settings:
            return
        x = (self.SENSOR_WIDTH - self.get_setting("roi_width")) // 2
        y = (self.SENSOR_HEIGHT - self.get_setting("roi_height")) // 2
        self._settings["roi_x"].value = max(x - x % 2, 0)
        self._settings["roi_y"].value = max(y - y % 2, 0)

    def _check_roi_fits(self, sensor_width, sensor_height):
        """Raise ValueError if the camera ROI does not fit on the sensor."""
        if self.get_setting("roi_x") + self.get_setting("roi_width") > sensor_width:
            raise ValueError(
                f"Camera ROI does not fit: ROI x + ROI width is larger than {sensor_width}."
            )
        if self.get_setting("roi_y") + self.get_setting("roi_height") > sensor_height:
            raise ValueError(
                f"Camera ROI does not fit: ROI y + ROI height is larger than {sensor_height}."
            )
        binning = self.get_setting("binning")
        if self.get_setting("roi_width") < binning or self.get_setting("roi_height") < binning:
            raise ValueError("Camera ROI is smaller than one binned pixel.")

    # --- to be written by each camera --------------------------------------

    def open(self):
        raise NotImplementedError

    def close(self):
        raise NotImplementedError

    def start(self, trigger_mode="internal"):
        raise NotImplementedError

    def stop(self):
        raise NotImplementedError

    def get_frame(self):
        """Return the next frame as a uint16 array (height, width).

        Returns None if no new frame arrives within about 0.1 s.
        Frames come in order. If the camera or its driver lost frames, they are
        counted in self.frames_lost. self.last_frame_info describes this frame.
        """
        raise NotImplementedError


def _check_trigger_mode(trigger_mode):
    if trigger_mode not in TRIGGER_MODES:
        raise ValueError(f"Trigger mode must be one of {TRIGGER_MODES}, not {trigger_mode!r}.")


class SimulatedCamera(Camera):
    """Fake fiber bundle: bright discs on a dark noisy background.

    Each disc has its own slow signal (two sines plus noise) and now and then a
    transient that decays over about a second. Frames are paced with the
    computer clock at the chosen frame rate.
    """

    model = "Simulated camera"
    max_value = 65535

    SENSOR_WIDTH = 1200
    SENSOR_HEIGHT = 1200
    N_FIBERS = 9
    FIBER_RADIUS = 18  # sensor pixels
    BACKGROUND_LEVEL = 100
    NOISE_SD = 5
    N_NOISE_IMAGES = 8
    # Simulated stimulation: every STIM_EVERY_FRAMES frames the first fibers get a
    # response that grows with the power and is smaller from fiber to fiber.
    STIM_EVERY_FRAMES = 100
    STIM_FIBER_GAINS = [1.0, 0.6, 0.3, 0.1]
    STIM_POWERS_MW = [1.0, 2.0, 5.0]
    STIM_RESPONSE_PER_MW = 0.03  # fraction of the fiber brightness
    STIM_DECAY_S = 0.4
    # Simulated laser spot: where on the sensor the laser lands for given galvo
    # volts (a scale, a small rotation and a shift), and how much brighter a fiber
    # gets when the spot is on it (autofluorescence).
    SPOT_PIXELS_PER_VOLT = 250.0
    SPOT_ROTATION_DEG = 3.0
    SPOT_AT_ZERO_VOLTS = (612.0, 592.0)
    SPOT_GAIN = 4.0

    def __init__(self):
        super().__init__()
        # A function that returns (galvo x volts, galvo y volts, laser on), or None.
        # Set by the acquisition process, so the simulated fibers react to the laser.
        self.laser_spot = None
        self._add_setting(Setting("exposure_ms", "Exposure", "float", 10.0, 0.1, 10000.0, unit="ms"))
        self._add_setting(Setting("frame_rate_hz", "Frame rate", "float", 50.0, 0.1, 200.0, unit="Hz"))
        self._add_setting(Setting("binning", "Binning", "choice", 1, choices=[1, 2, 4]))
        self._add_centred_roi_settings()
        self._add_setting(
            Setting("roi_width", "ROI width", "int", self.SENSOR_WIDTH, 1, self.SENSOR_WIDTH, unit="px")
        )
        self._add_setting(
            Setting("roi_height", "ROI height", "int", self.SENSOR_HEIGHT, 1, self.SENSOR_HEIGHT, unit="px")
        )
        self._centre_roi()
        self._add_setting(Setting("bit_depth", "Bit depth", "int", 16, unit="bit", read_only=True))
        # Signal the camera adds to every pixel even in the dark. It is subtracted
        # before dF/F is computed for the online display. It does not change the saved data.
        self._add_setting(
            Setting("offset_counts", "Bias offset", "int", self.BACKGROUND_LEVEL, 0, 65535, unit="counts")
        )
        # Stand-in for the laser until the NI board exists: see _simulated_stimulation.
        self._add_setting(Setting("simulated_stim", "Simulated stimulation", "bool", True))

        self._rng = np.random.default_rng()
        # True while a protocol runs: it tells the camera about each stimulation
        # (simulate_stimulation), and the made-up ones every 100 frames stop.
        self.external_stimulation = False
        self._make_fibers()

    def _make_fibers(self):
        """Choose where the fibers are and how each one behaves (done once)."""
        # Fibers on a 3 x 3 grid in the middle of the sensor, each moved a little so it
        # does not look too regular. The whole bundle fits in the 160 x 400 region of
        # the experiment recipe, like the real one.
        self._fiber_centres = []
        for i in range(self.N_FIBERS):
            x = 480 + 120 * (i % 3) + self._rng.uniform(-5, 5)
            y = 550 + 50 * (i // 3) + self._rng.uniform(-5, 5)
            self._fiber_centres.append((x, y))
        self._fiber_brightness = self._rng.uniform(800, 2500, self.N_FIBERS)
        self._sine_hz = self._rng.uniform(0.05, 0.5, (2, self.N_FIBERS))
        self._sine_phase = self._rng.uniform(0, 2 * np.pi, (2, self.N_FIBERS))
        self._transient = np.zeros(self.N_FIBERS)
        self._stim_response = np.zeros(self.N_FIBERS)

    # --- open / close --------------------------------------------------------

    def open(self):
        self.is_open = True

    def close(self):
        self.stop()
        self.is_open = False

    # --- acquisition ---------------------------------------------------------

    def start(self, trigger_mode="internal"):
        _check_trigger_mode(trigger_mode)
        if trigger_mode == "external":
            raise RuntimeError("External trigger needs the NI board, which is not available yet.")
        if not self.is_open:
            raise RuntimeError("Open the camera before starting it.")
        if self.is_acquiring:
            return

        self._check_roi_fits(self.SENSOR_WIDTH, self.SENSOR_HEIGHT)
        self._frame_period_s = 1.0 / self.get_setting("frame_rate_hz")
        if self.get_setting("exposure_ms") / 1000.0 > self._frame_period_s:
            raise ValueError(
                f"Exposure ({self.get_setting('exposure_ms')} ms) is longer than one frame "
                f"period ({self._frame_period_s * 1000:.2f} ms). "
                "Lower the exposure or the frame rate."
            )

        self._prepare_images()
        self._frame_index = 0
        self._stim_response[:] = 0
        self.frames_lost = 0
        self._next_frame_time = time.perf_counter() + self._frame_period_s
        self.is_acquiring = True

    def stop(self):
        self.is_acquiring = False

    def _bin(self, image):
        """Average blocks of binning x binning pixels."""
        binning = self.get_setting("binning")
        if binning == 1:
            return image
        height = (image.shape[0] // binning) * binning
        width = (image.shape[1] // binning) * binning
        blocks = image[:height, :width].reshape(height // binning, binning, width // binning, binning)
        return blocks.mean(axis=(1, 3))

    def _prepare_images(self):
        """Build everything that does not change from frame to frame.

        Doing this once at start keeps get_frame() fast enough for 50 Hz at
        full size: per frame it only scales and adds a few small images.
        """
        x0 = self.get_setting("roi_x")
        y0 = self.get_setting("roi_y")
        width = self.get_setting("roi_width")
        height = self.get_setting("roi_height")
        binning = self.get_setting("binning")
        self._frame_height = height // binning
        self._frame_width = width // binning

        # One small image per fiber: 1 inside the disc, 0 outside (soft at the edge
        # after binning). Stored with its place in the output frame.
        self._fiber_images = []
        rows = np.arange(self.SENSOR_HEIGHT, dtype=np.float32).reshape(-1, 1)
        cols = np.arange(self.SENSOR_WIDTH, dtype=np.float32).reshape(1, -1)
        for x, y in self._fiber_centres:
            disc = ((cols - x) ** 2 + (rows - y) ** 2 <= self.FIBER_RADIUS**2).astype(np.float32)
            disc = self._bin(disc[y0 : y0 + height, x0 : x0 + width])
            used_rows = np.flatnonzero(disc.any(axis=1))
            used_cols = np.flatnonzero(disc.any(axis=0))
            if used_rows.size == 0:
                self._fiber_images.append(None)  # this fiber is outside the camera ROI
                continue
            row_slice = slice(used_rows[0], used_rows[-1] + 1)
            col_slice = slice(used_cols[0], used_cols[-1] + 1)
            self._fiber_images.append((row_slice, col_slice, disc[row_slice, col_slice].copy()))

        # Background noise: a few ready-made noise images, used in random order.
        # Making new random numbers for every pixel of every frame would be too slow.
        noise = self._rng.normal(
            self.BACKGROUND_LEVEL,
            self.NOISE_SD / binning,
            (self.N_NOISE_IMAGES, self._frame_height, self._frame_width),
        )
        self._noise_images = noise.astype(np.float32)

    def _fiber_signals(self, t):
        """Brightness of every fiber at time t (seconds since start)."""
        sines = 0.1 * np.sin(2 * np.pi * self._sine_hz * t + self._sine_phase).sum(axis=0)
        noise = self._rng.normal(0, 0.01, self.N_FIBERS)

        # Transients: each fiber has a small chance per frame to jump up; then it decays.
        self._transient *= np.exp(-self._frame_period_s / 1.0)
        starts = self._rng.random(self.N_FIBERS) < 0.2 * self._frame_period_s
        self._transient[starts] += 0.5

        self._stim_response *= np.exp(-self._frame_period_s / self.STIM_DECAY_S)
        return self._fiber_brightness * (
            1.0 + sines + noise + self._transient + self._stim_response + self._spot_glow()
        )

    def spot_pixel(self, x_v, y_v):
        """Sensor pixel (x, y) where the simulated laser lands for these galvo volts."""
        angle = np.deg2rad(self.SPOT_ROTATION_DEG)
        scale = self.SPOT_PIXELS_PER_VOLT
        x = self.SPOT_AT_ZERO_VOLTS[0] + scale * (np.cos(angle) * x_v - np.sin(angle) * y_v)
        y = self.SPOT_AT_ZERO_VOLTS[1] + scale * (np.sin(angle) * x_v + np.cos(angle) * y_v)
        return x, y

    def simulate_stimulation(self, x_v, y_v, power_mw):
        """A protocol stimulates at these galvo volts: the fiber under the spot answers,
        the others a little."""
        spot_x, spot_y = self.spot_pixel(x_v, y_v)
        centres = np.array(self._fiber_centres)
        distance = np.hypot(centres[:, 0] - spot_x, centres[:, 1] - spot_y)
        hit = np.exp(-((distance / self.FIBER_RADIUS) ** 6))
        self._stim_response += self.STIM_RESPONSE_PER_MW * power_mw * (hit + 0.1 * (1 - hit))

    def _spot_glow(self):
        """Extra brightness of each fiber from the laser spot (0 when the laser is off)."""
        if self.laser_spot is None:
            return 0.0
        x_v, y_v, laser_on = self.laser_spot()
        if not laser_on:
            return 0.0
        spot_x, spot_y = self.spot_pixel(x_v, y_v)
        centres = np.array(self._fiber_centres)
        distance = np.hypot(centres[:, 0] - spot_x, centres[:, 1] - spot_y)
        # Full glow while the spot is on the fiber, falling off quickly at its edge.
        return self.SPOT_GAIN * np.exp(-((distance / self.FIBER_RADIUS) ** 6))

    def _simulated_stimulation(self):
        """Now and then pretend that the laser stimulated the mouse.

        Returns the power in mW if a stimulation starts at this frame, else None.
        The powers take turns.
        """
        if not self.get_setting("simulated_stim") or self.external_stimulation:
            return None
        if self._frame_index == 0 or self._frame_index % self.STIM_EVERY_FRAMES != 0:
            return None
        count = self._frame_index // self.STIM_EVERY_FRAMES - 1
        power = self.STIM_POWERS_MW[count % len(self.STIM_POWERS_MW)]
        gains = np.array(self.STIM_FIBER_GAINS)
        self._stim_response[: len(gains)] += self.STIM_RESPONSE_PER_MW * power * gains
        return power

    def get_frame(self):
        if not self.is_acquiring:
            return None

        # Wait for the time of the next frame, but not longer than the timeout.
        wait = self._next_frame_time - time.perf_counter()
        if wait > FRAME_TIMEOUT_S:
            time.sleep(FRAME_TIMEOUT_S)
            return None
        if wait > 0:
            time.sleep(wait)

        # If the reader was slow, the next frame simply comes late; none is skipped.
        self._next_frame_time = max(
            self._next_frame_time + self._frame_period_s, time.perf_counter()
        )

        stim = self._simulated_stimulation()
        signals = self._fiber_signals(self._frame_index * self._frame_period_s)
        frame = self._noise_images[self._rng.integers(self.N_NOISE_IMAGES)].copy()
        for fiber_image, signal in zip(self._fiber_images, signals):
            if fiber_image is None:
                continue
            row_slice, col_slice, disc = fiber_image
            frame[row_slice, col_slice] += signal * disc

        self._frame_index += 1
        self.last_frame_info = {
            "camera_frame_number": self._frame_index,
            "camera_time_s": self._frame_index * self._frame_period_s,
        }
        if stim is not None:
            self.last_frame_info["stim"] = stim  # power (mW) of the stimulation starting now
        return np.clip(frame, 0, self.max_value).astype(np.uint16)


def turn_off_post_processing(cam):
    """Switch off every on-camera processing feature that changes pixel values.

    cam: an open PyVCAM camera. The Prime 95B has despeckle filters (on by
    factory default), PrimeEnhance denoising and PrimeLocate. The camera lists
    its features in cam.post_processing_table as {feature name: {parameter
    name: ...}}; each feature that can be switched has a parameter whose name
    contains "ENABLED". Every such parameter is set to 0 and read back.

    Returns (report, still_on):
    report    one line of text for the _config.h5 file, for example
              "off: DESPECKLE BRIGHT HIGH, DENOISING; no switch found: X"
    still_on  names of features that are still enabled after trying
    """
    switched_off = []
    no_switch = []
    still_on = []
    for feature_name, parameters in cam.post_processing_table.items():
        switches = [name for name in parameters if "ENABLED" in name.upper()]
        if not switches:
            no_switch.append(feature_name)
            continue
        for parameter_name in switches:
            cam.set_post_processing_param(feature_name, parameter_name, 0)
            if cam.get_post_processing_param(feature_name, parameter_name) != 0:
                still_on.append(feature_name)
        if feature_name not in still_on:
            switched_off.append(feature_name)

    parts = []
    if switched_off:
        parts.append("off: " + ", ".join(switched_off))
    if still_on:
        parts.append("STILL ON: " + ", ".join(still_on))
    if no_switch:
        parts.append("no switch found: " + ", ".join(no_switch))
    if not parts:
        parts.append("camera reports no processing features")
    return "; ".join(parts), still_on


class Prime95B(Camera):
    """Photometrics Prime 95B through PyVCAM (package `pyvcam` 2.x from PyPI).

    Tested on the rig (15 December 2026): live view with the internal trigger
    works. Not tested on the camera yet: recording to disk, and everything
    with the external trigger. If the camera misbehaves, run
    `uv run python -m fiberquest.engine.camera_check` on the rig.

    The default settings are the ones used in Teledyne Beacon on the rig
    (15 December 2026): port 0, speed 1 (100 MHz), gain 1 (HDR, 16 bit),
    exposure 5 ms, region 600 x 600 in the middle of the sensor (x 300, y 300),
    no binning, clearing "Never".

    Internal trigger: the camera runs freely; one frame takes exposure plus
    readout, so the frame rate follows from the exposure and the camera ROI.
    "Frame rate" is therefore shown read-only (the value the camera measured).
    External trigger: one frame per rising edge on the trigger input.

    Fixed choices (decided 15 December 2026, see spec section 3.3):
    - All on-camera processing (despeckle, PrimeEnhance, PrimeLocate) is switched
      off at every start, so the saved frames are raw data. The camera refuses to
      start if a feature stays on.
    - Expose out is set to "Any Row": the signal is high while any row is
      exposing, so low means the sensor is dark (the gap for laser pulses).
    - 16-bit mode is the intended mode; check "Speed" and "Bit depth" in the
      settings on the rig, because the index numbers were not confirmed.

    Cooling (not tested on the camera yet): fan speed and sensor temperature
    setpoint are settings, default fan "Medium" and 0 degrees C. They are sent to
    the camera when it is opened, when the setting is changed, and before every
    start, always while the camera is stopped. The fan choice "Off" of the
    camera is not offered: it is only for liquid cooling.
    """

    model = "Photometrics Prime 95B"
    max_value = 65535

    # The manual gives a factory bias level of about 100 counts. Measure it with a
    # dark frame on the rig and change the "Bias offset" setting if it differs.
    FACTORY_BIAS_OFFSET = 100
    # Readout time of one sensor row in microseconds, by bit depth. 16 bit was
    # measured on the rig (12.336 ms for 600 rows). 12 bit is from the manual
    # (12.5 ms for 1200 rows) and was not measured.
    ROW_TIME_US = {16: 20.56, 12: 10.42}
    SENSOR_WIDTH = 1200
    SENSOR_HEIGHT = 1200
    # Fan speeds by their PVCAM number (PL_FAN_SPEEDS). Number 3 is "Off", which is
    # only for liquid cooling and is left out on purpose.
    FAN_SPEEDS = {"High": 0, "Medium": 1, "Low": 2}

    def __init__(self):
        super().__init__()
        self._cam = None
        self._pvc = None
        self._add_setting(Setting("exposure_ms", "Exposure", "float", 5.0, 0.01, 10000.0, unit="ms"))
        self._add_setting(
            Setting("frame_rate_hz", "Frame rate (measured)", "float", 0.0, unit="Hz", read_only=True)
        )
        self._add_setting(Setting("binning", "Binning", "choice", 1, choices=[1, 2, 4]))
        self._add_centred_roi_settings()
        self._add_setting(Setting("roi_width", "ROI width", "int", 600, 1, self.SENSOR_WIDTH, unit="px"))
        self._add_setting(Setting("roi_height", "ROI height", "int", 600, 1, self.SENSOR_HEIGHT, unit="px"))
        self._centre_roi()
        # Port, speed and gain are index numbers in the camera's own tables, as
        # Beacon shows them: port 0 "CMOS", speed 1 "100 MHz", gain 1 "HDR (16bit)".
        # Together they select the bit depth mode. The Prime 95B has 16 bit only
        # with exactly these three values (camera check on the rig, 15 Dec 2026),
        # and 16 bit is what we record, so they are fixed and not shown in the
        # settings window. They are still written to the _config.h5.
        for name, label, value in [
            ("readout_port", "Readout port", 0),
            ("speed", "Speed index", 1),
            ("gain", "Gain index", 1),
        ]:
            self._add_setting(Setting(name, label, "int", value, read_only=True, hidden=True))
        self._add_setting(Setting("bit_depth", "Bit depth", "int", 16, unit="bit", read_only=True))
        # Signal the camera adds to every pixel even in the dark. It is subtracted
        # before dF/F is computed for the online display. It does not change the saved data.
        self._add_setting(
            Setting("offset_counts", "Bias offset", "int", self.FACTORY_BIAS_OFFSET, 0, 65535, unit="counts")
        )
        # Cooling. Sent to the camera only while it is stopped (see _apply_cooling).
        self._add_setting(Setting("fan_speed", "Fan speed", "choice", "Medium", choices=list(self.FAN_SPEEDS)))
        self._add_setting(
            Setting("temperature_setpoint_c", "Sensor temperature setpoint", "float", 0.0, -25.0, 25.0, unit="°C")
        )
        self._add_setting(
            Setting(
                "sensor_temperature_c",
                "Sensor temperature (°C, read while stopped)",
                "text",
                "not read yet",
                read_only=True,
            )
        )
        # Information the camera reports at start. Shown in the form and written to the _config.h5.
        for name, label in [
            ("speed_name", "Speed"),
            ("gain_name", "Gain"),
            ("expose_out_mode", "Expose out"),
            ("clear_mode", "Clearing"),
            ("post_processing", "On-camera processing"),
            ("readout_ms", "Readout time (ms, computed from rows)"),
        ]:
            self._add_setting(Setting(name, label, "text", "not read yet", read_only=True))

    def open(self):
        if self.is_open:
            return
        # Imported here so this module also loads on computers without PyVCAM.
        try:
            from pyvcam import constants, pvc
            from pyvcam.camera import Camera as PyvcamCamera
        except Exception as error:
            raise RuntimeError(
                "PyVCAM / PVCAM runtime not found. Install the Photometrics PVCAM runtime "
                f"and run 'uv sync --extra hardware'. ({error})"
            ) from error

        self._pvc = pvc
        self._constants = constants
        try:
            pvc.init_pvcam()
            self._cam = next(PyvcamCamera.detect_camera())
            self._cam.open()
        except StopIteration:
            pvc.uninit_pvcam()
            raise RuntimeError("No Photometrics camera found. Is it switched on and connected?") from None
        except Exception as error:
            pvc.uninit_pvcam()
            raise RuntimeError(f"Could not open the Photometrics camera: {error}") from error

        self.SENSOR_WIDTH, self.SENSOR_HEIGHT = self._cam.sensor_size
        self._centre_roi()
        # Offer only the binning factors this camera has (the manual lists 1 and 2).
        if self._cam.binnings is not None:
            square = sorted({bin_x for bin_x, bin_y in self._cam.binnings if bin_x == bin_y})
            if square:
                self._settings["binning"].choices = square
        self._settings["bit_depth"].value = int(self._cam.bit_depth)
        self.max_value = 2 ** int(self._cam.bit_depth) - 1
        try:
            # Beacon shows this as "ADC offset". Used only for dF/F on screen.
            self._settings["offset_counts"].value = int(self._cam.adc_offset)
        except Exception:
            pass  # not reported: keep the factory value
        self.is_open = True
        try:
            # The range of setpoints this camera accepts (reported in 1/100 degree).
            parameter = constants.PARAM_TEMP_SETPOINT
            self._settings["temperature_setpoint_c"].minimum = (
                self._cam.get_param(parameter, constants.ATTR_MIN) / 100
            )
            self._settings["temperature_setpoint_c"].maximum = (
                self._cam.get_param(parameter, constants.ATTR_MAX) / 100
            )
        except Exception:
            pass  # not reported: keep the wide default range
        problem = self._apply_cooling()
        if problem:
            log.warning(problem)
        log.info(
            "Opened %s, sensor %s, PVCAM %s, bias offset %s",
            getattr(self._cam, "name", "?"),
            self._cam.sensor_size,
            _try(pvc.get_pvcam_version),
            self._settings["offset_counts"].value,
        )

    def close(self):
        if not self.is_open:
            return
        self.stop()
        self._cam.close()
        self._pvc.uninit_pvcam()
        self._cam = None
        self.is_open = False

    # --- cooling ---

    def _apply_cooling(self):
        """Send fan speed and temperature setpoint to the camera and read the temperature.

        Only while the camera is stopped: asking the Prime 95B anything during an
        acquisition can stop it. Returns "" or a text saying what went wrong.
        """
        if not self.is_open or self.is_acquiring:
            return ""
        problems = []
        try:
            self._cam.fan_speed = self.FAN_SPEEDS[self.get_setting("fan_speed")]
        except Exception as error:
            problems.append(f"Could not set the fan speed: {error}")
        try:
            self._cam.temp_setpoint = self.get_setting("temperature_setpoint_c")
        except Exception as error:
            problems.append(f"Could not set the temperature setpoint: {error}")
        self._read_temperature()
        return " ".join(problems)

    def _read_temperature(self):
        """Read the sensor temperature into its setting. Only while stopped."""
        if self.is_open and not self.is_acquiring:
            temperature = _try(lambda: f"{self._cam.temp:.1f}")
            self._settings["sensor_temperature_c"].value = str(temperature)

    def set_setting(self, name, value):
        super().set_setting(name, value)
        if name in ("fan_speed", "temperature_setpoint_c"):
            # Cooling takes minutes, so it is sent at once and not only at the next start.
            problem = self._apply_cooling()
            if problem:
                raise ValueError(problem)

    def list_settings(self):
        self._read_temperature()  # so the settings window shows the temperature of now
        return super().list_settings()

    def _exposure_mode(self, trigger_mode):
        """Find the camera's exposure mode for our trigger mode.

        cam.exp_modes is a dictionary {mode name: number} reported by the camera.
        The manual calls them "Timed Mode (Internal)" and "Edge Mode": in Edge
        Mode every rising edge on Trigger In starts one frame, and the exposure
        time is the one set here. The mode is chosen by its PVCAM number, not by
        its name, because "Software Edge" would also match the word "edge".
        """
        if trigger_mode == "internal":
            wanted = self._constants.EXT_TRIG_INTERNAL
        else:
            wanted = self._constants.EXT_TRIG_EDGE_RISING
        if wanted not in self._cam.exp_modes.values():
            raise RuntimeError(
                f"The camera does not offer the exposure mode needed for '{trigger_mode}' "
                f"triggering. It offers: {list(self._cam.exp_modes)}."
            )
        return wanted

    def _driver_buffer_frames(self):
        """How many frames the driver may hold while the reader is briefly behind.

        PyVCAM throws away the oldest frame without an error when this buffer is
        full, so it is made large: about 10 s of frames at 50 Hz, but not more
        than about 1 GB of memory.
        """
        binning = self.get_setting("binning")
        frame_bytes = 2 * (self.get_setting("roi_width") // binning) * (
            self.get_setting("roi_height") // binning
        )
        return int(max(16, min(500, 1e9 // max(frame_bytes, 1))))

    def start(self, trigger_mode="internal"):
        _check_trigger_mode(trigger_mode)
        if not self.is_open:
            raise RuntimeError("Open the camera before starting it.")
        if self.is_acquiring:
            return
        self._check_roi_fits(self.SENSOR_WIDTH, self.SENSOR_HEIGHT)
        cam = self._cam

        # Cooling, and the temperature at the start for the _config.h5. A problem here is
        # only logged: it must not prevent a recording.
        problem = self._apply_cooling()
        if problem:
            log.warning(problem)

        # The PyVCAM documentation asks for this order: port, then speed, then gain.
        cam.readout_port = self.get_setting("readout_port")
        cam.speed = self.get_setting("speed")
        cam.gain = self.get_setting("gain")
        self._settings["bit_depth"].value = int(cam.bit_depth)
        self.max_value = 2 ** int(cam.bit_depth) - 1
        self._settings["speed_name"].value = str(cam.speed_name)
        self._settings["gain_name"].value = str(cam.gain_name)

        # Raw data only: switch off everything in the camera that changes pixel values.
        # Done after port and speed, because the list of features can depend on them.
        report, still_on = turn_off_post_processing(cam)
        try:
            # PrimeLocate (the camera sends only patches around bright spots).
            if cam.check_param(self._constants.PARAM_CENTROIDS_ENABLED):
                cam.set_param(self._constants.PARAM_CENTROIDS_ENABLED, False)
                if cam.get_param(self._constants.PARAM_CENTROIDS_ENABLED):
                    still_on.append("PrimeLocate")
        except AttributeError:
            pass  # this camera has no such feature
        self._settings["post_processing"].value = report
        if still_on:
            raise RuntimeError(
                "On-camera processing could not be switched off: "
                + ", ".join(still_on)
                + ". Not starting, because the frames would not be raw data."
            )

        # Expose out "Any Row": high while any row is exposing. Used in both trigger
        # modes, because this mode also changes when the camera accepts the next trigger.
        any_row = self._constants.EXPOSE_OUT_ANY_ROW
        if any_row not in cam.exp_out_modes.values():
            raise RuntimeError(
                "The camera does not offer the expose out mode 'Any Row'. "
                f"It offers: {list(cam.exp_out_modes)}."
            )
        cam.exp_out_mode = any_row
        self._settings["expose_out_mode"].value = "Any Row"

        # Clearing "Never", as in Beacon on the rig. If the camera does not offer
        # it, its own choice is kept and shown.
        try:
            if "Never" in cam.clear_modes:
                cam.clear_mode = "Never"
            names = {number: name for name, number in cam.clear_modes.items()}
            self._settings["clear_mode"].value = str(names.get(cam.clear_mode, cam.clear_mode))
        except Exception as error:
            self._settings["clear_mode"].value = f"not set ({error})"

        # ROI position and size are in sensor pixels; binning is applied on top.
        # reset_rois first: without it PyVCAM adds a second ROI on the second start
        # (the camera supports several) or refuses it as overlapping.
        cam.reset_rois()
        cam.set_roi(
            self.get_setting("roi_x"),
            self.get_setting("roi_y"),
            self.get_setting("roi_width"),
            self.get_setting("roi_height"),
        )
        cam.binning = self.get_setting("binning")

        cam.exp_mode = self._exposure_mode(trigger_mode)
        # Exposure in microseconds, so values below 1 ms are possible.
        cam.exp_res = self._constants.EXP_RES_ONE_MICROSEC
        exposure_us = int(round(self.get_setting("exposure_ms") * 1000))

        # Ask the camera to send its own frame number and timestamps with each frame.
        # They travel next to the image and do not change any pixel.
        try:
            cam.metadata_enabled = True
            self._has_metadata = True
        except Exception:
            self._has_metadata = False

        # Readout time: computed from the number of rows, not asked from the camera.
        # NEVER read cam.readout_time while an acquisition runs: on the rig
        # (15 Dec 2026) that stopped the acquisition at once ("Acquisition not
        # active", no frames). Before the start the camera gives a wrong value
        # (0.041 ms for 600 rows). Binning does not shorten the readout.
        row_us = self.ROW_TIME_US.get(int(cam.bit_depth), self.ROW_TIME_US[16])
        readout_ms = self.get_setting("roi_height") * row_us / 1000
        self._settings["readout_ms"].value = f"{readout_ms:.3f}"

        self.frames_lost = 0
        self._last_frame_count = 0
        buffer_frames = self._driver_buffer_frames()
        log.info(
            "Starting: trigger %s, exposure %d us, %s, driver buffer %d frames",
            trigger_mode,
            exposure_us,
            {setting.name: setting.value for setting in self._settings.values()},
            buffer_frames,
        )
        cam.start_live(
            exp_time=exposure_us,
            buffer_frame_count=buffer_frames,
            reset_frame_counter=True,
        )
        self.is_acquiring = True
        self._trigger_mode = trigger_mode
        self._start_time = time.perf_counter()
        self._last_frame_time = None
        log.info("Started.")

    def stop(self):
        if self.is_acquiring:
            self._cam.finish()
            self.is_acquiring = False

    def get_frame(self):
        if not self.is_acquiring:
            return None
        try:
            # Oldest frame first, so frames come in order.
            frame, frames_per_second, frame_count = self._cam.poll_frame(
                timeout_ms=int(FRAME_TIMEOUT_S * 1000), oldestFrame=True, copyData=True
            )
        except RuntimeError as error:
            # PyVCAM reports "no frame in time" as a RuntimeError with this text.
            text = str(error).lower()
            if "timeout" in text:
                return None
            if "not active" in text:
                # The camera says it is idle. Right after the start this may only
                # mean that the first exposure has not begun, so wait a little
                # before calling it an error. With external triggers it may simply
                # be waiting for the next trigger, so that is never an error here.
                last = self._last_frame_time or self._start_time
                waiting_for_trigger = self._trigger_mode == "external"
                if waiting_for_trigger or time.perf_counter() - last < NOT_ACTIVE_PATIENCE_S:
                    time.sleep(0.005)
                    return None
            message = self._describe_failure(error)
            # The acquisition is over: stop it, so settings can be changed and a
            # new start is possible.
            try:
                self.stop()
            except Exception as stop_error:
                log.warning("Stopping after the failure also failed: %s", stop_error)
            raise RuntimeError(message) from error
        self._last_frame_time = time.perf_counter()
        self._settings["frame_rate_hz"].value = float(frames_per_second)

        # frame_count is the driver's count of frames received from the camera.
        # A jump of more than one means the driver buffer was full and frames
        # were thrown away before we could read them.
        if self._last_frame_count > 0 and frame_count > self._last_frame_count + 1:
            self.frames_lost += frame_count - self._last_frame_count - 1
        self._last_frame_count = frame_count

        self.last_frame_info = {"camera_frame_number": int(frame_count)}
        if self._has_metadata and "meta_data" in frame:
            header = frame["meta_data"]["frame_header"]
            # The camera's own frame number, and the time of the start of the
            # exposure on the camera clock (picoseconds, about 20 us accurate).
            self.last_frame_info["camera_frame_number"] = int(header["frameNr"])
            self.last_frame_info["camera_time_s"] = header["timestampBofPs"] * 1e-12
        # pixel_data has shape (height, width).
        return np.asarray(frame["pixel_data"], dtype=np.uint16)

    def _describe_failure(self, error):
        """Everything known about a failed acquisition, for the status line and the log."""
        waited = time.perf_counter() - (self._last_frame_time or self._start_time)
        return (
            f"{error} Camera status: {_try(self._cam.check_frame_status)}. "
            f"Frames received before this: {self._last_frame_count}. "
            f"No frame for {waited:.1f} s. Trigger mode: {self._trigger_mode}. "
            "If Teledyne Beacon or another camera program is open, close it. "
            "Details are in the log file (logs/fiberquest_engine.log)."
        )


# How long the camera may report "not active" without a frame before it is an error.
NOT_ACTIVE_PATIENCE_S = 3.0


def _try(function):
    """Call a function that only gives information; return the error text if it fails."""
    try:
        return function()
    except Exception as error:
        return f"(not available: {error})"


def create_camera(name):
    """Make a camera object by name: "simulated" or "prime95b"."""
    if name == "simulated":
        return SimulatedCamera()
    if name == "prime95b":
        return Prime95B()
    raise ValueError(f"Unknown camera '{name}'. Choose one of {CAMERA_NAMES}.")
