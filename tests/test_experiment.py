import time

import pytest
import yaml

from fiberquest.engine import files
from fiberquest.engine import protocol as p
from fiberquest.engine.camera import create_camera
from fiberquest.engine.config import Config
from fiberquest.engine.daq import create_board
from fiberquest.engine.experiment import ProtocolRun
from fiberquest.engine.laser import create_laser
from fiberquest.engine.recording import Recorder
from fiberquest.engine.traces import Roi

RECIPE = {"frame_rate_hz": 200, "exposure_ms": 0.5, "pulse_ms": 0.5, "margin_ms": 0.1}


def make_rig(tmp_path, laser_name="simulated"):
    camera = create_camera("simulated")
    camera.open()
    camera.set_setting("exposure_ms", 1)
    camera.set_setting("frame_rate_hz", 200)
    camera.set_setting("roi_width", 400)
    camera.set_setting("roi_height", 160)
    config = Config(save_folder=str(tmp_path), stack_id_file=str(tmp_path / "id.txt"))
    recorder = Recorder(camera, config)
    board = create_board({})
    board.open()
    laser = create_laser({"laser": laser_name, "laser_max_power_mw": 20})
    laser.open()
    if laser_name == "simulated":
        laser.set_emission(True)
        deadline = time.perf_counter() + 10
        while not laser.status()["emission_on"] and time.perf_counter() < deadline:
            time.sleep(0.05)
    board.gate_check = laser.gate_allowed
    volts = {1: (-0.3, 0.1), 2: (0.2, -0.1)}
    run = ProtocolRun(lambda: board, lambda: laser, recorder, camera, lambda: volts)
    rois = [Roi("left", 100, 80, 15, number=1), Roi("right", 300, 80, 15, number=2)]
    return camera, recorder, board, laser, run, rois


def short_protocol():
    return p.Protocol(
        name="short", baseline_before_ms=100, baseline_after_ms=100, blocks=2, pre_ms=100,
        stim_ms=50, post_min_ms=50, post_max_ms=100,
        conditions=p.fill_combinations([(1, "left"), (2, "right")], [2, 5]),
    )


def test_protocol_runs_to_its_end_and_saves_its_files(tmp_path):
    camera, recorder, board, laser, run, rois = make_rig(tmp_path)
    try:
        started = run.start(p.protocol_to_dict(short_protocol()), rois, RECIPE, seed=4)
        schedule = p.make_schedule(short_protocol(), 4, frame_ms=5)
        assert started["total_frames"] == schedule.total_frames
        deadline = time.perf_counter() + 30
        while recorder.is_recording() and time.perf_counter() < deadline:
            time.sleep(0.02)
        run.stop()
        status = run.status()
    finally:
        recorder.close()

    assert status["error"] == "" and not status["running"]
    assert status["trial"] == 8 and status["n_trials"] == 8
    assert recorder.status()["frames_saved"] == schedule.total_frames
    # The board got the pulses of all 8 stimulations: 10 frames of 5 ms each.
    assert ("pulse plan", 8, 80) in board.written
    assert ("pulse plan start",) in board.written and ("pulse plan stop",) in board.written
    # The mirrors went to each fiber and back to park; the laser ended on the last power.
    points = [entry[1:] for entry in board.written if entry[0] == "point"]
    assert (-0.3, 0.1) in points and (0.2, -0.1) in points and points[-1] == (0.0, 0.0)
    assert laser.power_setpoint_mw == schedule.trials[-1].condition.power_mw
    assert not board.laser_on
    # Saved next to the movie: a copy of the protocol and the trial list.
    name = started["stack_name"]
    config = files.read_h5(tmp_path / f"{name}_config.h5")
    saved = config["protocol"]
    assert p.protocol_from_dict(yaml.safe_load(saved["protocol_yaml"])) == short_protocol()
    assert saved["seed"] == 4 and saved["n_trials"] == 8
    assert saved["planned_frames"] == schedule.total_frames
    assert saved["name"] == short_protocol().name
    assert saved["trials"]["trial"].tolist() == list(range(1, 9))
    assert saved["trials"]["stim_frame"].tolist() == [t.stim_frame for t in schedule.trials]
    assert config["experiment_recipe"]["frame_rate_hz"] == config["fps"] == 200.0
    assert sorted(path.suffix for path in tmp_path.glob(f"{name}*")) == [".h5", ".h5", ".tif"]
    # Every stimulation was told to the display.
    assert len(recorder.new_stim_events()) == 8


def test_protocol_that_cannot_run_starts_nothing(tmp_path):
    camera, recorder, board, laser, run, rois = make_rig(tmp_path)
    try:
        too_strong = short_protocol()
        too_strong.conditions[0].power_mw = 50
        with pytest.raises(ValueError, match="laser limit"):
            run.start(p.protocol_to_dict(too_strong), rois, RECIPE)
        not_found = short_protocol()
        not_found.conditions.append(p.Condition(3, "third", 1))
        with pytest.raises(ValueError, match="cannot run"):
            run.start(p.protocol_to_dict(not_found), rois + [Roi("third", 200, 80, 15, number=3)], RECIPE)
        laser.set_emission(False)
        with pytest.raises(RuntimeError, match="emission is off"):
            run.start(p.protocol_to_dict(short_protocol()), rois, RECIPE)
        assert not recorder.status()["recording"]
        assert list(tmp_path.glob("*.tif")) == []
    finally:
        recorder.close()


def test_protocol_needs_the_laser_over_usb(tmp_path):
    camera, recorder, board, laser, run, rois = make_rig(tmp_path, laser_name="none")
    try:
        with pytest.raises(RuntimeError, match="USB"):
            run.start(p.protocol_to_dict(short_protocol()), rois, RECIPE)
    finally:
        recorder.close()


def test_stop_ends_the_stimulation_and_makes_the_board_safe(tmp_path):
    camera, recorder, board, laser, run, rois = make_rig(tmp_path)
    try:
        long = short_protocol()
        long.blocks = 200
        run.start(p.protocol_to_dict(long), rois, RECIPE, seed=1)
        time.sleep(0.5)
        run.stop()
        assert not run.is_running()
        assert board.written[-1] == ("point", 0.0, 0.0) and not board.laser_on
        assert recorder.is_recording()  # the recording itself is stopped by the recorder
        recorder.stop()
        assert recorder.status()["frames_saved"] > 0
    finally:
        recorder.close()
