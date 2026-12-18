"""Step by step check of the Prime 95B, to find which setting stops the acquisition.

Run on the rig, with Teledyne Beacon and FiberQuest closed:

    uv run python -m fiberquest.engine.camera_check

It prints what the camera reports about itself, then starts a short live
acquisition several times. The first try uses the camera exactly as it opens;
each next try adds one more of the settings FiberQuest uses. The first try that
fails shows which setting is the problem. The last try runs the FiberQuest camera
code itself. Everything is also written to logs/camera_check.txt; send that file.
"""

import threading
import time
import traceback

from fiberquest.engine.camera import Prime95B, turn_off_post_processing
from fiberquest.engine.log import LOG_FOLDER

FRAMES_WANTED = 20
WAIT_S = 3.0

_lines = []


def say(text=""):
    print(text, flush=True)
    _lines.append(str(text))


def report(label, function):
    """Print one piece of information; a failure is printed, not raised."""
    try:
        say(f"  {label}: {function()}")
    except Exception as error:
        say(f"  {label}: (not available: {error})")


def try_live(
    cam, label, ask_status=True, read_in_other_thread=False, after_start=None, **start_arguments
):
    """Start live, read some frames, stop. Returns True if frames arrived."""
    say(f"--- {label}")
    say(f"    start_live({start_arguments})")
    statuses = {}  # what the camera said, in order of first appearance -> how often
    frames = []  # (shape, frames per second, count) of every frame read

    def note(text):
        statuses[text] = statuses.get(text, 0) + 1

    def read_frames():
        end = time.perf_counter() + WAIT_S
        while len(frames) < FRAMES_WANTED and time.perf_counter() < end:
            if ask_status:
                try:
                    note(cam.check_frame_status())
                except Exception as error:
                    note(f"status failed: {error}")
            try:
                frame, fps, count = cam.poll_frame(timeout_ms=100)
                frames.append((frame["pixel_data"].shape, float(fps), int(count)))
            except RuntimeError as error:
                note(f"poll: {error}")
                time.sleep(0.01)

    try:
        cam.start_live(**start_arguments)
        if after_start is not None:
            say(f"    asked right after the start: {after_start()}")
        if read_in_other_thread:
            # Like FiberQuest: the start happens in one thread and the reading in another.
            thread = threading.Thread(target=read_frames)
            thread.start()
            thread.join()
        else:
            read_frames()
    except Exception:
        say("    FAILED:\n" + traceback.format_exc())
    finally:
        try:
            cam.finish()
        except Exception as error:
            say(f"    finish failed: {error}")
    said = ", ".join(f"{text} ({count} times)" for text, count in statuses.items())
    say(f"    what the camera said: {said}")
    if frames:
        say(f"    OK: {len(frames)} frames, last one (shape, frames per second, count) = {frames[-1]}")
    else:
        say("    NO FRAMES")
    return bool(frames)


def main():
    try:
        from pyvcam import constants, pvc
        from pyvcam.camera import Camera as PyvcamCamera
        import pyvcam
    except Exception as error:
        say(f"PyVCAM cannot be loaded: {error}")
        return

    say("Prime 95B check")
    report("PyVCAM version", lambda: pyvcam.__version__)
    pvc.init_pvcam()
    report("PVCAM version", pvc.get_pvcam_version)
    try:
        cam = next(PyvcamCamera.detect_camera())
        cam.open()
    except Exception:
        say("Could not open the camera. Is Beacon or FiberQuest still open?\n" + traceback.format_exc())
        pvc.uninit_pvcam()
        return

    try:
        for label, function in [
            ("camera name", lambda: cam.name),
            ("chip", lambda: cam.chip_name),
            ("serial number", lambda: cam.serial_no),
            ("firmware", lambda: cam.cam_fw),
            ("driver", lambda: cam.driver_version),
            ("sensor size", lambda: cam.sensor_size),
            ("ports, speeds and gains", lambda: cam.port_speed_gain_table),
            ("exposure modes", lambda: cam.exp_modes),
            ("expose out modes", lambda: cam.exp_out_modes),
            ("clear modes", lambda: cam.clear_modes),
            ("clear mode now", lambda: cam.clear_mode),
            ("exposure resolutions", lambda: cam.exp_resolutions),
            ("binnings", lambda: cam.binnings),
            ("ADC offset", lambda: cam.adc_offset),
            ("temperature", lambda: cam.temp),
            ("temperature setpoint", lambda: cam.temp_setpoint),
            (
                "temperature setpoint range",
                lambda: (
                    cam.get_param(constants.PARAM_TEMP_SETPOINT, constants.ATTR_MIN) / 100,
                    cam.get_param(constants.PARAM_TEMP_SETPOINT, constants.ATTR_MAX) / 100,
                ),
            ),
            ("fan speeds", lambda: dict(cam.fan_speeds)),
            ("fan speed now", lambda: cam.fan_speed),
            ("on-camera processing", lambda: cam.post_processing_table),
            ("port, speed, gain now", lambda: (cam.readout_port, cam.speed, cam.gain)),
            ("bit depth now", lambda: cam.bit_depth),
        ]:
            report(label, function)
        say()

        defaults = {setting.name: setting.value for setting in Prime95B().list_settings()}

        # Cooling as FiberQuest sets it: fan by its number, setpoint in degrees C.
        say("Cooling: setting the FiberQuest defaults and reading them back")

        def set_fan():
            cam.fan_speed = Prime95B.FAN_SPEEDS[defaults["fan_speed"]]
            return f"asked {defaults['fan_speed']}, camera says {cam.fan_speed}"

        def set_setpoint():
            cam.temp_setpoint = defaults["temperature_setpoint_c"]
            return f"asked {defaults['temperature_setpoint_c']}, camera says {cam.temp_setpoint}"

        report("fan speed", set_fan)
        report("temperature setpoint", set_setpoint)
        report("temperature", lambda: cam.temp)
        say()

        # Each step changes one more thing and then tries a live acquisition.
        def step_port_speed_gain():
            cam.readout_port = defaults["readout_port"]
            cam.speed = defaults["speed"]
            cam.gain = defaults["gain"]

        def step_processing_off():
            say(f"    {turn_off_post_processing(cam)}")

        def step_expose_out():
            cam.exp_out_mode = constants.EXPOSE_OUT_ANY_ROW

        def step_clear_mode():
            cam.clear_mode = "Never"

        def step_region():
            cam.reset_rois()
            cam.set_roi(
                defaults["roi_x"], defaults["roi_y"], defaults["roi_width"], defaults["roi_height"]
            )
            cam.binning = defaults["binning"]

        def step_internal_trigger():
            cam.exp_mode = constants.EXT_TRIG_INTERNAL

        def step_microseconds():
            cam.exp_res = constants.EXP_RES_ONE_MICROSEC

        def step_metadata():
            cam.metadata_enabled = True

        def step_prime_locate_off():
            if cam.check_param(constants.PARAM_CENTROIDS_ENABLED):
                cam.set_param(constants.PARAM_CENTROIDS_ENABLED, False)

        exposure = {"exp_time": 5}  # milliseconds until the microsecond step
        results = []
        label = "0. camera as it opens, only reading frames"
        results.append((label, try_live(cam, label, ask_status=False, **exposure)))
        label = "1. camera as it opens, also asking the status"
        results.append((label, try_live(cam, label, **exposure)))
        label = "1b. same, started and read from two different threads"
        results.append((label, try_live(cam, label, read_in_other_thread=True, **exposure)))
        steps = [
            ("2. port, speed and gain", step_port_speed_gain),
            ("3. on-camera processing off", step_processing_off),
            ("4. expose out Any Row", step_expose_out),
            ("5. clearing Never", step_clear_mode),
            ("6. region and binning", step_region),
            ("7. internal trigger mode set by number", step_internal_trigger),
            ("8. exposure in microseconds", step_microseconds),
            ("9. frame metadata on", step_metadata),
            ("9b. PrimeLocate off", step_prime_locate_off),
        ]
        for label, step in steps:
            try:
                step()
            except Exception:
                say(f"--- {label}\n    SETTING FAILED:\n" + traceback.format_exc())
                results.append((label, False))
                continue
            if step is step_microseconds:
                exposure = {"exp_time": 5000}
            results.append((label, try_live(cam, label, **exposure)))
        results.append(
            (
                "10. large driver buffer and frame counter reset",
                try_live(
                    cam,
                    "10. large driver buffer and frame counter reset",
                    buffer_frame_count=500,
                    reset_frame_counter=True,
                    **exposure,
                ),
            )
        )
        # This try is expected to FAIL: on the rig (15 Dec 2026) asking the camera
        # for its readout time right after the start stopped the acquisition.
        # FiberQuest did that at first; it no longer does.
        label = "10b. asking the readout time right after the start (expected to fail)"
        results.append(
            (label, try_live(cam, label, after_start=lambda: cam.readout_time, **exposure))
        )
    finally:
        cam.close()
        pvc.uninit_pvcam()

    # Last: the FiberQuest camera code itself, as the app uses it.
    say("--- 11. the FiberQuest camera code")
    n_frames = 0
    camera = Prime95B()
    try:
        camera.open()
        camera.start("internal")
        end = time.perf_counter() + WAIT_S
        while n_frames < FRAMES_WANTED and time.perf_counter() < end:
            if camera.get_frame() is not None:
                n_frames += 1
        say(f"    {n_frames} frames. Settings: "
            f"{ {setting.name: setting.value for setting in camera.list_settings()} }")
    except Exception:
        say("    FAILED:\n" + traceback.format_exc())
    finally:
        try:
            camera.close()
        except Exception as error:
            say(f"    close failed: {error}")
    results.append(("11. the FiberQuest camera code", n_frames > 0))

    say()
    say("Summary")
    for label, worked in results:
        say(f"  {'ok    ' if worked else 'FAILED'}  {label}")

    try:
        LOG_FOLDER.mkdir(parents=True, exist_ok=True)
        path = LOG_FOLDER / "camera_check.txt"
        path.write_text("\n".join(_lines), encoding="utf-8")
        print(f"\nWritten to {path}. Please send this file.")
    except OSError as error:
        print(f"\nCould not write the result file ({error}). Please copy the text above.")


if __name__ == "__main__":
    main()
