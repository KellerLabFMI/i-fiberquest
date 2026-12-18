"""The stimulation laser (Coherent OBIS LX 473 nm) over its USB cable.

The USB cable is slow and not timed. It is used only between trials: to read
the laser's state, to set the power and to switch the emission on and off.
The light pulses themselves are timed by the gate line of the NI board
(engine/daq.py): the laser is in Digital mode, so with emission on, light comes
out at the set power only while the gate is high.

Three lasers with the same methods:
- NoLaser ("none"): FiberQuest has no USB link; only the gate is switched.
- SimulatedLaser: remembers what it was told, for work away from the rig.
- ObisLaser: a real OBIS through a (virtual) COM port, with pyserial.

Safety rules, enforced here and not in the window:
- Emission is switched off on open, on close and by make_safe().
- On open, a power setting above the maximum of the configuration file is
  lowered to that maximum before anything else.
- No power above the maximum is ever sent. Values are refused, not clipped.
- Emission on is refused if the laser is not in Digital mode, the interlock is
  open, a fault is reported, or the power setting is above the maximum.
- gate_allowed() tells the board whether its gate may be opened. The board
  asks it before every gate opening (Board.gate_check).

A small thread reads the laser once per second and keeps the answers, so
status() never waits for the laser. The thread and the commands share one
lock, so only one command is on the cable at a time. If the laser stops
answering it is shown as not connected, and a new connection is tried every
few seconds (which switches the emission off again).

Use:

    laser = create_laser({"laser": "simulated", "laser_max_power_mw": 5})
    laser.open()
    laser.set_power_mw(2.0)
    laser.set_emission(True)
    laser.close()   # emission off
"""

import logging
import threading
import time

from fiberquest.engine.daq import hardware_values

log = logging.getLogger("fiberquest.laser")

LASER_NAMES = ["none", "simulated", "obis"]
LASER_LABELS = {"none": "No USB link", "simulated": "Simulated laser", "obis": "OBIS"}
# Modes in which light comes out only while the gate is high (OBIS manual 9.5.1):
# DIGITAL is "Digital:Current" in Coherent Connection, DIGSO is "Digital:Power"
# (digital modulation with power feedback).
DIGITAL_MODES = ("DIGITAL", "DIGSO")

# The laser's state is read this often.
READ_EVERY_S = 1.0
# After the link is lost, a new connection is tried this often.
RECONNECT_EVERY_S = 5.0
# A power setting read back from the laser may differ from the one sent by
# rounding. Readbacks within this (in mW) of the maximum count as at the maximum.
READBACK_TOLERANCE_MW = 1e-3


class LaserRefused(RuntimeError):
    """The laser answered a command with an error code. The link itself is fine."""


class Laser:
    """Common part of all lasers: limits, state, safety and the reading thread.

    A real laser writes the methods whose names start with "_hw_".
    """

    name = "none"

    def __init__(self, hardware=None):
        self.hardware = hardware_values(hardware)
        self.max_power_mw = float(self.hardware["laser_max_power_mw"])
        self.connected = False
        self.error = ""  # the last problem, shown in the window
        self.identity = ""
        self.laser_limit_mw = 0.0  # the laser's own highest power
        self.laser_minimum_mw = 0.0  # the laser's own lowest power
        self.mode = ""
        self.auto_start = False
        self.emission_on = False
        self.emission_asked = False  # True from "emission on" until the laser reports it
        self.power_setpoint_mw = 0.0
        self.power_output_mw = 0.0
        self.interlock_ok = False
        self.fault = ""
        # Set when the link breaks or a command fails; the acquisition process
        # then closes the gate (take_new_error). An Event, so that setting it in
        # the reading thread and clearing it in the command loop cannot lose it.
        self._new_error = threading.Event()
        self._lock = threading.RLock()  # one command on the cable at a time
        self._stop_event = threading.Event()
        self._thread = None
        self._last_attempt = 0.0

    # --- open and close -----------------------------------------------------

    def open(self):
        """Connect, switch emission off, bring the power setting under the
        maximum, read the state. Then start the reading thread.

        If the laser cannot be reached, the reason is kept in self.error and a
        RuntimeError is raised; the thread keeps trying to connect.
        """
        try:
            self._connect()
        finally:
            self._start_thread()
        if not self.connected:
            raise RuntimeError(f"Could not connect to the laser: {self.error}")

    def close(self):
        """Emission off, reading thread stopped, port released. Safe to call twice."""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        with self._lock:
            self.make_safe()
            try:
                self._hw_close()
            except Exception:
                log.exception("Could not close the laser port")
            self.connected = False

    def make_safe(self):
        """Emission off. Never raises."""
        with self._lock:
            self.emission_asked = False
            if not self.connected:
                return
            try:
                self._hw_set_emission(False)
                self.emission_on = False
            except Exception as error:
                self._lost(error)

    # --- commands ------------------------------------------------------------

    def set_emission(self, on):
        """Switch the emission on or off. The light still needs the gate."""
        if not on:
            self.make_safe()
            if self.error and not self.connected:
                raise RuntimeError(f"Could not switch the emission off: {self.error}")
            log.info("Laser emission off")
            return
        with self._lock:
            self._need_connected()
            reason = self._emission_problem()
            if reason:
                raise RuntimeError(f"Emission not switched on: {reason}")
            self._guarded(self._hw_set_emission, True)
            self.emission_asked = True
        log.info("Laser emission on asked, power setting %.3f mW", self.power_setpoint_mw)

    def set_power_mw(self, power_mw):
        """Set the laser power in mW. Refused above the maximum; never clipped.

        The acquisition process refuses this while the gate is open (power
        changes only between trials).
        """
        power_mw = float(power_mw)
        if power_mw < 0:
            raise ValueError("The power cannot be negative.")
        if power_mw > self.max_power_mw:
            raise ValueError(
                f"{power_mw:g} mW is above the maximum of {self.max_power_mw:g} mW "
                "(laser_max_power_mw in config/fiberquest.yaml)."
            )
        with self._lock:
            self._need_connected()
            if power_mw > self.laser_limit_mw:
                raise ValueError(f"{power_mw:g} mW is above the laser's own limit of {self.laser_limit_mw:g} mW.")
            if power_mw < self.laser_minimum_mw:
                raise ValueError(f"{power_mw:g} mW is below the laser's own minimum of {self.laser_minimum_mw:g} mW.")
            self._guarded(self._hw_set_power_mw, power_mw)
            self.power_setpoint_mw = self._guarded(self._hw_power_setpoint_mw)
        log.info("Laser power set to %.3f mW", self.power_setpoint_mw)

    def gate_allowed(self):
        """Why the gate must stay closed, or "" if it may open.

        Reads only the kept values, so it never waits for the laser.
        """
        if not self.connected:
            return f"The laser is not connected over USB ({self.error or 'no link'})."
        return self._emission_problem()

    def take_new_error(self):
        """True once after the link broke or a command failed."""
        if self._new_error.is_set():
            self._new_error.clear()
            return True
        return False

    # --- state ---------------------------------------------------------------

    def label(self):
        return LASER_LABELS.get(self.name, self.name)

    def status(self):
        """The last values read. Never waits for the laser."""
        return {
            "laser": self.name,
            "label": self.label(),
            "connected": self.connected,
            "error": self.error,
            "identity": self.identity,
            "mode": self.mode,
            "mode_ok": self._mode_ok(),
            "auto_start": self.auto_start,
            "emission_on": self.emission_on,
            "starting": self.emission_asked and not self.emission_on,
            "power_setpoint_mw": self.power_setpoint_mw,
            "power_output_mw": self.power_output_mw,
            "max_power_mw": min(self.max_power_mw, self.laser_limit_mw) if self.connected else self.max_power_mw,
            "min_power_mw": self.laser_minimum_mw if self.connected else 0.0,
            "interlock_ok": self.interlock_ok,
            "fault": self.fault,
            "gate_problem": self.gate_allowed() if self.connected else "",
        }

    # --- helpers -------------------------------------------------------------

    def _mode_ok(self):
        return self.mode.upper() in DIGITAL_MODES

    def _emission_problem(self):
        if not self._mode_ok():
            return f"the laser is in {self.mode or 'an unknown'} mode, not Digital (change it in OBIS Connection)."
        if not self.interlock_ok:
            return "the interlock is open."
        if self.fault:
            return f"the laser reports a fault ({self.fault})."
        if self.power_setpoint_mw > self.max_power_mw + READBACK_TOLERANCE_MW:
            return f"the power setting {self.power_setpoint_mw:g} mW is above the maximum of {self.max_power_mw:g} mW."
        return ""

    def _need_connected(self):
        if not self.connected:
            reason = f" ({self.error})" if self.error else ""
            raise RuntimeError(f"The laser is not connected{reason}.")

    def _guarded(self, function, *arguments):
        """Run one laser command. If the laser refuses it, report that. If it
        fails in any other way: mark the link as lost, then report it."""
        try:
            return function(*arguments)
        except LaserRefused:
            raise
        except Exception as error:
            self._lost(error)
            raise RuntimeError(f"Laser error: {error}. The gate will be closed.") from error

    def _lost(self, error):
        """The laser did not answer as expected. Its state is unknown from now on."""
        log.error("Laser error: %s", error)
        self.error = str(error)
        self.connected = False
        self.emission_asked = False
        self._new_error.set()
        try:
            self._hw_close()
        except Exception:
            pass

    def _connect(self):
        """Open the port and make the laser safe. Leaves self.connected True on success."""
        with self._lock:
            self._last_attempt = time.monotonic()
            try:
                self.identity = self._hw_open()
                self._hw_set_emission(False)
                self.emission_on = False
                self.emission_asked = False
                self.laser_limit_mw = self._hw_max_power_mw()
                self.laser_minimum_mw = self._hw_min_power_mw()
                self.power_setpoint_mw = self._hw_power_setpoint_mw()
                if self.power_setpoint_mw > self.max_power_mw + READBACK_TOLERANCE_MW:
                    target = min(self.max_power_mw, self.laser_limit_mw)
                    log.warning(
                        "Laser power setting was %.3f mW, above the maximum; set to %.3f mW",
                        self.power_setpoint_mw, target,
                    )
                    self._hw_set_power_mw(target)
                    self.power_setpoint_mw = self._hw_power_setpoint_mw()
                self.mode = self._hw_mode()
                self.auto_start = self._hw_auto_start()
                self._read_state()
            except Exception as error:
                self.connected = False
                self.error = str(error)
                log.warning("Could not connect to the laser: %s", error)
                try:
                    self._hw_close()
                except Exception:
                    pass
                return
            self.connected = True
            self.error = ""
        log.info("Laser connected: %s, mode %s, power setting %.3f mW",
                 self.identity, self.mode, self.power_setpoint_mw)
        if self.auto_start:
            log.warning("The laser has auto-start ON: it emits at power-up without FiberQuest")

    def _read_state(self):
        self.emission_on = self._hw_emission()
        if self.emission_on:
            self.emission_asked = False
        self.power_setpoint_mw = self._hw_power_setpoint_mw()
        self.power_output_mw = self._hw_power_output_mw()
        self.interlock_ok = self._hw_interlock_ok()
        self.fault = self._hw_fault()

    def _start_thread(self):
        if self._thread is not None or self.name == "none":
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._read_loop, name="laser", daemon=True)
        self._thread.start()

    def _read_loop(self):
        while not self._stop_event.wait(READ_EVERY_S):
            with self._lock:
                if self.connected:
                    try:
                        self._read_state()
                    except Exception as error:
                        self._lost(error)
                elif time.monotonic() - self._last_attempt >= RECONNECT_EVERY_S:
                    self._connect()

    # --- to be written by each laser ----------------------------------------

    def _hw_open(self):
        """Open the link and return the identity text."""
        raise NotImplementedError

    def _hw_close(self):
        raise NotImplementedError

    def _hw_set_emission(self, on):
        raise NotImplementedError

    def _hw_emission(self):
        raise NotImplementedError

    def _hw_set_power_mw(self, power_mw):
        raise NotImplementedError

    def _hw_power_setpoint_mw(self):
        raise NotImplementedError

    def _hw_power_output_mw(self):
        raise NotImplementedError

    def _hw_max_power_mw(self):
        raise NotImplementedError

    def _hw_min_power_mw(self):
        raise NotImplementedError

    def _hw_mode(self):
        raise NotImplementedError

    def _hw_auto_start(self):
        raise NotImplementedError

    def _hw_interlock_ok(self):
        raise NotImplementedError

    def _hw_fault(self):
        """Fault text, "" if none."""
        raise NotImplementedError


class NoLaser(Laser):
    """No USB link to the laser: only the gate is switched. The gate is always allowed."""

    name = "none"

    def open(self):
        self.error = ""

    def close(self):
        pass

    def make_safe(self):
        pass

    def set_emission(self, on):
        if on:
            raise RuntimeError("FiberQuest has no USB link to the laser (Hardware group: OBIS).")

    def set_power_mw(self, power_mw):
        raise RuntimeError("FiberQuest has no USB link to the laser (Hardware group: OBIS).")

    def gate_allowed(self):
        return ""


class SimulatedLaser(Laser):
    """A laser that only remembers. `sent` lists the commands that would have been sent."""

    name = "simulated"

    def __init__(self, hardware=None):
        super().__init__(hardware)
        self.sent = []
        self.sim_emission = False
        self.sim_power_mw = 0.0
        self.sim_limit_mw = 100.0
        self.sim_mode = "DIGITAL"
        self.sim_interlock_ok = True
        self.sim_fault = ""
        self.sim_broken = False  # True: every command fails, as if the cable was pulled

    def _check(self):
        if self.sim_broken:
            raise TimeoutError("The simulated laser does not answer.")

    def _hw_open(self):
        self._check()
        return "Simulated OBIS 473nm LX"

    def _hw_close(self):
        pass

    def _hw_set_emission(self, on):
        self._check()
        self.sent.append(("emission", bool(on)))
        self.sim_emission = bool(on)

    def _hw_emission(self):
        self._check()
        return self.sim_emission

    def _hw_set_power_mw(self, power_mw):
        self._check()
        self.sent.append(("power", power_mw))
        self.sim_power_mw = power_mw

    def _hw_power_setpoint_mw(self):
        self._check()
        return self.sim_power_mw

    def _hw_power_output_mw(self):
        self._check()
        return 0.0  # light only while the gate is open; the simulation has no gate

    def _hw_max_power_mw(self):
        self._check()
        return self.sim_limit_mw

    def _hw_min_power_mw(self):
        self._check()
        return 0.0

    def _hw_mode(self):
        self._check()
        return self.sim_mode

    def _hw_auto_start(self):
        self._check()
        return False

    def _hw_interlock_ok(self):
        self._check()
        return self.sim_interlock_ok

    def _hw_fault(self):
        self._check()
        return self.sim_fault


class ObisLaser(Laser):
    """A real OBIS through its USB cable (a virtual COM port), with pyserial.

    Every command is one line of text. The laser answers a query with a line
    holding the value and then a line "OK"; other commands with "OK" only;
    a refused command with "ERR-<number>". Powers are in watts.

    Checked against the OBIS LX/LS Operator's Manual (chapter 9). Not yet seen
    on the rig: what SYST:LOCK? answers on a laser without OBIS Remote (FiberQuest
    reads ON as "interlock closed") and which mode name the laser reports.
    `python -m fiberquest.engine.obis_check COM5` prints the raw answers.
    """

    name = "obis"

    # All command strings in one place, so a correction is a one-line change.
    COMMANDS = {
        "handshake_on": "SYST:COMM:HAND ON",
        "identity": "*IDN?",
        "emission": "SOUR:AM:STAT?",
        "emission_on": "SOUR:AM:STAT ON",
        "emission_off": "SOUR:AM:STAT OFF",
        "set_power": "SOUR:POW:LEV:IMM:AMPL {watts:.6f}",
        "power_setpoint": "SOUR:POW:LEV:IMM:AMPL?",
        "power_output": "SOUR:POW:LEV?",
        "power_max": "SOUR:POW:LIM:HIGH?",
        "power_min": "SOUR:POW:LIM:LOW?",
        "mode": "SOUR:AM:SOUR?",
        "auto_start": "SYST:AUT?",
        "interlock": "SYST:LOCK?",
        "fault": "SYST:FAUL?",
    }
    BAUD_RATE = 115200  # not used by the USB link, but needed by the serial port
    TIMEOUT_S = 0.5  # for one line of answer

    def __init__(self, hardware=None):
        super().__init__(hardware)
        self._port = None

    def _hw_open(self):
        port_name = str(self.hardware["laser_port"]).strip()
        if not port_name:
            raise ValueError("No COM port is set for the laser (Settings > Opto laser).")
        try:
            import serial
        except Exception as error:
            raise RuntimeError(f"The pyserial package is missing ({error}).") from error
        try:
            self._port = serial.Serial(
                port_name, self.BAUD_RATE, timeout=self.TIMEOUT_S, write_timeout=self.TIMEOUT_S
            )
        except serial.SerialException as error:
            raise RuntimeError(
                f"Could not open {port_name} ({error}). Is OBIS Connection or another program using it?"
            ) from error
        self._port.reset_input_buffer()
        # First only ask who it is: never send a command that changes something
        # to a device that is not an OBIS. Handshake may be off, so do not wait for OK.
        self._write(self.COMMANDS["identity"])
        identity = ""
        while True:
            raw = self._port.readline()
            line = raw.decode("ascii", errors="replace").strip()
            if not raw or line.upper() == "OK":
                break
            if line and line != ">" and not identity:
                identity = line
        if "OBIS" not in identity.upper():
            raise RuntimeError(f"The device on {port_name} is not an OBIS (it says '{identity or 'nothing'}').")
        # Handshake on: every command is answered with OK or ERR. If it was off,
        # this command itself gets no answer, so its answer is not waited for.
        self._write(self.COMMANDS["handshake_on"])
        time.sleep(0.2)
        self._port.reset_input_buffer()
        return identity

    def _hw_close(self):
        port, self._port = self._port, None
        if port is not None:
            port.close()

    def _write(self, text):
        self._port.write((text + "\r\n").encode("ascii"))

    def _send(self, text):
        """Send one command and return the lines before "OK". Raises on ERR or no answer."""
        if self._port is None:
            raise RuntimeError("The laser port is not open.")
        self._write(text)
        lines = []
        while True:
            raw = self._port.readline()
            if not raw:
                raise TimeoutError(f"The laser did not answer '{text}'.")
            line = raw.decode("ascii", errors="replace").strip()
            if not line or line == ">":
                continue  # empty, or the command prompt (if it is switched on)
            if line.upper() == "OK":
                return lines
            if line.upper().startswith("ERR"):
                raise LaserRefused(f"The laser refused '{text}' ({line}).")
            lines.append(line)

    def _query(self, name):
        lines = self._send(self.COMMANDS[name])
        if not lines:
            raise RuntimeError(f"The laser gave no value for '{self.COMMANDS[name]}'.")
        return lines[-1]

    def _query_mw(self, name):
        return float(self._query(name)) * 1000.0

    def _query_on(self, name):
        return self._query(name).upper() == "ON"

    def _hw_set_emission(self, on):
        self._send(self.COMMANDS["emission_on" if on else "emission_off"])

    def _hw_emission(self):
        return self._query_on("emission")

    def _hw_set_power_mw(self, power_mw):
        self._send(self.COMMANDS["set_power"].format(watts=power_mw / 1000.0))

    def _hw_power_setpoint_mw(self):
        return self._query_mw("power_setpoint")

    def _hw_power_output_mw(self):
        return self._query_mw("power_output")

    def _hw_max_power_mw(self):
        return self._query_mw("power_max")

    def _hw_min_power_mw(self):
        return self._query_mw("power_min")

    def _hw_mode(self):
        return self._query("mode")

    def _hw_auto_start(self):
        return self._query_on("auto_start")

    def _hw_interlock_ok(self):
        return self._query_on("interlock")

    def _hw_fault(self):
        # An uppercase hexadecimal word, for example 00000003 (manual 9.3.2.1.6).
        text = self._query("fault")
        try:
            code = int(text, 16)
        except ValueError:
            return text  # not a number: shown as it is, and counts as a fault
        return "" if code == 0 else f"code {text}"


def create_laser(hardware=None):
    """Make the laser named in the hardware settings. Not opened yet."""
    name = hardware_values(hardware)["laser"]
    if name == "none":
        return NoLaser(hardware)
    if name == "simulated":
        return SimulatedLaser(hardware)
    if name == "obis":
        return ObisLaser(hardware)
    raise ValueError(f"Unknown laser '{name}'. Use one of {LASER_NAMES}.")


def emergency_off(hardware):
    """Switch the OBIS emission off without the acquisition process.

    For the window, when the acquisition process has died: Windows has then
    released the COM port. Returns a text saying what happened. Never raises.
    """
    values = hardware_values(hardware)
    if values["laser"] != "obis":
        return ""
    laser = ObisLaser(values)
    try:
        laser._hw_open()
        laser._hw_set_emission(False)
        return "Laser emission switched off over USB."
    except Exception as error:
        return f"Could not switch the laser emission off over USB: {error}"
    finally:
        try:
            laser._hw_close()
        except Exception:
            pass
