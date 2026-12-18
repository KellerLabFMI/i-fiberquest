"""The laser over USB: simulated laser, and the OBIS against a fake serial port."""

import pytest

from fiberquest.engine import laser as laser_module
from fiberquest.engine.daq import create_board
from fiberquest.engine.laser import NoLaser, ObisLaser, SimulatedLaser, create_laser


def open_simulated(max_power_mw=5.0, **sim):
    laser = SimulatedLaser({"laser": "simulated", "laser_max_power_mw": max_power_mw})
    for name, value in sim.items():
        setattr(laser, name, value)
    laser.open()
    return laser


def test_open_switches_emission_off_and_lowers_a_high_power():
    laser = open_simulated(max_power_mw=5.0, sim_emission=True, sim_power_mw=50.0)
    try:
        assert laser.sent[0] == ("emission", False)
        assert ("power", 5.0) in laser.sent
        status = laser.status()
        assert status["connected"] and not status["emission_on"]
        assert status["power_setpoint_mw"] == 5.0 and status["gate_problem"] == ""
    finally:
        laser.close()


def test_power_above_the_maximum_is_refused_not_clipped():
    laser = open_simulated(max_power_mw=5.0)
    try:
        laser.set_power_mw(2.5)
        assert laser.status()["power_setpoint_mw"] == 2.5
        sent = list(laser.sent)
        with pytest.raises(ValueError, match="maximum"):
            laser.set_power_mw(6.0)
        with pytest.raises(ValueError):
            laser.set_power_mw(-1)
        assert laser.sent == sent
    finally:
        laser.close()


def test_emission_needs_digital_mode_interlock_and_no_fault():
    for sim, words in (
        ({"sim_mode": "CWP"}, "Digital"),
        ({"sim_interlock_ok": False}, "interlock"),
        ({"sim_fault": "code 0x4"}, "fault"),
    ):
        laser = open_simulated(**sim)
        try:
            with pytest.raises(RuntimeError, match=words):
                laser.set_emission(True)
            assert words in laser.gate_allowed()
            assert ("emission", True) not in laser.sent
        finally:
            laser.close()

    laser = open_simulated()
    try:
        laser.set_emission(True)
        assert laser.sim_emission
        laser.close()
        assert not laser.sim_emission  # close switches the emission off
    finally:
        laser.close()


def test_a_lost_link_is_reported_and_blocks_the_gate():
    laser = open_simulated()
    board = create_board({"board": "simulated", "laser_gate_line": "port0/line0"})
    board.gate_check = laser.gate_allowed
    board.open()
    try:
        board.set_laser(True)
        board.set_laser(False)
        laser.sim_broken = True
        with pytest.raises(RuntimeError):
            laser.set_power_mw(1.0)
        assert laser.take_new_error() and not laser.take_new_error()
        status = laser.status()
        assert not status["connected"] and status["error"]
        with pytest.raises(RuntimeError, match="not connected"):
            board.set_laser(True)
        assert not board.laser_on
        laser.make_safe()  # never raises, even without a link
    finally:
        board.close()
        laser.close()


def test_no_laser_allows_the_gate_and_refuses_usb_commands():
    laser = create_laser({"laser": "none"})
    assert isinstance(laser, NoLaser)
    laser.open()
    assert laser.gate_allowed() == ""
    assert laser.status()["laser"] == "none"
    with pytest.raises(RuntimeError):
        laser.set_emission(True)
    laser.set_emission(False)
    laser.close()


# --- the OBIS against a fake serial port ---------------------------------------


class FakeObisPort:
    """Answers like an OBIS: value lines, then OK; ERR-100 for unknown commands."""

    def __init__(self, *arguments, **keywords):
        self.state = {
            "SOUR:AM:STAT": "ON",
            "SOUR:POW:LEV:IMM:AMPL": "0.0500",
            "SOUR:POW:LEV": "0.0000",
            "SOUR:POW:LIM:HIGH": "1.000E-01",
            "SOUR:POW:LIM:LOW": "0.00030",
            "SOUR:AM:SOUR": "DIGITAL",
            "SYST:AUT": "OFF",
            "SYST:LOCK": "ON",
            "SYST:FAUL": "00000000",
        }
        self.identity = "Coherent, Inc - OBIS 473nm LX 100mW - V1.0 - Jan 1 2020"
        self.written = []
        self.answers = []
        self.silent = False  # True: answers nothing, as if the cable was pulled
        FakeObisPort.last = self

    def write(self, data):
        text = data.decode("ascii").strip()
        self.written.append(text)
        if self.silent:
            return
        if text == "SYST:COMM:HAND ON":
            self.answers += ["OK"]
        elif text == "*IDN?":
            self.answers += [self.identity, "OK"]
        elif text.endswith("?") and text[:-1] in self.state:
            self.answers += [self.state[text[:-1]], "OK"]
        elif " " in text and text.split(" ")[0] in self.state:
            name, value = text.split(" ", 1)
            self.state[name] = value
            self.answers += ["OK"]
        else:
            self.answers += ["ERR-100"]
        self.answers += ["> "] if text == "*IDN?" else []  # a prompt line, to be ignored

    def readline(self):
        if not self.answers:
            return b""  # timeout
        return (self.answers.pop(0) + "\r\n").encode("ascii")

    def reset_input_buffer(self):
        self.answers = []

    def close(self):
        pass


@pytest.fixture
def fake_serial(monkeypatch):
    serial = pytest.importorskip("serial")
    monkeypatch.setattr(serial, "Serial", FakeObisPort)
    monkeypatch.setattr(laser_module.time, "sleep", lambda seconds: None)
    return FakeObisPort


def test_obis_commands_and_units(fake_serial):
    laser = ObisLaser({"laser": "obis", "laser_port": "COM9", "laser_max_power_mw": 10.0})
    laser.open()
    try:
        port = fake_serial.last
        # Emission off first, then the 50 mW setting is lowered to the 10 mW maximum.
        assert port.written.index("SOUR:AM:STAT OFF") < port.written.index("SOUR:POW:LEV:IMM:AMPL 0.010000")
        status = laser.status()
        assert status["connected"] and status["mode_ok"] and status["interlock_ok"] and status["fault"] == ""
        assert status["power_setpoint_mw"] == pytest.approx(10.0)
        assert status["max_power_mw"] == pytest.approx(10.0)
        laser.set_power_mw(2.0)
        assert port.state["SOUR:POW:LEV:IMM:AMPL"] == "0.002000"
        laser.set_emission(True)
        assert port.state["SOUR:AM:STAT"] == "ON"
    finally:
        laser.close()
    assert port.state["SOUR:AM:STAT"] == "OFF"


def test_obis_refuses_other_devices_and_reports_errors(fake_serial, monkeypatch):
    class OtherDevice(FakeObisPort):
        def __init__(self, *arguments, **keywords):
            super().__init__()
            self.identity = "Some other instrument"

    serial = pytest.importorskip("serial")
    monkeypatch.setattr(serial, "Serial", OtherDevice)
    laser = ObisLaser({"laser": "obis", "laser_port": "COM9"})
    with pytest.raises(RuntimeError, match="not an OBIS"):
        laser.open()
    assert OtherDevice.last.written == ["*IDN?"]  # only asked, nothing changed on it
    laser.close()

    monkeypatch.setattr(serial, "Serial", FakeObisPort)
    laser = ObisLaser({"laser": "obis", "laser_port": "COM9", "laser_max_power_mw": 10.0})
    laser.open()
    try:
        # Below the laser's own minimum: refused before anything is sent.
        with pytest.raises(ValueError, match="minimum"):
            laser.set_power_mw(0.1)
        # A command the laser refuses (ERR) is reported, but the link stays.
        FakeObisPort.last.state.pop("SOUR:POW:LEV:IMM:AMPL")  # now answered with ERR-100
        with pytest.raises(RuntimeError, match="ERR-100"):
            laser.set_power_mw(1.0)
        assert laser.status()["connected"] and not laser.take_new_error()
        # No answer at all: the link counts as lost and the gate must close.
        FakeObisPort.last.silent = True
        with pytest.raises(RuntimeError, match="did not answer"):
            laser.set_emission(True)
        status = laser.status()
        assert not status["connected"] and laser.take_new_error()
        assert "not connected" in laser.gate_allowed()
    finally:
        laser.close()


def test_obis_fault_word_and_mode_names(fake_serial):
    laser = ObisLaser({"laser": "obis", "laser_port": "COM9", "laser_max_power_mw": 10.0})
    laser.open()
    try:
        port = fake_serial.last
        for mode, ok in (("DIGSO", True), ("DIGITAL", True), ("CWP", False), ("ANALOG", False)):
            laser.mode = mode
            assert laser.status()["mode_ok"] == ok
        port.state["SYST:FAUL"] = "00000003"
        assert laser._hw_fault() == "code 00000003"
        port.state["SYST:FAUL"] = "00000000"
        assert laser._hw_fault() == ""
    finally:
        laser.close()


def test_emergency_off_without_the_acquisition_process(fake_serial):
    message = laser_module.emergency_off({"laser": "obis", "laser_port": "COM9"})
    assert "switched off" in message
    assert fake_serial.last.state["SOUR:AM:STAT"] == "OFF"
    assert laser_module.emergency_off({"laser": "none"}) == ""
    from fiberquest.engine.daq import emergency_gate_off

    assert emergency_gate_off({"board": "simulated", "laser_gate_line": "port0/line0"}) == ""


def test_obis_without_a_port_reports_why():
    laser = ObisLaser({"laser": "obis", "laser_port": ""})
    with pytest.raises(RuntimeError, match="COM port"):
        laser.open()
    laser.close()
