"""Runs the camera: live preview and recordings. Works without the GUI.

Use from a script:

    import time
    from fiberquest.engine.camera import create_camera
    from fiberquest.engine.config import load_config
    from fiberquest.engine.recording import Recorder
    from fiberquest.engine.traces import Roi

    config = load_config()                  # reads config/fiberquest.yaml
    camera = create_camera(config.default_camera)
    camera.open()
    camera.set_setting("frame_rate_hz", 50)

    recorder = Recorder(camera, config)
    rois = [Roi("fiber1", x=300, y=300, radius=40), Roi("fiber2", x=600, y=300, radius=40)]

    name = recorder.start_recording(rois)   # for example "S1-T12"
    time.sleep(10)
    recorder.stop()
    print(name, recorder.status())
    recorder.close()

A recording makes three files in config.save_folder (see engine/files.py):
    <name>.tif          movie (BigTIFF; technique, fps and start time in its header)
    <name>_config.h5    camera settings, ROIs, program settings, number of frames saved
    <name>_aux.h5       per frame: arrival time, camera frame number, camera time,
                        mean of each ROI

How it works: one thread reads every frame from the camera. During a recording
it hands each frame to a second thread that writes the files. The display only
looks at the newest frame and at the trace samples; it can be slow or absent
without any effect on the files.

start_preview, start_recording, stop and close are meant to be called from one
thread (the GUI thread or the script). The other methods can be called from
anywhere.
"""

import logging
import queue
import shutil
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

from fiberquest.engine import files
from fiberquest.engine.traces import number_rois, roi_means

log = logging.getLogger("fiberquest.recording")

# Refuse to start a recording with less free disk space than this.
MIN_FREE_DISK_GB = 5.0

# Frames waiting to be written may use at most this much memory. If the disk is
# so slow that the waiting line gets longer than this, frames are dropped and counted.
MAX_WAITING_FRAMES_BYTES = 1e9

# Trace samples kept for the display if nobody collects them.
MAX_TRACE_SAMPLES = 10000


def free_disk_gb(folder):
    """Free space on the disk that holds this folder (the folder may not exist yet)."""
    path = Path(folder).absolute()
    while not path.exists() and path != path.parent:
        path = path.parent
    try:
        return shutil.disk_usage(path).free / 1e9
    except OSError:
        return 0.0


class Recorder:
    def __init__(self, camera, config):
        self.camera = camera
        self.config = config

        self._lock = threading.Lock()  # protects everything below that two threads use
        self._stop_event = threading.Event()
        self._acquisition_thread = None
        self._writer_thread = None
        self._write_queue = None

        self._rois = []  # ROIs for the live traces
        self._rois_version = 0  # goes up when the ROIs change
        self._trace_samples = deque(maxlen=MAX_TRACE_SAMPLES)  # (frame number, values)
        self._stim_events = deque(maxlen=MAX_TRACE_SAMPLES)  # (frame number, power)
        self._latest_frame = None
        self._latest_frame_id = 0  # goes up by one with every frame, never reset
        self._frame_count = 0  # frames since the camera was started
        self._latest_means = (0, np.zeros(0), [])  # (frame id, ROI means, the ROIs used)
        self._frame_times = deque(maxlen=50)  # arrival times, for the measured frame rate

        self._running = False
        self._recording = False
        self._stack_name = None
        self._frames_saved = 0
        self._frames_dropped = 0
        self._error = None
        self._frames_to_record = None  # None: record until stop() is called
        self._movie_failed = False  # True: the movie cannot be written, frames are lost

    # --- ROIs and data for the display -------------------------------------

    def set_rois(self, rois):
        """Set the ROIs of the live traces. Can be called at any time.

        During a recording this changes only the live traces. The ROIs saved
        in the files are the ones given to start_recording.
        """
        with self._lock:
            self._rois = list(rois)
            self._rois_version += 1
            self._trace_samples.clear()  # old samples have the wrong number of columns

    def latest_frame(self):
        """Newest frame (uint16 array) or None. Do not change the array."""
        with self._lock:
            return self._latest_frame

    def latest_frame_if_newer(self, known_id):
        """Return (frame id, frame) if there is a frame newer than known_id, else None.

        Lets a display in another process fetch a frame only when it has changed.
        """
        with self._lock:
            if self._latest_frame is None or self._latest_frame_id == known_id:
                return None
            return self._latest_frame_id, self._latest_frame

    def latest_roi_means(self):
        """Return (frame id, ROI means, ROIs) of the newest frame.

        The frame id goes up by one with every frame and is never reset; it is 0
        before the first frame. Used by the fiber scan, which runs in this process.
        """
        with self._lock:
            return self._latest_means

    def set_config(self, config):
        """Use a new configuration (save folder, stackID file) from the next recording on."""
        self.config = config

    def new_trace_samples(self):
        """Return (frame_numbers, values) with all samples since the last call.

        frame_numbers: int array (n,). values: float array (n, number of ROIs).
        Frame numbers count from 1 at each start of the camera.
        """
        with self._lock:
            samples = list(self._trace_samples)
            self._trace_samples.clear()
            n_rois = len(self._rois)
        if not samples:
            return np.zeros(0, dtype=int), np.zeros((0, n_rois))
        frame_numbers = np.array([number for number, _values in samples], dtype=int)
        values = np.array([values for _number, values in samples], dtype=float)
        return frame_numbers, values.reshape(len(samples), n_rois)

    def new_stim_events(self):
        """Return the stimulations started since the last call, for the display.

        A list of (frame_number, power in mW). frame_number counts like in
        new_trace_samples. For now only the simulated camera reports any; later
        they will come from the protocol that runs on the NI board.
        """
        with self._lock:
            events = list(self._stim_events)
            self._stim_events.clear()
        return events

    def add_stim_event(self, frame_number, power_mw):
        """A stimulation started at this frame (told by the protocol that runs)."""
        with self._lock:
            self._stim_events.append((int(frame_number), float(power_mw)))

    def frame_count(self):
        """Number of frames that arrived since the camera was started."""
        return self._frame_count

    def is_recording(self):
        return self._recording

    def status(self):
        with self._lock:
            times = list(self._frame_times)
            status = {
                "running": self._running,
                "recording": self._recording,
                "stack_name": self._stack_name,
                "frames_saved": self._frames_saved,
                # Length of a recording that ends by itself; None if it runs until stop().
                "frames_planned": self._frames_to_record,
                # Lost on our side (could not be saved) plus lost inside the camera driver.
                "frames_dropped": self._frames_dropped + self.camera.frames_lost,
                "error": self._error,
            }
        if status["running"] and len(times) >= 2 and times[-1] > times[0]:
            status["frame_rate_hz"] = (len(times) - 1) / (times[-1] - times[0])
        else:
            status["frame_rate_hz"] = 0.0
        status["disk_free_gb"] = free_disk_gb(self.config.save_folder)
        return status

    # --- start and stop ------------------------------------------------------

    def start_preview(self):
        """Show live frames without saving. Always uses the camera's internal clock."""
        if self._recording:
            raise RuntimeError("A recording is running. Stop it before starting the preview.")
        if self._acquisition_thread is not None and self._acquisition_thread.is_alive():
            return  # preview is already running
        self.stop()  # tidy up if the acquisition ended by itself after an error
        self._frames_to_record = None
        self._start_acquisition("internal")

    def start_recording(
        self, rois, trigger_mode="internal", n_frames=None, fiber_set="", config_sections=None,
        fps=None,
    ):
        """Start saving a new recording. Returns the stack name, for example "S1-T12".

        config_sections: more groups for the _config.h5, {group name: {name: value}},
        for example the galvo calibration in use (see files.write_values).

        fiber_set: name of the fiber set the ROIs come from; written to the _config.h5.

        fps: frame rate written to the files. None takes the camera's frame rate
        setting; give it when the NI board sets the rate.

        n_frames: stop by itself after this many frames. None records until stop().
        trigger_mode: "internal" (camera clock) or "external" (NI board, not built yet).
        The save folder and stackID file are read from the config now, so a
        changed config is used without restarting.
        """
        if self._recording:
            raise RuntimeError("A recording is already running.")
        if n_frames is not None and n_frames < 1:
            raise ValueError("The number of frames to record must be at least 1.")
        rois = number_rois(list(rois))  # ROIs without a number get one, for the ROI file
        save_folder = Path(self.config.save_folder)

        try:
            save_folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise RuntimeError(f"Cannot reach the save folder {save_folder}. ({error})") from error
        free_gb = free_disk_gb(save_folder)
        if free_gb < MIN_FREE_DISK_GB:
            raise RuntimeError(
                f"Not enough free disk space in {save_folder}: {free_gb:.1f} GB free, "
                f"at least {MIN_FREE_DISK_GB:.0f} GB needed. Not recording."
            )

        self.stop()  # stops the preview if it is running

        stack_id = files.next_stack_id(self.config.stack_id_file)
        name = files.stack_name(self.config.file_prefix, stack_id)
        movie_path = save_folder / f"{name}.tif"
        config_path = save_folder / f"{name}_config.h5"
        aux_path = save_folder / f"{name}_aux.h5"
        for path in (movie_path, config_path, aux_path):
            if path.exists():
                raise RuntimeError(f"{path} already exists. Not recording, so nothing is overwritten.")

        if fps is None:
            fps = self.camera.get_setting("frame_rate_hz")
        acquisition_start = files.now_text()
        sections = {"settings": self.config, **(config_sections or {})}

        # Open all files first; the camera starts only if that worked.
        files.write_config_h5(
            config_path, name, fps, acquisition_start, self.camera.list_settings(),
            self.camera.model, trigger_mode, fiber_set, rois, sections,
        )
        movie_writer = files.TifWriter(movie_path, fps, acquisition_start)
        try:
            aux_writer = files.AuxWriter(aux_path, name, fps, acquisition_start, rois)
        except Exception:
            movie_writer.close()
            raise

        with self._lock:
            self._rois = rois
            self._rois_version += 1
            self._stack_name = name

        self._frames_to_record = n_frames
        self._write_queue = queue.Queue()
        self._writer_thread = threading.Thread(
            target=self._writer_loop,
            args=(movie_writer, aux_writer, config_path, rois),
            name="fiberquest-writer",
        )
        self._recording = True
        self._writer_thread.start()
        try:
            self._start_acquisition(trigger_mode)
        except Exception:
            self.stop()  # closes the (empty) files
            raise
        return name

    def _start_acquisition(self, trigger_mode):
        if not self.camera.is_open:
            self.camera.open()
        with self._lock:
            self._trace_samples.clear()
            self._stim_events.clear()
            self._frame_times.clear()
            self._latest_frame = None
            self._frame_count = 0
            self._frames_saved = 0
            self._frames_dropped = 0
            self._error = None
            self._movie_failed = False
            if not self._recording:
                self._stack_name = None
        self.camera.start(trigger_mode)
        self._stop_event.clear()
        self._running = True
        self._acquisition_thread = threading.Thread(
            target=self._acquisition_loop, name="fiberquest-acquisition"
        )
        self._acquisition_thread.start()

    def stop(self):
        """Stop preview or recording and close the files. Safe to call twice."""
        self._stop_event.set()
        if self._acquisition_thread is not None:
            self._acquisition_thread.join()
            self._acquisition_thread = None
        if self._writer_thread is not None:
            # Normally the acquisition thread has already told the writer to finish.
            # This covers the case where the acquisition never started.
            self._write_queue.put(None)
            self._writer_thread.join()
            self._writer_thread = None
        try:
            self.camera.stop()
        except Exception as error:
            self._set_error(f"Camera stop failed: {error}")
        self._running = False
        self._recording = False

    def close(self):
        """Stop everything and close the camera."""
        self.stop()
        if self.camera.is_open:
            self.camera.close()

    # --- threads ---------------------------------------------------------------

    def _set_error(self, message):
        with self._lock:
            if self._error is None:  # keep the first error; it is usually the cause
                self._error = message

    def _acquisition_loop(self):
        """Read every frame from the camera until stop() is called."""
        frame_number = 0
        max_waiting_frames = None
        try:
            while not self._stop_event.is_set():
                frame = self.camera.get_frame()
                if frame is None:
                    continue
                arrival_time = time.perf_counter()
                frame_info = dict(self.camera.last_frame_info)
                frame_number += 1

                # 1. Saving comes first and does not wait for anything else.
                if self._recording:
                    if max_waiting_frames is None:
                        max_waiting_frames = max(10, int(MAX_WAITING_FRAMES_BYTES / frame.nbytes))
                    if self._write_queue.qsize() < max_waiting_frames and not self._movie_failed:
                        self._write_queue.put((frame, arrival_time, frame_info))
                    else:
                        # The frame truly cannot be saved: the disk is too slow or writing failed.
                        with self._lock:
                            self._frames_dropped += 1

                # 2. Data for the display.
                with self._lock:
                    rois = self._rois
                    rois_version = self._rois_version
                means = roi_means(frame, rois)
                with self._lock:
                    self._latest_frame = frame
                    self._latest_frame_id += 1
                    self._frame_count = frame_number
                    self._latest_means = (self._latest_frame_id, means, rois)
                    self._frame_times.append(time.perf_counter())
                    if rois_version == self._rois_version:  # ROIs did not change meanwhile
                        self._trace_samples.append((frame_number, means))
                    if "stim" in frame_info:
                        self._stim_events.append((frame_number, frame_info["stim"]))

                # 3. A recording with a fixed length ends by itself.
                if self._recording and self._frames_to_record is not None:
                    if frame_number >= self._frames_to_record:
                        break
        except Exception as error:
            log.exception("Acquisition stopped after %d frames", frame_number)
            self._set_error(f"Acquisition stopped: {error}")
            try:
                self.camera.stop()  # so the camera is not left marked as running
            except Exception:
                log.exception("Stopping the camera after the error failed")
        finally:
            if self._recording:
                self._write_queue.put(None)  # tells the writer to finish and close the files
            with self._lock:
                self._running = False

    def _writer_loop(self, movie_writer, aux_writer, config_path, rois):
        """Write every frame from the queue to the files, then close them."""
        aux_failed = False
        try:
            while True:
                item = self._write_queue.get()
                if item is None:
                    break
                if self._movie_failed:
                    # After an error only empty the queue; these frames are lost.
                    with self._lock:
                        self._frames_dropped += 1
                    continue
                frame, arrival_time, frame_info = item
                try:
                    movie_writer.write(frame)  # the movie first
                    with self._lock:
                        self._frames_saved = movie_writer.n_frames
                except Exception as error:
                    self._movie_failed = True
                    log.exception("Writing the movie stopped")
                    self._set_error(f"Writing stopped: {error}")
                    continue
                if aux_failed:
                    continue
                try:
                    # Row i of the aux signals belongs to frame i of the movie.
                    aux_writer.write(arrival_time, frame_info, roi_means(frame, rois))
                except Exception as error:
                    # The movie goes on: a problem in the aux file must not cost frames.
                    aux_failed = True
                    log.exception("Writing the aux file stopped")
                    self._set_error(
                        f"Writing the _aux.h5 file stopped after {aux_writer.n_rows} frames; "
                        f"the movie is still being saved. ({error})"
                    )
        finally:
            for close in (movie_writer.close, aux_writer.close):
                try:
                    close()
                except Exception as error:
                    self._set_error(f"Closing a file failed: {error}")
            try:
                # Add the final number of frames to the configuration file.
                files.finish_config_h5(
                    config_path, movie_writer.n_frames, self._frames_dropped + self.camera.frames_lost
                )
            except Exception as error:
                self._set_error(f"Writing the _config.h5 file failed: {error}")
            # The recording is over, also if it ended by an error and not by stop().
            self._recording = False
