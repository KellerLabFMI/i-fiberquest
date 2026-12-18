"""Check the OBIS USB link on the rig before FiberQuest controls the laser.

Lists the COM ports, then sends only questions to the laser on the given port
and prints its raw answers. Nothing is changed on the laser: no power, no
emission, no mode. Close OBIS Connection first (it would hold the port).

    uv run python -m fiberquest.engine.obis_check            # list the COM ports
    uv run python -m fiberquest.engine.obis_check COM5       # ask the laser on COM5

Send the printed text to whoever works on engine/laser.py: it shows whether
the command table in ObisLaser.COMMANDS and the reading of the answers are right.
"""

import sys
import time

# Questions only. The first column is what the answer is used for in FiberQuest.
QUESTIONS = [
    ("identity (must contain OBIS)", "*IDN?"),
    ("emission (ON/OFF)", "SOUR:AM:STAT?"),
    ("mode (FiberQuest accepts DIGITAL or DIGSO)", "SOUR:AM:SOUR?"),
    ("power setting (W)", "SOUR:POW:LEV:IMM:AMPL?"),
    ("measured output power (W)", "SOUR:POW:LEV?"),
    ("highest power (W)", "SOUR:POW:LIM:HIGH?"),
    ("lowest power (W)", "SOUR:POW:LIM:LOW?"),
    ("nominal power (W)", "SOUR:POW:NOM?"),
    ("interlock (FiberQuest reads ON as closed)", "SYST:LOCK?"),
    ("faults (hex word, 00000000 = none)", "SYST:FAUL?"),
    ("status bits", "SYST:STAT?"),
    ("auto-start (should be OFF)", "SYST:AUT?"),
    ("CDRH start delay (ON/OFF)", "SYST:CDRH?"),
    ("handshake (ON/OFF)", "SYST:COMM:HAND?"),
    ("prompt (ON/OFF)", "SYST:COMM:PROM?"),
]


def list_ports():
    from serial.tools import list_ports as serial_list_ports

    ports = list(serial_list_ports.comports())
    if not ports:
        print("No COM ports found. Is the OBIS USB cable plugged in, and its driver installed?")
    for port in ports:
        print(f"{port.device}: {port.description} (hardware id {port.hwid})")


def read_all_lines(port, wait_s=0.5):
    """Everything the laser sends within wait_s, as a list of lines."""
    lines = []
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        raw = port.readline()
        if raw:
            lines.append(raw.decode("ascii", errors="replace").strip())
            end = time.monotonic() + 0.1  # a little longer, in case more lines follow
    return lines


def ask_laser(port_name):
    import serial

    with serial.Serial(port_name, 115200, timeout=0.1, write_timeout=0.5) as port:
        port.reset_input_buffer()
        for purpose, question in QUESTIONS:
            port.write((question + "\r\n").encode("ascii"))
            answer = read_all_lines(port)
            print(f"{question:<26} {purpose:<40} -> {answer}")


def main():
    print("COM ports:")
    list_ports()
    if len(sys.argv) > 1:
        print(f"\nQuestions to {sys.argv[1]} (nothing is changed on the laser):")
        ask_laser(sys.argv[1])


if __name__ == "__main__":
    main()
