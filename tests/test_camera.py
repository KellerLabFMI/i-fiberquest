import time

import numpy as np
import pytest

from fiberquest.engine.camera import CAMERA_NAMES, TRIGGER_MODES, Setting, create_camera


def small_fast_camera():
    camera = create_camera("simulated")
    camera.open()
    camera.set_setting("roi_width", 200)
    camera.set_setting("roi_height", 120)
    camera.set_setting("exposure_ms", 1)
    camera.set_setting("frame_rate_hz", 200)
    return camera


def next_frame(camera):
    for _ in range(50):
        frame = camera.get_frame()
        if frame is not None:
            return frame
    raise AssertionError("the camera gave no frame")


def test_names():
    assert CAMERA_NAMES == ["simulated", "prime95b"]
    assert TRIGGER_MODES == ["internal", "external"]
    with pytest.raises(ValueError):
        create_camera("something else")


def test_settings_list():
    camera = create_camera("simulated")
    settings = camera.list_settings()
    assert all(isinstance(setting, Setting) for setting in settings)
    names = [setting.name for setting in settings]
    for name in ["exposure_ms", "frame_rate_hz", "binning", "roi_x", "roi_y", "roi_width", "roi_height"]:
        assert name in names
    assert "trigger_mode" not in names
    assert all(setting.type in ("int", "float", "choice", "bool") for setting in settings)

    # The list holds copies: changing one does not change the camera.
    settings[0].value = -1
    assert camera.get_setting(settings[0].name) != -1


def test_set_setting_checks_values():
    camera = create_camera("simulated")
    camera.set_setting("binning", 2)
    assert camera.get_setting("binning") == 2
    with pytest.raises(ValueError):
        camera.set_setting("binning", 3)
    with pytest.raises(ValueError):
        camera.set_setting("exposure_ms", -5)
    with pytest.raises(ValueError):
        camera.set_setting("roi_width", 5000)
    with pytest.raises(ValueError):
        camera.set_setting("no such setting", 1)
    with pytest.raises(ValueError):
        camera.set_setting("bit_depth", 12)  # read only


def test_frames_have_the_right_shape_and_type():
    camera = small_fast_camera()
    camera.start()
    frame = next_frame(camera)
    camera.stop()
    assert frame.dtype == np.uint16
    assert frame.shape == (120, 200)  # (height, width)
    assert camera.get_frame() is None  # stopped


def test_binning_and_roi():
    camera = small_fast_camera()
    camera.set_setting("binning", 2)
    camera.start()
    assert next_frame(camera).shape == (60, 100)
    camera.stop()

    camera.set_setting("binning", 4)
    camera.set_setting("roi_width", 1000)
    camera.start()
    assert next_frame(camera).shape == (30, 250)
    camera.close()


def test_fibers_are_brighter_than_background():
    camera = create_camera("simulated")
    camera.open()
    camera.start()
    frame = next_frame(camera)
    camera.close()
    assert frame.shape == (1200, 1200)
    assert frame.max() > 5 * np.median(frame)


def test_no_settings_change_while_acquiring():
    camera = small_fast_camera()
    camera.start()
    with pytest.raises(ValueError):
        camera.set_setting("exposure_ms", 2)
    camera.stop()
    camera.set_setting("exposure_ms", 2)


def test_start_refuses_bad_combinations():
    camera = small_fast_camera()
    # The position of the camera ROI cannot be chosen: it is always centred.
    with pytest.raises(ValueError):
        camera.set_setting("roi_x", 0)
    assert (camera.get_setting("roi_x"), camera.get_setting("roi_y")) == (500, 540)
    camera.set_setting("exposure_ms", 50)  # longer than 1/200 s
    with pytest.raises(ValueError, match="Exposure"):
        camera.start()


def test_external_trigger_not_available_on_simulated():
    camera = small_fast_camera()
    with pytest.raises(RuntimeError, match="NI board"):
        camera.start("external")
    with pytest.raises(ValueError):
        camera.start("something else")


def test_frames_are_paced():
    camera = small_fast_camera()
    camera.set_setting("frame_rate_hz", 100)
    camera.start()
    start = time.perf_counter()
    for _ in range(20):
        next_frame(camera)
    elapsed = time.perf_counter() - start
    camera.close()
    assert 0.15 < elapsed < 0.6  # 20 frames at 100 Hz take about 0.2 s


def test_full_frame_is_fast_enough_for_50_hz():
    camera = create_camera("simulated")
    camera.open()
    camera.set_setting("frame_rate_hz", 200)
    camera.set_setting("exposure_ms", 1)
    camera.start()
    next_frame(camera)
    start = time.perf_counter()
    for _ in range(10):
        next_frame(camera)
    per_frame = (time.perf_counter() - start) / 10
    camera.close()
    assert per_frame < 0.02


def test_prime95b_without_driver_gives_clear_error():
    pytest.importorskip("numpy")
    try:
        import pyvcam  # noqa: F401
    except Exception:
        camera = create_camera("prime95b")
        with pytest.raises(RuntimeError, match="PyVCAM / PVCAM runtime not found"):
            camera.open()
    else:
        pytest.skip("PyVCAM is installed here")


class FakePyvcamCamera:
    """Stands in for a PyVCAM camera: only the post-processing part."""

    def __init__(self, stuck_feature=None):
        self.post_processing_table = {
            "DESPECKLE BRIGHT HIGH": {"ENABLED": {}, "THRESHOLD": {}},
            "DENOISING": {"ENABLED": {}, "NO OF ITERATIONS": {}},
            "SOMETHING ELSE": {"LEVEL": {}},
        }
        self.values = {("DESPECKLE BRIGHT HIGH", "ENABLED"): 1, ("DENOISING", "ENABLED"): 1}
        self.stuck_feature = stuck_feature

    def set_post_processing_param(self, feature, parameter, value):
        if feature != self.stuck_feature:
            self.values[(feature, parameter)] = value

    def get_post_processing_param(self, feature, parameter):
        return self.values[(feature, parameter)]


def test_post_processing_is_switched_off_and_reported():
    from fiberquest.engine.camera import turn_off_post_processing

    cam = FakePyvcamCamera()
    report, still_on = turn_off_post_processing(cam)
    assert still_on == []
    assert cam.values[("DESPECKLE BRIGHT HIGH", "ENABLED")] == 0
    assert cam.values[("DENOISING", "ENABLED")] == 0
    assert report == "off: DESPECKLE BRIGHT HIGH, DENOISING; no switch found: SOMETHING ELSE"


def test_post_processing_that_stays_on_is_named():
    from fiberquest.engine.camera import turn_off_post_processing

    report, still_on = turn_off_post_processing(FakePyvcamCamera(stuck_feature="DENOISING"))
    assert still_on == ["DENOISING"]
    assert "STILL ON: DENOISING" in report


class _FakeCooledCamera:
    """Stands in for the PyVCAM camera: remembers what was set, counts temperature reads."""

    def __init__(self):
        self.fan_speed = None
        self.temp_setpoint = None
        self.temp_reads = 0

    @property
    def temp(self):
        self.temp_reads += 1
        return -3.25


def test_prime95b_cooling_settings():
    from fiberquest.engine.camera import Prime95B

    camera = Prime95B()
    assert camera.get_setting("fan_speed") == "Medium"
    # Port, speed and gain are fixed to the 16 bit mode and not shown.
    hidden = [setting.name for setting in camera.list_settings() if setting.hidden]
    assert hidden == ["roi_x", "roi_y", "readout_port", "speed", "gain"]
    assert (camera.get_setting("roi_x"), camera.get_setting("roi_y")) == (300, 300)
    camera.set_setting("roi_height", 200)
    assert (camera.get_setting("roi_x"), camera.get_setting("roi_y")) == (300, 500)
    camera.set_setting("roi_height", 600)

    assert camera.get_setting("temperature_setpoint_c") == 0.0
    assert "Off" not in camera.FAN_SPEEDS  # only for liquid cooling

    fake = _FakeCooledCamera()
    camera._cam = fake
    camera.is_open = True
    camera.set_setting("fan_speed", "Medium")
    camera.set_setting("temperature_setpoint_c", -10)
    assert (fake.fan_speed, fake.temp_setpoint) == (1, -10.0)
    values = {setting.name: setting.value for setting in camera.list_settings()}
    assert values["sensor_temperature_c"] == "-3.2" or values["sensor_temperature_c"] == "-3.3"
    with pytest.raises(ValueError):
        camera.set_setting("fan_speed", "Off")

    # While acquiring the camera is asked nothing, not even the temperature.
    camera.is_acquiring = True
    reads = fake.temp_reads
    camera.list_settings()
    assert fake.temp_reads == reads
    camera.is_acquiring = False
    camera.is_open = False
