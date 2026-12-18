"""The NI board: galvo mirrors (two analog outputs) and the laser gate (one digital line).

Two boards with the same methods:
- NiBoard: a real NI board through the `nidaqmx` package.
- SimulatedBoard: remembers what it was told, for work away from the rig.

Safety rules, enforced here and not in the window:
- No voltage outside the limits of the hardware settings ever reaches the mirrors.
- The laser gate is off after open, and make_safe() switches it off, stops any
  waveform and parks the mirrors. make_safe() runs on stop, on close, when the
  window disappears, and after any error of the board.

Not here yet: camera triggers, aux recording, stimulation protocols.

Use:

    board = create_board({"board": "simulated"})
    board.open()
    board.go_to(0.5, -0.2)
    board.start_waveform("circle", frequency_hz=20, x_amplitude_v=1, y_amplitude_v=1)
    board.stop_waveform()   # also parks the mirrors
    board.close()
"""

import logging
import time

import numpy as np

from fiberquest.engine.camera import Setting
from fiberquest.engine.waveforms import make_waveform

log = logging.getLogger("fiberquest.daq")

BOARD_NAMES = ["simulated", "ni"]
BOARD_LABELS = {"simulated": "Simulated board", "ni": "NI board"}

# Hardware settings and their values when the configuration file does not give them.
HARDWARE_DEFAULTS = {
    "board": "simulated",
    "device": "Dev1",
    "galvo_x_channel": "ao0",
    "galvo_y_channel": "ao1",
    "volts_per_degree": 0.5,
    "galvo_x_limit_v": 5.0,
    "galvo_y_limit_v": 5.0,
    "park_x_v": 0.0,
    "park_y_v": 0.0,
    "output_rate_hz": 10000,
    "max_frequency_hz": 200.0,
    "laser_gate_line": "",
    # Laser over USB (engine/laser.py)
    "laser": "none",
    "laser_port": "",
    # Highest power setting of the laser, in mW (the setting, not the power at
    # the fiber tip). Only changed by editing config/fiberquest.yaml.
    "laser_max_power_mw": 75.0,
    # Fiber scan (engine/calibration.py)
    "scan_centre_x_v": 0.0,
    "scan_centre_y_v": 0.0,
    "scan_half_width_v": 1.0,
    "scan_points": 20,
    "scan_fine_points": 9,
    "scan_frames_skipped": 2,
}
# The galvo driver accepts at most this voltage, whatever the limits say.
MAX_GALVO_V = 10.0


def hardware_values(values=None):
    """The hardware settings as a full dictionary: the defaults plus the given values."""
    merged = dict(HARDWARE_DEFAULTS)
    for name, value in (values or {}).items():
        if name in merged:
            merged[name] = value
    return merged


# The settings that belong to the laser and to the fiber scan. Each group has
# its own settings window.
LASER_SETTING_NAMES = ["laser_gate_line", "laser", "laser_port", "laser_max_power_mw"]
SCAN_SETTING_NAMES = [
    "scan_centre_x_v", "scan_centre_y_v", "scan_half_width_v",
    "scan_points", "scan_fine_points", "scan_frames_skipped",
]


def list_hardware_settings(values=None, group=None):
    """The hardware settings as a list of Setting, for the settings windows.

    group: "galvos" gives the board and mirror settings, "laser" the laser
    settings, "scan" the fiber scan settings, None all of them.
    """
    v = hardware_values(values)
    settings = [
        Setting("board", "Board", "choice", v["board"], choices=list(BOARD_NAMES)),
        Setting("device", "NI device name", "string", v["device"]),
        Setting("galvo_x_channel", "Galvo X output", "string", v["galvo_x_channel"]),
        Setting("galvo_y_channel", "Galvo Y output", "string", v["galvo_y_channel"]),
        Setting(
            "volts_per_degree",
            "Galvo scale (check jumper)",
            "choice",
            v["volts_per_degree"],
            choices=[0.5, 0.8, 1.0],
            unit="V/°",
        ),
        Setting("galvo_x_limit_v", "Galvo X limit (±)", "float", v["galvo_x_limit_v"], 0.0, MAX_GALVO_V, unit="V"),
        Setting("galvo_y_limit_v", "Galvo Y limit (±)", "float", v["galvo_y_limit_v"], 0.0, MAX_GALVO_V, unit="V"),
        Setting("park_x_v", "Park position X", "float", v["park_x_v"], -MAX_GALVO_V, MAX_GALVO_V, unit="V"),
        Setting("park_y_v", "Park position Y", "float", v["park_y_v"], -MAX_GALVO_V, MAX_GALVO_V, unit="V"),
        Setting("output_rate_hz", "Waveform output rate", "int", v["output_rate_hz"], 100, 100000, unit="samples/s"),
        Setting("max_frequency_hz", "Fastest waveform allowed", "float", v["max_frequency_hz"], 0.1, 5000.0, unit="Hz"),
        Setting("laser_gate_line", "Laser gate line (empty: none)", "string", v["laser_gate_line"]),
        # Chosen in the Hardware group of the window, not in the settings window.
        Setting("laser", "Laser USB link", "choice", v["laser"], choices=["none", "simulated", "obis"], hidden=True),
        Setting("laser_port", "OBIS COM port (for example COM5)", "string", v["laser_port"]),
        Setting(
            "laser_max_power_mw",
            "Max power setting (edit config/fiberquest.yaml)",
            "float",
            v["laser_max_power_mw"],
            unit="mW",
            read_only=True,
        ),
        Setting("scan_centre_x_v", "Centre of the scan X", "float", v["scan_centre_x_v"], -MAX_GALVO_V, MAX_GALVO_V, unit="V"),
        Setting("scan_centre_y_v", "Centre of the scan Y", "float", v["scan_centre_y_v"], -MAX_GALVO_V, MAX_GALVO_V, unit="V"),
        Setting("scan_half_width_v", "Half width of the scan (±)", "float", v["scan_half_width_v"], 0.001, MAX_GALVO_V, unit="V"),
        Setting("scan_points", "Grid points per side", "int", v["scan_points"], 3, 200),
        Setting("scan_fine_points", "Fine grid points per side (0: no fine scan)", "int", v["scan_fine_points"], 0, 51),
        Setting("scan_frames_skipped", "Frames skipped after each move", "int", v["scan_frames_skipped"], 0, 20),
    ]
    if group == "laser":
        return [setting for setting in settings if setting.name in LASER_SETTING_NAMES]
    if group == "scan":
        return [setting for setting in settings if setting.name in SCAN_SETTING_NAMES]
    if group == "galvos":
        other = LASER_SETTING_NAMES + SCAN_SETTING_NAMES
        return [setting for setting in settings if setting.name not in other]
    return settings


class Board:
    """Common part of all boards: limits, state and the safety behavior.

    A real board writes the methods whose names start with "_hw_".
    """

    def __init__(self, hardware=None):
        self.hardware = hardware_values(hardware)
        self.is_open = False
        self.error = ""  # the last problem, shown in the window
        self.laser_on = False
        # True while a fiber scan runs without a gate line: the user has switched
        # the laser on by hand. Only the simulated camera looks at this.
        self.laser_assumed_on = False
        self._x_v = 0.0
        self._y_v = 0.0
        # While a waveform plays: (x array, y array, rate, time it started, description)
        self._waveform = None
        # Asked before the gate opens: returns why it must stay closed, or "".
        # The acquisition process sets it to the laser's gate_allowed. It is
        # asked only when the gate opens; a timed gate waveform (protocols,
        # later) must ask it too before it starts.
        self.gate_check = None
        # The timed laser pulses of a protocol, while one is prepared or runs.
        self._pulse_plan = None

    # --- open and close -----------------------------------------------------

    def open(self):
        """Connect to the board, switch the laser gate off and park the mirrors."""
        if self.is_open:
            return
        self._check_settings()
        try:
            self._hw_open()
            self.is_open = True
            self.error = ""
            self._hw_laser_gate(False)
            self.laser_on = False
            self.park()
        except Exception as error:
            self.is_open = False
            self.error = str(error)
            log.exception("Could not open the board")
            try:
                self._hw_close()
            except Exception:
                pass
            raise RuntimeError(f"Could not open the board: {error}") from error
        log.info("Board open: %s, settings %s", self.label(), self.hardware)

    def close(self):
        """Laser off, mirrors parked, connection released. Safe to call twice."""
        if not self.is_open:
            return
        self.make_safe()
        try:
            self._hw_close()
        finally:
            self.is_open = False

    def make_safe(self):
        """Laser gate off, waveform stopped, mirrors parked. Never raises.

        Every step is tried even if another one fails.
        """
        if not self.is_open:
            return
        problems = []
        for step in (
            self.stop_pulse_plan, self._laser_off, self._stop_waveform_only, self._write_park
        ):
            try:
                step()
            except Exception as error:
                problems.append(str(error))
        if problems:
            self.error = " ".join(problems)
            log.error("Problem while making the board safe: %s", self.error)

    # --- mirrors -------------------------------------------------------------

    def go_to(self, x_v, y_v):
        """Stop any waveform and hold the mirrors at these voltages."""
        self._need_open()
        x_v, y_v = float(x_v), float(y_v)
        self._check_limits(np.array([x_v]), np.array([y_v]))
        self._guarded(self._stop_waveform_only)
        self._guarded(self._write_point, x_v, y_v)

    def park(self):
        """Stop any waveform and send the mirrors to the park position."""
        self.go_to(self.hardware["park_x_v"], self.hardware["park_y_v"])

    def start_waveform(self, kind, frequency_hz, x_amplitude_v, y_amplitude_v,
                       x_offset_v=0.0, y_offset_v=0.0, lines=10):
        """Play a standard waveform again and again, timed by the board."""
        self._need_open()
        if frequency_hz > self.hardware["max_frequency_hz"]:
            raise ValueError(
                f"{frequency_hz:g} Hz is faster than the fastest waveform allowed "
                f"({self.hardware['max_frequency_hz']:g} Hz, see Settings > Galvos and board)."
            )
        rate = float(self.hardware["output_rate_hz"])
        x, y = make_waveform(
            kind, frequency_hz, rate, x_amplitude_v, y_amplitude_v, x_offset_v, y_offset_v, lines
        )
        self._check_limits(x, y)
        self._guarded(self._stop_waveform_only)
        self._guarded(self._hw_start_waveform, x, y, rate)
        self._waveform = (x, y, rate, time.perf_counter(), f"{kind}, {frequency_hz:g} Hz")
        log.info("Waveform started: %s, %d samples at %g samples/s", kind, len(x), rate)

    def stop_waveform(self):
        """Stop the waveform and park the mirrors."""
        self.park()

    # --- laser ---------------------------------------------------------------

    def has_laser_gate(self):
        return str(self.hardware["laser_gate_line"]).strip() != ""

    def set_laser(self, on):
        """Open or close the laser gate."""
        self._need_open()
        if not on:
            self._guarded(self._laser_off)
            return
        if not self.has_laser_gate():
            raise ValueError("No laser gate line is set (Settings > Opto laser).")
        problem = self.gate_check() if self.gate_check is not None else ""
        if problem:
            raise RuntimeError(f"Laser gate not opened: {problem}")
        self._guarded(self._hw_laser_gate, True)
        self.laser_on = True
        log.info("Laser gate ON")

    # --- timed laser pulses of a protocol -----------------------------------

    # True for a board that sends the camera triggers itself. Then frames and
    # laser pulses share one clock. The simulated board does not: the simulated
    # camera times itself.
    triggers_camera = False

    def prepare_pulse_plan(self, plan):
        """Get ready to fire one laser pulse in the dark gap of given frames.

        plan: frame_rate_hz, total_frames, pulse_delay_ms (from the start of a
        frame to its pulse), pulse_ms, and stim_frames, a list of
        (first frame, number of frames) counted from 0. Raises if the board or
        the laser is not ready; then nothing is prepared.
        """
        self._need_open()
        if plan["pulse_delay_ms"] + plan["pulse_ms"] > 1000.0 / plan["frame_rate_hz"]:
            raise ValueError("The laser pulse does not fit in the frame period.")
        problem = self.gate_check() if self.gate_check is not None else ""
        if problem and plan["stim_frames"]:
            raise RuntimeError(f"Laser pulses not started: {problem}")
        self._guarded(self._hw_prepare_pulse_plan, plan)
        self._pulse_plan = plan

    def start_pulse_plan(self):
        """Start the prepared pulses (and the camera triggers, on a board that sends them)."""
        if self._pulse_plan is None:
            raise RuntimeError("No laser pulses were prepared.")
        self._guarded(self._hw_start_pulse_plan)
        log.info("Laser pulse plan started: %d stimulations", len(self._pulse_plan["stim_frames"]))

    def stop_pulse_plan(self):
        """Stop the timed pulses. Does nothing if none run."""
        if self._pulse_plan is None:
            return
        self._pulse_plan = None
        self._hw_stop_pulse_plan()

    def _hw_prepare_pulse_plan(self, plan):
        raise NotImplementedError

    def _hw_start_pulse_plan(self):
        raise NotImplementedError

    def _hw_stop_pulse_plan(self):
        raise NotImplementedError

    # --- state ---------------------------------------------------------------

    def label(self):
        """Short name of the board, for example "Simulated board" or "NI Dev1"."""
        if self.hardware["board"] == "ni":
            return f"NI {self.hardware['device']}"
        return BOARD_LABELS.get(self.hardware["board"], self.hardware["board"])

    def position(self):
        """Where the mirrors are now, in volts. While a waveform plays this is
        worked out from the time since its start, so it is only approximate."""
        if self._waveform is None:
            return self._x_v, self._y_v
        x, y, rate, start_time, _description = self._waveform
        index = int((time.perf_counter() - start_time) * rate) % len(x)
        return float(x[index]), float(y[index])

    def waveform_path(self):
        """The (x, y) arrays being played, or None."""
        if self._waveform is None:
            return None
        return self._waveform[0], self._waveform[1]

    def status(self):
        x_v, y_v = self.position()
        return {
            "board": self.label(),
            "open": self.is_open,
            "error": self.error,
            "scanning": self._waveform is not None,
            "waveform": self._waveform[4] if self._waveform else "",
            "laser_on": self.laser_on,
            "has_laser_gate": self.has_laser_gate(),
            "x_v": x_v,
            "y_v": y_v,
            "x_limit_v": float(self.hardware["galvo_x_limit_v"]),
            "y_limit_v": float(self.hardware["galvo_y_limit_v"]),
            "max_frequency_hz": float(self.hardware["max_frequency_hz"]),
        }

    # --- helpers -------------------------------------------------------------

    def _need_open(self):
        if not self.is_open:
            reason = f" ({self.error})" if self.error else ""
            raise RuntimeError(f"The board is not connected{reason}.")

    def _check_settings(self):
        h = self.hardware
        for axis in ("x", "y"):
            limit = float(h[f"galvo_{axis}_limit_v"])
            if not 0 <= limit <= MAX_GALVO_V:
                raise ValueError(f"The galvo {axis.upper()} limit must be between 0 and {MAX_GALVO_V} V.")
            if abs(float(h[f"park_{axis}_v"])) > limit:
                raise ValueError(f"The park position {axis.upper()} is outside the galvo limit.")

    def _check_limits(self, x, y):
        """Raise ValueError if any sample is outside the limits. Nothing is sent then."""
        for name, values in (("x", x), ("y", y)):
            limit = float(self.hardware[f"galvo_{name}_limit_v"])
            largest = float(np.max(np.abs(values)))
            if largest > limit + 1e-9:
                raise ValueError(
                    f"Galvo {name.upper()} would go to {largest:.3f} V. "
                    f"The limit is ±{limit:g} V (see Settings > Galvos and board)."
                )

    def _guarded(self, function, *arguments):
        """Run one board action. If it fails: make everything safe, then report it."""
        try:
            function(*arguments)
        except Exception as error:
            log.exception("Board error")
            self.make_safe()
            self.error = str(error)
            raise RuntimeError(f"Board error: {error}. Laser off, mirrors parked.") from error

    def _laser_off(self):
        self._hw_laser_gate(False)
        if self.laser_on:
            log.info("Laser gate off")
        self.laser_on = False

    def _stop_waveform_only(self):
        if self._waveform is not None:
            self._waveform = None
            self._hw_stop_waveform()

    def _write_point(self, x_v, y_v):
        self._hw_write_point(x_v, y_v)
        self._x_v, self._y_v = x_v, y_v

    def _write_park(self):
        self._write_point(float(self.hardware["park_x_v"]), float(self.hardware["park_y_v"]))

    # --- to be written by each board ----------------------------------------

    def _hw_open(self):
        raise NotImplementedError

    def _hw_close(self):
        raise NotImplementedError

    def _hw_write_point(self, x_v, y_v):
        raise NotImplementedError

    def _hw_start_waveform(self, x, y, rate_hz):
        raise NotImplementedError

    def _hw_stop_waveform(self):
        raise NotImplementedError

    def _hw_laser_gate(self, on):
        raise NotImplementedError


class SimulatedBoard(Board):
    """A board that does nothing but remember. `written` lists what would have been sent."""

    def __init__(self, hardware=None):
        super().__init__(hardware)
        self.written = []  # ("point", x, y), ("waveform", n samples, rate), ("stop",), ("gate", on)

    def _hw_open(self):
        pass

    def _hw_close(self):
        pass

    def _hw_write_point(self, x_v, y_v):
        self.written.append(("point", x_v, y_v))

    def _hw_start_waveform(self, x, y, rate_hz):
        self.written.append(("waveform", len(x), rate_hz))

    def _hw_stop_waveform(self):
        self.written.append(("stop",))

    def _hw_laser_gate(self, on):
        self.written.append(("gate", bool(on)))

    def _hw_prepare_pulse_plan(self, plan):
        pulses = sum(count for _first, count in plan["stim_frames"])
        self.written.append(("pulse plan", len(plan["stim_frames"]), pulses))

    def _hw_start_pulse_plan(self):
        self.written.append(("pulse plan start",))

    def _hw_stop_pulse_plan(self):
        self.written.append(("pulse plan stop",))


class NiBoard(Board):
    """A real NI board through nidaqmx. Not tested on the rig yet.

    Mirrors: the two analog outputs. A single position is written directly; a
    waveform is played by the board's own sample clock and repeated by the
    board (regeneration), so Python does not time anything.
    Laser gate: one digital output line, switched by a direct write. The board
    keeps the last value of every output after a task is closed.
    """

    def __init__(self, hardware=None):
        super().__init__(hardware)
        self._nidaqmx = None
        self._waveform_task = None

    def _channel(self, name):
        return f"{self.hardware['device']}/{self.hardware[name]}"

    def _hw_open(self):
        # Imported here so this module also loads on computers without the NI driver.
        try:
            import nidaqmx
            import nidaqmx.system
        except Exception as error:
            raise RuntimeError(f"The nidaqmx package or the NI-DAQmx driver is missing ({error}).") from error
        self._nidaqmx = nidaqmx
        device = nidaqmx.system.Device(str(self.hardware["device"]))
        # Asking the product type fails with a clear NI message if the device is not there.
        log.info("NI device %s is a %s", self.hardware["device"], device.product_type)

    def _hw_close(self):
        if self._waveform_task is not None:
            self._hw_stop_waveform()

    def _add_galvo_channels(self, task):
        for name in ("galvo_x_channel", "galvo_y_channel"):
            task.ao_channels.add_ao_voltage_chan(
                self._channel(name), min_val=-MAX_GALVO_V, max_val=MAX_GALVO_V
            )

    def _hw_write_point(self, x_v, y_v):
        with self._nidaqmx.Task() as task:
            self._add_galvo_channels(task)
            task.write([x_v, y_v], auto_start=True)

    def _hw_start_waveform(self, x, y, rate_hz):
        from nidaqmx.constants import AcquisitionType

        task = self._nidaqmx.Task()
        try:
            self._add_galvo_channels(task)
            task.timing.cfg_samp_clk_timing(
                rate_hz, sample_mode=AcquisitionType.CONTINUOUS, samps_per_chan=len(x)
            )
            task.write(np.vstack([x, y]), auto_start=False)
            task.start()
        except Exception:
            task.close()
            raise
        self._waveform_task = task

    def _hw_stop_waveform(self):
        task, self._waveform_task = self._waveform_task, None
        if task is not None:
            try:
                task.stop()
            finally:
                task.close()

    def _hw_laser_gate(self, on):
        if not self.has_laser_gate():
            return  # no gate line: nothing to switch
        with self._nidaqmx.Task() as task:
            task.do_channels.add_do_chan(self._channel("laser_gate_line"))
            task.write(bool(on), auto_start=True)

    def _hw_prepare_pulse_plan(self, plan):
        # To build on the rig (PCIe-6321): a counter sends the camera triggers,
        # and the laser gate on a port0 line is clocked from the same source.
        raise RuntimeError(
            "Timed stimulation on the NI board is not built yet. "
            "Protocols run with the simulated board only."
        )

    def _hw_start_pulse_plan(self):
        pass

    def _hw_stop_pulse_plan(self):
        pass


def emergency_gate_off(hardware):
    """Write the laser gate line low without a Board object.

    For the window, when the acquisition process has died: an NI digital line
    keeps its last value after the process ends. Returns a text saying what
    happened. Never raises.
    """
    values = hardware_values(hardware)
    line = str(values["laser_gate_line"]).strip()
    if values["board"] != "ni" or not line:
        return ""
    try:
        import nidaqmx

        with nidaqmx.Task() as task:
            task.do_channels.add_do_chan(f"{values['device']}/{line}")
            task.write(False, auto_start=True)
        return "Laser gate closed."
    except Exception as error:
        return f"Could not close the laser gate: {error}"


def create_board(hardware=None):
    """Make the board named in the hardware settings ("simulated" or "ni"). Not opened yet."""
    name = hardware_values(hardware)["board"]
    if name == "simulated":
        return SimulatedBoard(hardware)
    if name == "ni":
        return NiBoard(hardware)
    raise ValueError(f"Unknown board '{name}'. Use one of {BOARD_NAMES}.")
