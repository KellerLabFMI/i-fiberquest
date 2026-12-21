"""Runs the camera and the file writing in their own process.

Why: the raw data come first. Reading frames from the camera and writing them
to disk must not slow down because a window is busy drawing. Threads of one
Python process share one interpreter lock, so a busy display can hold up an
acquisition thread. A separate process has its own interpreter and, here, a
higher priority, so the display can lag, hang or crash without costing a frame.

    window process                        acquisition process
    --------------                        -------------------
    EngineProcess                         camera (real object)
      .camera    (RemoteCamera)   <---->  Recorder (real object)
      .recorder  (RemoteRecorder)  local    acquisition thread + writer thread
      .board     (RemoteBoard)   connection board (galvo mirrors, laser gate)
      .laser     (RemoteLaser)               laser over USB (power, emission)

The window sends short commands over a local connection and gets answers back.
The remote objects have the same methods as Camera and Recorder, so the window
code does not care where the work is done.

If the window disappears while a recording is running, the acquisition process
first closes the laser gate, switches the emission off and parks the mirrors, then
goes on to the end of the recording. It starts a small "rescue window" (a
program named by the window when it started the engine) that shows the progress
and has a Stop button. Without a rescue window program, or when nothing is
being recorded, the acquisition process just closes everything and ends.

A script that does not need a display can still use Camera and Recorder
directly, without this module.

Use:

    engine = EngineProcess("simulated", config)
    engine.recorder.start_preview()
    frame = engine.recorder.latest_frame()
    engine.close()
"""

import ctypes
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
from multiprocessing.connection import Client, Listener

from fiberquest.engine.calibration import FiberScan
from fiberquest.engine.camera import create_camera
from fiberquest.engine.daq import create_board, emergency_gate_off
from fiberquest.engine.experiment import ProtocolRun
from fiberquest.engine.laser import create_laser, emergency_off
from fiberquest.engine.log import start_log_file
from fiberquest.engine.recording import Recorder, free_disk_gb

# How long the window waits for an answer before it reports a problem.
ANSWER_TIMEOUT_S = 30.0
# How long the acquisition process waits for a rescue window to appear.
RESCUE_WINDOW_TIMEOUT_S = 30.0
# If the rescue window itself disappears, it is started again, at most this often.
MAX_RESCUE_WINDOWS = 5
# The connection is protected by a random key, handed over in this environment variable.
KEY_VARIABLE = "FIBERQUEST_ENGINE_KEY"


# --- the window side -----------------------------------------------------------


class EngineLink:
    """One connection to the acquisition process: send a command, get the answer."""

    def __init__(self, port, key):
        self._connection = Client(("127.0.0.1", port), authkey=key)
        self._lock = threading.Lock()  # one command at a time
        self._closed = False

    def call(self, target_name, attribute_name, *arguments, **keyword_arguments):
        """Run a method (or read an attribute) of the real camera or recorder."""
        with self._lock:
            if self._closed:
                raise RuntimeError("The acquisition process is closed.")
            try:
                self._connection.send((target_name, attribute_name, arguments, keyword_arguments))
                if not self._connection.poll(ANSWER_TIMEOUT_S):
                    raise RuntimeError("The acquisition process does not answer.")
                kind, value = self._connection.recv()
            except (EOFError, OSError, ValueError):
                raise RuntimeError("The acquisition process stopped unexpectedly.") from None
        if kind == "error":
            raise value
        return value

    def close(self, end_process=True):
        """Close the connection. end_process: also tell the acquisition process to end."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                if end_process:
                    self._connection.send(None)
                self._connection.close()
            except (OSError, ValueError):
                pass


class EngineProcess:
    """Starts the acquisition process and holds the remote camera and recorder."""

    def __init__(self, camera_name, config, rescue_window_module=None):
        """Raises the camera's own error (for example RuntimeError) if it cannot be opened.

        rescue_window_module: name of a Python module the acquisition process runs
        (python -m <module> <port>) to show a small window if this process
        disappears during a recording. None: no such window; the recording is
        then stopped and closed when this process disappears.
        """
        key = secrets.token_bytes(16)
        environment = dict(os.environ)
        environment[KEY_VARIABLE] = key.hex()
        self._process = subprocess.Popen(
            [sys.executable, "-m", "fiberquest.engine.engine_process"],
            stdout=subprocess.PIPE,
            env=environment,
        )
        # The acquisition process prints the port it listens on as its first line.
        first_line = self._process.stdout.readline().strip()
        if not first_line:
            raise RuntimeError("The acquisition process could not be started.")
        self._link = EngineLink(int(first_line), key)
        try:
            self._link.call("engine", "init", camera_name, config, rescue_window_module)
        except Exception:
            self.close()
            raise

        self.camera = RemoteCamera(self._link)
        self.recorder = RemoteRecorder(self._link, config)
        self.board = RemoteBoard(self._link)
        self.laser = RemoteLaser(self._link)
        self.fiber_scan = RemoteFiberScan(self._link)
        self.protocol_run = RemoteProtocolRun(self._link, config)

    def is_alive(self):
        return self._process.poll() is None

    def close(self):
        """Stop acquisition, close files and camera, end the process. Safe to call twice."""
        self._link.close()
        try:
            self._process.wait(timeout=ANSWER_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            self._process.kill()
        self._process.stdout.close()


class RemoteCamera:
    """Same methods as Camera; the real camera lives in the acquisition process."""

    def __init__(self, link):
        self._link = link

    @property
    def model(self):
        return self._link.call("camera", "model")

    @property
    def max_value(self):
        return self._link.call("camera", "max_value")

    def list_settings(self):
        return self._link.call("camera", "list_settings")

    def get_setting(self, name):
        return self._link.call("camera", "get_setting", name)

    def set_setting(self, name, value):
        return self._link.call("camera", "set_setting", name, value)


class RemoteRecorder:
    """Same methods as Recorder; the real recorder lives in the acquisition process."""

    def __init__(self, link, config=None):
        self._link = link
        self.config = config  # the window may change this object; it is sent at each start
        self._frame = None
        self._frame_id = 0

    def set_rois(self, rois):
        return self._link.call("recorder", "set_rois", list(rois))

    def start_preview(self):
        return self._link.call("recorder", "start_preview")

    def start_recording(
        self, rois, trigger_mode="internal", n_frames=None, fiber_set="", config_sections=None,
        fps=None,
    ):
        self._link.call("recorder", "set_config", self.config)
        return self._link.call(
            "recorder",
            "start_recording",
            list(rois),
            trigger_mode=trigger_mode,
            n_frames=n_frames,
            fiber_set=fiber_set,
            config_sections=config_sections,
            fps=fps,
        )

    def stop(self):
        return self._link.call("recorder", "stop")

    def latest_frame(self):
        """Newest frame or None. The same array object is returned until a newer one exists."""
        answer = self._link.call("recorder", "latest_frame_if_newer", self._frame_id)
        if answer is not None:
            self._frame_id, self._frame = answer
        return self._frame

    def new_trace_samples(self):
        return self._link.call("recorder", "new_trace_samples")

    def new_stim_events(self):
        return self._link.call("recorder", "new_stim_events")

    def status(self):
        status = self._link.call("recorder", "status")
        if self.config is not None:
            # The save folder may have been changed in the window since the last start.
            status["disk_free_gb"] = free_disk_gb(self.config.save_folder)
        return status


class RemoteBoard:
    """Same methods as Board (engine/daq.py); the real board lives in the acquisition process."""

    def __init__(self, link):
        self._link = link

    def configure(self, hardware):
        """Close the board and open it again with these hardware settings."""
        return self._link.call("engine", "configure_board", dict(hardware))

    def go_to(self, x_v, y_v):
        return self._link.call("board", "go_to", x_v, y_v)

    def park(self):
        return self._link.call("board", "park")

    def start_waveform(self, kind, **parameters):
        return self._link.call("board", "start_waveform", kind, **parameters)

    def stop_waveform(self):
        return self._link.call("board", "stop_waveform")

    def waveform_path(self):
        return self._link.call("board", "waveform_path")

    def set_laser(self, on):
        return self._link.call("board", "set_laser", bool(on))

    def make_safe(self):
        return self._link.call("board", "make_safe")

    def status(self):
        return self._link.call("board", "status")


class RemoteLaser:
    """Same methods as Laser (engine/laser.py); the real laser lives in the acquisition process."""

    def __init__(self, link):
        self._link = link

    def configure(self, hardware):
        """Close the laser (emission off) and connect again with these hardware settings."""
        return self._link.call("engine", "configure_laser", dict(hardware))

    def set_emission(self, on):
        return self._link.call("laser", "set_emission", bool(on))

    def set_power_mw(self, power_mw):
        return self._link.call("laser", "set_power_mw", float(power_mw))

    def make_safe(self):
        return self._link.call("laser", "make_safe")

    def status(self):
        return self._link.call("laser", "status")


def emergency_laser_off(hardware):
    """Close the gate and switch the emission off without the acquisition process.

    For the window, when the acquisition process has died. Returns a text
    saying what was done. Never raises.
    """
    notes = [emergency_gate_off(hardware), emergency_off(hardware)]
    return " ".join(note for note in notes if note)


class RemoteFiberScan:
    """Same methods as FiberScan (engine/calibration.py); it runs in the acquisition process."""

    def __init__(self, link):
        self._link = link

    def start(self):
        return self._link.call("fiber_scan", "start")

    def stop(self):
        return self._link.call("fiber_scan", "stop")

    def status(self):
        return self._link.call("fiber_scan", "status")


class RemoteProtocolRun:
    """Same methods as ProtocolRun (engine/experiment.py); it runs in the acquisition process."""

    def __init__(self, link, config=None):
        self._link = link
        self.config = config

    def start(self, protocol_values, rois, recipe_values=None, fiber_set="", config_sections=None,
              seed=None):
        self._link.call("recorder", "set_config", self.config)
        return self._link.call(
            "protocol_run", "start", protocol_values, list(rois), recipe_values=recipe_values,
            fiber_set=fiber_set, config_sections=config_sections, seed=seed,
        )

    def stop(self):
        return self._link.call("protocol_run", "stop")

    def status(self):
        return self._link.call("protocol_run", "status")


# Board and laser commands that are still allowed while a fiber scan runs.
COMMANDS_DURING_SCAN = {"board": ("status", "waveform_path"), "laser": ("status",)}


# --- the acquisition process -----------------------------------------------------


def _raise_priority():
    """Give this process a higher priority than normal programs (Windows only)."""
    if sys.platform != "win32":
        return
    HIGH_PRIORITY_CLASS = 0x00000080
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), HIGH_PRIORITY_CLASS)
    except Exception:
        pass  # normal priority still works


def _send_answer(connection, kind, value):
    try:
        connection.send((kind, value))
    except (OSError, ValueError):
        pass  # the other side is gone; the command loop will notice
    except Exception as error:
        # For example an error object that cannot be sent. Send its text instead.
        connection.send(("error", RuntimeError(f"{value!r} ({error})")))


def _accept(listener, timeout_s):
    """Wait for a program to connect. Returns the connection, or None after the timeout."""
    result = queue.Queue()

    def wait_for_connection():
        try:
            result.put(listener.accept())
        except Exception:
            result.put(None)

    threading.Thread(target=wait_for_connection, daemon=True).start()
    try:
        return result.get(timeout=timeout_s)
    except queue.Empty:
        return None


def _open_rescue_window(listener, rescue_window_module, key):
    """Start the rescue window program and wait until it has connected."""
    environment = dict(os.environ)
    environment[KEY_VARIABLE] = key.hex()
    try:
        subprocess.Popen(
            [sys.executable, "-m", rescue_window_module, str(listener.address[1])],
            env=environment,
            stdout=subprocess.DEVNULL,
        )
    except OSError:
        return None
    return _accept(listener, RESCUE_WINDOW_TIMEOUT_S)


def main():
    """Main function of the acquisition process: obey commands until told to end."""
    key = bytes.fromhex(os.environ[KEY_VARIABLE])
    _raise_priority()
    listener = Listener(("127.0.0.1", 0), authkey=key)
    print(listener.address[1], flush=True)  # tells the window where to connect
    connection = _accept(listener, ANSWER_TIMEOUT_S)
    if connection is None:
        return

    # The first command creates the camera and the recorder.
    log = start_log_file()
    try:
        _target, _name, arguments, _keywords = connection.recv()
        camera_name, config, rescue_window_module = arguments
        log.info("Acquisition process started for camera '%s'", camera_name)
        camera = create_camera(camera_name)
        camera.open()
        recorder = Recorder(camera, config)
    except Exception as error:
        log.exception("Could not open the camera")
        _send_answer(connection, "error", error)
        return
    _send_answer(connection, "ok", None)

    # The board (mirrors, laser gate). A board that cannot be opened must not stop
    # the camera: its error is kept and shown in the window.
    board = create_board(config.hardware)
    try:
        board.open()
    except Exception:
        pass  # already logged; board.error says why
    # The laser over USB. Same rule: if it cannot be reached, the reason is shown.
    laser = create_laser(config.hardware)
    try:
        laser.open()
    except Exception:
        pass  # already logged; laser.error says why
    board.gate_check = laser.gate_allowed  # the gate opens only if the laser is fine
    targets = {"camera": camera, "recorder": recorder, "board": board, "laser": laser}

    # The simulated camera shows the fibers glow where the laser points.
    if hasattr(camera, "laser_spot"):
        def laser_spot():
            board = targets["board"]
            return (*board.position(), board.laser_on or board.laser_assumed_on)

        camera.laser_spot = laser_spot

    fiber_scan = FiberScan(lambda: targets["board"], recorder, camera)
    targets["fiber_scan"] = fiber_scan

    def fiber_volts():
        """{fiber number: (x_v, y_v)} of the fibers the last fiber scan found."""
        result = fiber_scan.result()
        if result is None:
            return {}
        return {
            fiber["number"]: (fiber["x_v"], fiber["y_v"])
            for fiber in result["fibers"]
            if fiber["found"]
        }

    protocol_run = ProtocolRun(
        lambda: targets["board"], lambda: targets["laser"], recorder, camera, fiber_volts
    )
    targets["protocol_run"] = protocol_run

    def make_board_safe():
        """Stop a fiber scan, then laser gate off and mirrors parked.

        This is what Stop and the end of Live or of an experiment do: the
        emission stays on, so the next trial does not wait for the laser to start.
        """
        try:
            fiber_scan.stop()
            protocol_run.stop()
        finally:
            targets["board"].make_safe()

    def make_safe():
        """As make_board_safe, and then emission off over USB.

        For close, errors and the window disappearing. The gate goes first: it
        is the fastest way to stop the light.
        """
        try:
            make_board_safe()
        finally:
            targets["laser"].make_safe()

    def configure_board(hardware):
        """Close the board and open the one described by these settings."""
        fiber_scan.stop()
        targets["board"].close()
        targets["board"] = create_board(hardware)
        targets["board"].gate_check = targets["laser"].gate_allowed
        targets["board"].open()

    def configure_laser(hardware):
        """Close the gate, close the laser (emission off) and connect the one described by these settings."""
        make_safe()
        targets["laser"].close()
        targets["laser"] = create_laser(hardware)
        targets["board"].gate_check = targets["laser"].gate_allowed
        targets["laser"].open()

    def set_laser_power(power_mw):
        """Laser power changes only between trials: never while the gate is open."""
        if targets["board"].laser_on:
            raise RuntimeError("Close the laser gate before changing the power.")
        return targets["laser"].set_power_mw(power_mw)

    targets["engine"] = type(
        "EngineCommands",
        (),
        {
            "configure_board": staticmethod(configure_board),
            "configure_laser": staticmethod(configure_laser),
        },
    )
    rescue_windows_started = 0
    try:
        while True:
            try:
                command = connection.recv()
            except (EOFError, OSError):
                # The window is gone. Nobody can see or stop the laser now.
                make_safe()
                if not (rescue_window_module and recorder.status()["recording"]):
                    break  # nothing is being recorded: close everything and end
                # A recording is running: it goes on to its end. Show a small
                # window with the progress and a Stop button.
                connection = None
                if rescue_windows_started < MAX_RESCUE_WINDOWS:
                    rescue_windows_started += 1
                    connection = _open_rescue_window(listener, rescue_window_module, key)
                if connection is None:
                    # No window could be shown. Finish the recording anyway.
                    while recorder.status()["recording"]:
                        time.sleep(0.5)
                    break
                continue
            if command is None:
                break  # normal end
            target_name, attribute_name, arguments, keyword_arguments = command
            try:
                if target_name == "board" and attribute_name == "make_safe":
                    attribute = make_board_safe
                elif target_name == "laser" and attribute_name == "make_safe":
                    attribute = make_safe
                elif (
                    target_name in COMMANDS_DURING_SCAN
                    and fiber_scan.is_running()
                    and attribute_name not in COMMANDS_DURING_SCAN[target_name]
                ):
                    raise RuntimeError("A fiber scan is running. Stop it first.")
                elif (
                    target_name in COMMANDS_DURING_SCAN
                    and protocol_run.is_running()
                    and attribute_name not in COMMANDS_DURING_SCAN[target_name]
                ):
                    raise RuntimeError("A protocol is running. Stop the experiment first.")
                elif target_name == "laser" and attribute_name == "set_power_mw":
                    attribute = set_laser_power
                else:
                    attribute = getattr(targets[target_name], attribute_name)
                if callable(attribute):
                    result = attribute(*arguments, **keyword_arguments)
                else:
                    result = attribute
            except Exception as error:
                log.exception("Command %s.%s failed", target_name, attribute_name)
                _send_answer(connection, "error", error)
            else:
                _send_answer(connection, "ok", result)
            finally:
                # The laser link broke or a laser command failed: its state is
                # unknown, so close the gate (and try emission off).
                if targets["laser"].take_new_error():
                    make_safe()
    finally:
        try:
            fiber_scan.stop()
            protocol_run.stop()
        finally:
            try:
                targets["board"].close()  # laser gate off, mirrors parked
            finally:
                try:
                    targets["laser"].close()  # emission off
                finally:
                    recorder.close()  # stops acquisition, closes the files and the camera
                    listener.close()


if __name__ == "__main__":
    main()
