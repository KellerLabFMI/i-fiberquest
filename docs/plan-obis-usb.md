# Plan: OBIS laser control over USB

Status: draft for review, 18 December 2026.

## Goal

FiberQuest connects to the Coherent OBIS LX 473 nm over its USB cable (a virtual
COM port), shows a real connection status in the Hardware group, reads and
sets the laser power, and switches the laser emission on and off. The timing
stays with the TTL gate from the NI board (USB-6321, port0 line): USB is slow
and not timed, so it is only used between trials.

The laser is in Digital:Power mode with blanking on: with emission on, light
comes out at the set power only while the gate input is high.

## What already exists

- `engine/daq.py`: `Board` with the gate line (`set_laser`, `make_safe`), a
  simulated and an NI board. Lives in the acquisition process.
- `engine/engine_process.py`: commands from the window go to `targets[name]`
  in the acquisition process; `make_safe` is routed specially; on close or when
  the window disappears the board is made safe.
- `gui/main_window.py`: Hardware group with a grey OBIS dot; Laser group with
  the gate toggle and Park.
- Config: block `hardware` in `config/fiberquest.yaml`, settings defined in
  `daq.HARDWARE_DEFAULTS` and shown by `list_hardware_settings(group=...)`.

## Design

### 1. New module `engine/laser.py` (no Qt)

Same pattern as `daq.py`: one base class with the safety rules, one simulated
and one real laser.

```
LASER_NAMES = ["none", "simulated", "obis"]

class Laser:
    open()            # connect, read identity and limits, emission off
    close()           # emission off, release the port; safe to call twice
    make_safe()       # emission off; never raises
    set_emission(on)  # SOUR:AM:STAT ON/OFF (refused if not ready, see below)
    set_power_mw(mw)  # refused above max_power_mw (config) or the laser's own limit
    status()          # dict, see below
    _hw_*             # written by each laser
class NoLaser(Laser)         # "none": nothing connected, status says so
class SimulatedLaser(Laser)
class ObisLaser(Laser)       # pyserial
create_laser(hardware)
```

`status()` returns: `name`, `connected`, `error`, `model`, `serial`,
`emission_on`, `power_setpoint_mw`, `power_output_mw`, `max_power_mw`
(the lower of the config limit and the laser's own maximum), `mode`
(as the laser reports it), `mode_ok` (external digital), `interlock_ok`,
`fault` (text, empty if none). It reads the laser at most once per second and
otherwise returns the last values, so the window's polling costs nothing.

### 2. OBIS commands (to be checked against the manual)

Text commands ending in CR LF; each answer ends with `OK` or `ERR-<n>`.
All strings are in one table at the top of `ObisLaser`, so a correction from
the manual is a one-line change.

| Purpose | Command | Answer |
|---|---|---|
| Identity | `*IDN?` | `Coherent, Inc - OBIS 473nm LX 100mW - ...` |
| Model | `SYST:INF:MOD?` | |
| Serial number | `SYST:INF:SNUM?` | |
| Laser's own max power | `SOUR:POW:LIM:HIGH?` | watts |
| Set power | `SOUR:POW:LEV:IMM:AMPL <W>` | |
| Power setpoint | `SOUR:POW:LEV:IMM:AMPL?` | watts |
| Output power | `SOUR:POW:LEV?` | watts |
| Emission on/off | `SOUR:AM:STAT ON` / `OFF` | |
| Emission state | `SOUR:AM:STAT?` | `ON` / `OFF` |
| Mode | `SOUR:AM:SOUR?` | `DIGITAL`, `CWP`, ... |
| Interlock | `SYST:LOCK?` | `ON` / `OFF` |
| Faults | `SYST:FAUL?` | hex code, 0 = none |

Serial: 115200 baud, 8N1, read timeout 0.5 s. A timeout or `ERR-` counts as a
failed command: the laser is reported as not connected with the reason, and
the window shows it.

### 3. Mode and blanking are checked, not changed

On open FiberQuest reads the mode. If it is not external digital, `mode_ok` is
false, the Hardware note says so, and `set_emission(True)` is refused with
"The OBIS is in <mode> mode; set it to Digital in OBIS Connection". FiberQuest
does not change the mode itself, because the gate timing relies on it and a
wrong mode would put out continuous light. (Alternative: set it on open with
`SOUR:AM:EXT DIG`. See question B.)

### 4. Safety

- `max_power_mw` lives in the config file only (`hardware.laser_max_power_mw`,
  default 1 mW, a low value until set on purpose). The settings window shows it
  but cannot change it. `set_power_mw` refuses any value above it; values are
  never silently clipped.
- Emission is switched off over USB: on open, on close of the app, when the
  window disappears, when the laser settings change, and after any laser error.
- The gate stays the fast safety switch: Stop, end of Live, end of an
  experiment and any board error close the gate as today.
- Emission on is refused while the interlock is open or a fault is reported.
- Power cannot be changed while a recording runs (power changes only between
  trials; protocols will set it between trials later).
- If the USB link is lost, the gate still works; the laser is shown red and
  the gate button keeps working, so light can still be stopped.

### 5. Process and connection

- The laser object lives in the acquisition process next to the board
  (`targets["laser"]`), so that the safety steps there (window gone, close,
  errors) also reach it. `RemoteLaser` in `engine_process.py` forwards
  `set_emission`, `set_power_mw`, `make_safe`, `status`, `configure`.
- The engine `make_safe` (window gone, close) calls board then laser. The
  window's Stop and end of experiment call only the board (gate), see question A.
- A laser that cannot be opened does not stop the camera or the board.
- Serial reads happen in the command loop thread of the acquisition process,
  not in the acquisition or writer threads; pyserial releases the interpreter
  lock while waiting, so frames are not delayed. Timeout 0.5 s per command
  keeps one call well under the 30 s answer timeout.

### 6. Settings (`hardware` block, tab "Opto laser")

| Name | Default | Shown in window |
|---|---|---|
| `laser` | `none` | dropdown in the Hardware group (None, Simulated, OBIS) |
| `laser_port` | `""` | text, e.g. `COM5` |
| `laser_max_power_mw` | `1.0` | read only |
| `laser_gate_line` | `""` | as today |

The settings live in `HARDWARE_DEFAULTS` of `daq.py` so the existing config
and settings code keep working; `laser.py` reads the ones it needs.

### 7. Window

- Hardware group: the OBIS line gets a dropdown like the DAQ one and a real
  green/red dot; the tooltip has model, serial and the reason when red.
- Laser group:
  - "Laser emission" toggle (USB) next to the existing "Laser gate" toggle.
  - Power: a spin box in mW (max = `max_power_mw`) and a "Set" button;
    beside it the output power the laser reports.
  - A one-line note when something is wrong: no USB link, wrong mode,
    interlock open, fault.
- Rescue window: one line with emission and gate state (spec 7.1 asks for it).

### 8. Check script for the rig

`src/fiberquest/engine/obis_check.py` (`python -m fiberquest.engine.obis_check COM5`): lists the COM ports with their descriptions, then on
the given port sends only queries (identity, mode, power, limits, interlock,
faults) and prints the raw answers. Nothing is changed on the laser. Leonardo
runs it once to confirm the command table before the app talks to the laser.

### 9. Dependencies, tests, docs

- `uv add pyserial`.
- `tests/test_laser.py`: simulated laser; `ObisLaser` against a fake serial
  port with scripted answers (command strings, W/mW conversion, refusal above
  the limit, timeout and `ERR-` handling, `make_safe` never raises, emission
  off on open and close).
- `tests/test_engine_process.py`: laser commands across the process; laser
  off when the window disappears.
- Spec: section 7 (Hardware and Laser groups), open point 11.2 marked decided.

## Questions for Leonardo

A. On Stop / end of Live / end of an experiment: close only the gate (as now),
   or also switch emission off over USB? Recommended: gate only, because
   emission off and on again may cost the OBIS start-up delay each time;
   emission goes off on close, error and window loss.
B. Mode: only check it and refuse emission if not Digital (recommended), or
   set it to Digital on connect?
C. Starting value of `laser_max_power_mw` (proposed 1 mW until set on
   purpose).

## Changes after design review 1

1. On open: emission off, then read the setpoint; if it is above
   `laser_max_power_mw`, write the max and read it back. Until the laser has
   passed these checks, the engine refuses to open the gate (`Board.set_laser(True)`
   goes through a laser check in the acquisition process, not only in the window).
   With laser "none" the gate works as today.
2. One small thread in the acquisition process owns the serial port behind a
   lock and refreshes a cache once per second (emission, interlock, faults).
   `status()` only reads the cache. At the first timeout the laser is marked
   not connected; a new connection is tried at most every 5 s. Commands
   from the window take the lock, so Stop never waits behind several timeouts.
3. The window calls a Qt-free `emergency_off(hardware)` when the acquisition
   process has died: it opens the COM port, sends emission off, and writes the
   gate line low.
4. Any laser error runs the engine `make_safe` (gate first, then emission).
   In the final cleanup, `laser.close()` is in its own `finally`.
5. Own reconfigure path `configure_laser`, called only when `laser`,
   `laser_port` or the max change. `laser.make_safe` from the window is routed to
   the engine `make_safe`.
6. Power changes are refused while the gate is open (instead of "while recording"),
   so protocols can change power between trials.
7. Reading: queries answer a value line then `OK`; read until `OK` or `ERR-n`.
   Output power is shown as "measured (only while the gate is open)".
   After emission on the status shows "starting" until the laser reports on.
   Auto-start ON gives a warning. The check script also reads `SYST:CDRH?`,
   `SYST:AUT?`, `SYST:LOCK?` and `SYST:FAUL?`, to confirm their answers.
8. `*IDN?` must contain "OBIS" before any set command is sent; a port in use
   gives "port in use (is OBIS Connection open?)".
9. Identity from `*IDN?` only. Mode and limits read once at open.
10. `laser_max_power_mw` is the laser setpoint, not the power at the fiber tip.
11. The max is edited in the file while FiberQuest is closed (the app writes the
    config from memory); noted in the file header.

## Changes after code review 2 and the OBIS manual (18 December 2026)

- Manual: the fault word is hexadecimal without "0x" (`00000003`); the Digital
  modes are DIGITAL ("Digital:Current") and DIGSO ("Digital:Power", with power
  feedback); both count as gated. Errors are `ERR<n>`. Blanking applies to
  Analog modulation only, so it does not matter for Digital mode.
- `*IDN?` is asked first and checked for "OBIS" before any setting command.
- A command the laser refuses (`ERR`) is reported but does not drop the link;
  no answer at all does. The lowest power (`SOUR:POW:LIM:LOW?`) is checked too.
- The max is compared exactly (no tolerance on values sent).
- The lost-link flag is a `threading.Event`, so it cannot be lost between threads.
- Window: emission shows "unknown" without a link; the power box starts at the
  laser's setting; after the acquisition process dies every control that talks
  to it is disabled, except the camera dropdown.
- Not covered by automatic tests: a laser error inside the acquisition process
  closing the gate, and emission off when the window disappears (both read in
  the code; to be tried on the rig).
