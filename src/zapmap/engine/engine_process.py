"""Runs the camera and the file writing in their own process.

Why: the raw data come first. Reading frames from the camera and writing them
to disk must not slow down because a window is busy drawing. Threads of one
Python process share one interpreter lock, so a busy display can hold up an
acquisition thread. A separate process has its own interpreter and, here, a
higher priority, so the display can lag or even hang without costing a frame.

    window process                        acquisition process
    --------------                        -------------------
    EngineProcess                         camera (real object)
      .camera    (RemoteCamera)   <---->  Recorder (real object)
      .recorder  (RemoteRecorder)   pipe    acquisition thread + writer thread

The window sends short commands through a pipe and gets answers back. The
remote objects have the same methods as Camera and Recorder, so the window
code does not care where the work is done.

A script that does not need a display can still use Camera and Recorder
directly, without this module.

Use:

    engine = EngineProcess("simulated", config)
    engine.recorder.start_preview()
    frame = engine.recorder.latest_frame()
    engine.close()
"""

import ctypes
import multiprocessing
import sys
import threading

from zapmap.engine.camera import create_camera
from zapmap.engine.recording import Recorder, free_disk_gb

# How long the window waits for an answer before it reports a problem.
ANSWER_TIMEOUT_S = 30.0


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
    except Exception as error:
        # For example an error object that cannot be sent. Send its text instead.
        connection.send(("error", RuntimeError(f"{value!r} ({error})")))


def _acquisition_process(connection, camera_name, config):
    """Main function of the acquisition process: obey commands until told to end."""
    _raise_priority()
    try:
        camera = create_camera(camera_name)
        camera.open()
        recorder = Recorder(camera, config)
    except Exception as error:
        _send_answer(connection, "error", error)
        return
    _send_answer(connection, "ok", None)

    targets = {"camera": camera, "recorder": recorder}
    try:
        while True:
            try:
                command = connection.recv()
            except (EOFError, OSError):
                break  # the window is gone: stop cleanly so the files stay valid
            if command is None:
                break  # normal end
            target_name, attribute_name, arguments, keyword_arguments = command
            try:
                attribute = getattr(targets[target_name], attribute_name)
                if callable(attribute):
                    result = attribute(*arguments, **keyword_arguments)
                else:
                    result = attribute
            except Exception as error:
                _send_answer(connection, "error", error)
            else:
                _send_answer(connection, "ok", result)
    finally:
        recorder.close()  # stops acquisition, closes the files and the camera


class EngineProcess:
    """Starts the acquisition process and holds the remote camera and recorder."""

    def __init__(self, camera_name, config):
        """Raises the camera's own error (for example RuntimeError) if it cannot be opened."""
        # "spawn" starts a fresh Python, the same way on Windows and Linux.
        context = multiprocessing.get_context("spawn")
        self._connection, child_connection = context.Pipe()
        self._process = context.Process(
            target=_acquisition_process,
            args=(child_connection, camera_name, config),
            name="zapmap-acquisition",
            daemon=True,
        )
        self._process.start()
        child_connection.close()  # this end now belongs to the other process
        self._lock = threading.Lock()  # one command at a time
        self._closed = False
        try:
            self._read_answer()
        except Exception:
            self._process.join(timeout=5)
            self._closed = True
            raise

        self.camera = RemoteCamera(self)
        self.recorder = RemoteRecorder(self, config)

    def _read_answer(self):
        if not self._connection.poll(ANSWER_TIMEOUT_S):
            raise RuntimeError("The acquisition process does not answer.")
        try:
            kind, value = self._connection.recv()
        except (EOFError, OSError):
            raise RuntimeError("The acquisition process stopped unexpectedly.") from None
        if kind == "error":
            raise value
        return value

    def call(self, target_name, attribute_name, *arguments, **keyword_arguments):
        """Run a method (or read an attribute) of the real camera or recorder."""
        with self._lock:
            if self._closed:
                raise RuntimeError("The acquisition process is closed.")
            try:
                self._connection.send((target_name, attribute_name, arguments, keyword_arguments))
            except (OSError, ValueError):
                raise RuntimeError("The acquisition process stopped unexpectedly.") from None
            return self._read_answer()

    def is_alive(self):
        return self._process.is_alive()

    def close(self):
        """Stop acquisition, close files and camera, end the process. Safe to call twice."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._connection.send(None)
            except (OSError, ValueError):
                pass
        self._process.join(timeout=ANSWER_TIMEOUT_S)
        if self._process.is_alive():
            self._process.terminate()
        self._connection.close()


class RemoteCamera:
    """Same methods as Camera; the real camera lives in the acquisition process."""

    def __init__(self, engine):
        self._engine = engine

    @property
    def model(self):
        return self._engine.call("camera", "model")

    @property
    def max_value(self):
        return self._engine.call("camera", "max_value")

    def list_settings(self):
        return self._engine.call("camera", "list_settings")

    def get_setting(self, name):
        return self._engine.call("camera", "get_setting", name)

    def set_setting(self, name, value):
        return self._engine.call("camera", "set_setting", name, value)


class RemoteRecorder:
    """Same methods as Recorder; the real recorder lives in the acquisition process."""

    def __init__(self, engine, config):
        self._engine = engine
        self.config = config  # the window may change this object; it is sent at each start
        self._frame = None
        self._frame_id = 0

    def set_rois(self, rois):
        return self._engine.call("recorder", "set_rois", list(rois))

    def start_preview(self):
        return self._engine.call("recorder", "start_preview")

    def start_recording(self, rois, trigger_mode="internal", n_frames=None):
        self._engine.call("recorder", "set_config", self.config)
        return self._engine.call(
            "recorder", "start_recording", list(rois), trigger_mode=trigger_mode, n_frames=n_frames
        )

    def stop(self):
        return self._engine.call("recorder", "stop")

    def latest_frame(self):
        """Newest frame or None. The same array object is returned until a newer one exists."""
        answer = self._engine.call("recorder", "latest_frame_if_newer", self._frame_id)
        if answer is not None:
            self._frame_id, self._frame = answer
        return self._frame

    def new_trace_samples(self):
        return self._engine.call("recorder", "new_trace_samples")

    def status(self):
        status = self._engine.call("recorder", "status")
        # The save folder may have been changed in the window since the last start.
        status["disk_free_gb"] = free_disk_gb(self.config.save_folder)
        return status

    def close(self):
        self._engine.close()
