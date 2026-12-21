"""Running a stimulation protocol during a recording (specification section 7).

The run lives in the acquisition process, next to the camera and the board.
Before the start everything random is drawn (protocol.make_schedule), so the
length of the recording is known.

Who times what:
- The board fires the laser pulses in the dark gap of the stimulation frames
  (Board.prepare_pulse_plan / start_pulse_plan). On the rig the board also
  triggers every camera frame, so pulses and frames share one clock.
- This module does the slow steps between trials, which need no exact timing:
  it sets the laser power over USB and points the mirrors at the fiber during
  the pre time, and parks the mirrors after the stimulation.

If something fails during the run, the stimulation stops (laser gate off,
mirrors parked) and the recording goes on to its end: raw data first.
"""

import logging
import threading
import time

import yaml

from fiberquest.engine import protocol as protocols
from fiberquest.engine.recipe import recipe_from_values

log = logging.getLogger(__name__)

POLL_S = 0.002


class ProtocolRun:
    def __init__(self, get_board, get_laser, recorder, camera, get_fiber_volts):
        """get_board, get_laser: return the board and laser in use now.
        get_fiber_volts: returns {fiber number: (x_v, y_v)} from the last fiber scan."""
        self._get_board = get_board
        self._get_laser = get_laser
        self._get_fiber_volts = get_fiber_volts
        self.recorder = recorder
        self.camera = camera
        self._thread = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._state = self._idle_state()

    @staticmethod
    def _idle_state():
        return {
            "trial": 0, "n_trials": 0, "fiber": 0, "name": "", "power_mw": 0.0,
            "total_frames": 0, "seed": None, "error": "",
        }

    def is_running(self):
        return self._thread is not None and self._thread.is_alive()

    def status(self):
        with self._lock:
            status = dict(self._state)
        status["running"] = self.is_running()
        return status

    # --- start ------------------------------------------------------------

    def start(self, protocol_values, rois, recipe_values=None, fiber_set="", config_sections=None,
              seed=None):
        """Check everything, start the recording and the stimulation.

        Returns {"stack_name", "total_frames", "seed"}. Raises with the reason
        if the protocol cannot run; then nothing was started.
        """
        if self.is_running():
            raise RuntimeError("A protocol is already running.")
        protocol = protocols.protocol_from_dict(protocol_values)
        recipe = recipe_from_values(recipe_values)
        recipe.check()
        board = self._get_board()
        laser = self._get_laser()
        if not board.is_open:
            raise RuntimeError("The board is not connected.")
        if laser.name == "none":
            raise RuntimeError(
                "The protocol sets the laser power, which needs the USB link to the laser "
                "(Hardware group: OBIS)."
            )
        if not laser.status()["emission_on"]:
            raise RuntimeError(
                "The laser emission is off. Switch Emission on before starting a protocol."
            )
        fiber_volts = dict(self._get_fiber_volts())
        fibers = {roi.number: roi.name for roi in rois if not roi.is_background}
        problems = protocols.check_protocol(
            protocol, fibers, laser.max_power_mw, recipe.frame_ms, found_fibers=set(fiber_volts)
        )
        errors = [problem.text for problem in problems if problem.is_error]
        if errors:
            raise ValueError("The protocol cannot run. " + " ".join(errors))

        schedule = protocols.make_schedule(protocol, seed, recipe.frame_ms)
        plan = {
            "frame_rate_hz": recipe.frame_rate_hz,
            "total_frames": schedule.total_frames,
            "pulse_delay_ms": recipe.pulse_delay_ms(),
            "pulse_ms": recipe.pulse_ms,
            # (first frame, number of frames) of every stimulation; frames count from 0.
            "stim_frames": [(trial.stim_frame, trial.stim_frames) for trial in schedule.trials],
        }
        board.prepare_pulse_plan(plan)  # refuses here if the board or the laser is not ready

        sections = dict(config_sections or {})
        # Everything about the protocol goes into the group "protocol" of the _config.h5.
        sections["protocol"] = {
            "name": protocol.name,
            "seed": int(schedule.seed),
            "n_trials": len(schedule.trials),
            "planned_frames": int(schedule.total_frames),
            "frame_ms": float(schedule.frame_ms),
            # The protocol file as it was, as YAML text.
            "protocol_yaml": yaml.safe_dump(
                protocols.protocol_to_dict(protocol), sort_keys=False, allow_unicode=True
            ),
            "tables": {"trials": protocols.schedule_table(schedule)},
        }
        sections["experiment_recipe"] = recipe
        try:
            name = self.recorder.start_recording(
                rois,
                trigger_mode="external" if board.triggers_camera else "internal",
                n_frames=schedule.total_frames,
                fiber_set=fiber_set,
                config_sections=sections,
                fps=recipe.frame_rate_hz,
            )
            board.start_pulse_plan()
        except Exception:
            board.make_safe()
            self.recorder.stop()
            raise

        with self._lock:
            self._state = self._idle_state()
            self._state.update(
                n_trials=len(schedule.trials), total_frames=schedule.total_frames,
                seed=schedule.seed,
            )
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run, args=(board, laser, schedule, fiber_volts), name="fiberquest-protocol"
        )
        self._thread.start()
        log.info("Protocol '%s' started: %d trials, %d frames, seed %d",
                 protocol.name, len(schedule.trials), schedule.total_frames, schedule.seed)
        return {"stack_name": name, "total_frames": schedule.total_frames, "seed": schedule.seed}

    def stop(self):
        """Stop the stimulation (not the recording). Laser gate off, mirrors parked."""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    # --- the thread -------------------------------------------------------

    def _wait_for_frame(self, frame):
        """Wait until this frame of the recording has arrived. False if the run has to end."""
        while self.recorder.frame_count() < frame:
            if self._stop_event.is_set() or not self.recorder.is_recording():
                return False
            time.sleep(POLL_S)
        return True

    def _run(self, board, laser, schedule, fiber_volts):
        simulate = getattr(self.camera, "simulate_stimulation", None)
        if simulate is not None:
            self.camera.external_stimulation = True
        try:
            for trial in schedule.trials:
                condition = trial.condition
                # Pre time: set the power and aim at the fiber. The gate is closed here.
                if not self._wait_for_frame(trial.start_frame + 1):
                    return
                with self._lock:
                    self._state.update(
                        trial=trial.number, fiber=condition.fiber, name=condition.name,
                        power_mw=condition.power_mw,
                    )
                x_v, y_v = fiber_volts[condition.fiber]
                laser.set_power_mw(condition.power_mw)
                board.go_to(x_v, y_v)
                # Stimulation: the board fires the pulses. Tell the display.
                if not self._wait_for_frame(trial.stim_frame + 1):
                    return
                self.recorder.add_stim_event(trial.stim_frame + 1, condition.power_mw)
                if simulate is not None:
                    simulate(x_v, y_v, condition.power_mw)
                # After the last pulse the mirrors go back to the park position.
                if not self._wait_for_frame(trial.stim_frame + trial.stim_frames + 1):
                    return
                board.park()
            while self.recorder.is_recording() and not self._stop_event.is_set():
                time.sleep(POLL_S)
        except Exception as error:
            log.exception("The protocol stopped")
            with self._lock:
                self._state["error"] = f"Stimulation stopped, the recording goes on: {error}"
        finally:
            board.make_safe()  # pulses stopped, gate off, mirrors parked
            if simulate is not None:
                self.camera.external_stimulation = False
