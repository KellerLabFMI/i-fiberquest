import numpy as np
import pytest

from fiberquest.engine.daq import Board, SimulatedBoard, create_board, hardware_values, list_hardware_settings
from fiberquest.engine.waveforms import WAVEFORM_KINDS, make_waveform


def open_board(**hardware):
    board = create_board({"board": "simulated", "laser_gate_line": "port1/line0", **hardware})
    board.open()
    return board


def test_waveforms_have_the_asked_size_and_range():
    for kind in WAVEFORM_KINDS:
        x, y = make_waveform(kind, 10, 10000, 1.0, 0.5, x_offset_v=0.2, y_offset_v=-0.1, lines=4)
        assert len(x) == len(y) == (4000 if kind == "raster" else 1000)
        assert x.min() >= -0.8 - 1e-9 and x.max() <= 1.2 + 1e-9
        assert y.min() >= -0.6 - 1e-9 and y.max() <= 0.4 + 1e-9
    x, y = make_waveform("step", 10, 10000, 1.0, 0.0)
    assert set(np.round(x, 6)) == {-1.0, 1.0} and not y.any()
    x, y = make_waveform("circle", 10, 10000, 1.0, 1.0)
    assert np.allclose(x**2 + y**2, 1.0)
    with pytest.raises(ValueError):
        make_waveform("sine", 5000, 10000, 1, 1)  # 2 samples per period
    with pytest.raises(ValueError):
        make_waveform("zigzag", 10, 10000, 1, 1)


def test_open_parks_with_the_laser_off():
    board = open_board(park_x_v=0.5, park_y_v=-0.5)
    assert board.written == [("gate", False), ("point", 0.5, -0.5)]
    assert board.position() == (0.5, -0.5)
    assert not board.status()["laser_on"]


def test_limits_are_enforced_before_anything_is_sent():
    board = open_board(galvo_x_limit_v=2.0, galvo_y_limit_v=1.0)
    sent = list(board.written)
    with pytest.raises(ValueError, match="limit"):
        board.go_to(2.5, 0)
    with pytest.raises(ValueError, match="limit"):
        board.start_waveform("circle", frequency_hz=10, x_amplitude_v=1.5, y_amplitude_v=1.5)
    with pytest.raises(ValueError, match="limit"):
        board.start_waveform("sine", frequency_hz=10, x_amplitude_v=1.5, y_amplitude_v=0, x_offset_v=1.0)
    with pytest.raises(ValueError, match="fastest"):
        board.start_waveform("sine", frequency_hz=1000, x_amplitude_v=0.1, y_amplitude_v=0.1)
    assert board.written == sent  # nothing reached the board
    board.go_to(2.0, -1.0)
    assert board.position() == (2.0, -1.0)


def test_waveform_start_stop_and_park():
    board = open_board()
    board.start_waveform("circle", frequency_hz=20, x_amplitude_v=1, y_amplitude_v=1)
    status = board.status()
    assert status["scanning"] and "circle" in status["waveform"]
    assert board.written[-1] == ("waveform", 500, 10000.0)
    x, y = board.position()
    assert abs(x**2 + y**2 - 1) < 1e-6  # somewhere on the circle
    board.stop_waveform()
    assert not board.status()["scanning"]
    assert board.written[-2:] == [("stop",), ("point", 0.0, 0.0)]


def test_laser_gate_and_make_safe():
    board = open_board()
    board.start_waveform("sine", frequency_hz=10, x_amplitude_v=1, y_amplitude_v=0)
    board.set_laser(True)
    assert board.status()["laser_on"]
    board.make_safe()
    status = board.status()
    assert not status["laser_on"] and not status["scanning"]
    assert board.written[-3:] == [("gate", False), ("stop",), ("point", 0.0, 0.0)]
    # close also leaves everything safe
    board.set_laser(True)
    board.close()
    assert ("gate", False) == board.written[-2] and not board.laser_on

    no_gate = create_board({"board": "simulated"})
    no_gate.open()
    with pytest.raises(ValueError, match="gate"):
        no_gate.set_laser(True)
    with pytest.raises(RuntimeError, match="not connected"):
        create_board().go_to(0, 0)


def test_a_board_error_switches_everything_off():
    class BrokenBoard(SimulatedBoard):
        def _hw_start_waveform(self, x, y, rate_hz):
            raise OSError("cable fell out")

    board = BrokenBoard({"laser_gate_line": "port1/line0"})
    board.open()
    board.set_laser(True)
    with pytest.raises(RuntimeError, match="cable fell out"):
        board.start_waveform("sine", frequency_hz=10, x_amplitude_v=1, y_amplitude_v=1)
    assert not board.laser_on and "cable" in board.error
    assert board.written[-2:] == [("gate", False), ("point", 0.0, 0.0)]


def test_hardware_settings_list_and_defaults():
    values = hardware_values({"device": "Dev3", "unknown": 1})
    assert values["device"] == "Dev3" and values["galvo_x_channel"] == "ao0" and "unknown" not in values
    names = [setting.name for setting in list_hardware_settings(values)]
    assert names == list(values)
    with pytest.raises(ValueError):
        Board({"park_x_v": 6.0}).open()  # park outside the limit
