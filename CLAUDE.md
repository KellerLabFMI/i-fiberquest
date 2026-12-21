# FiberQuest

Acquisition software for the multisite fiber photometry setup with optogenetic stimulation (MAP).
It records the fiber bundle with a camera, records aux signals with an NI board, aims a 473 nm laser at one fiber at a time with galvos, and shows live traces.
It must be reliable and simple to change. It does not need to look fancy.

The full specification is in `docs/specification.md`. Read the relevant section before working on a module. When a decision changes, update that file.

## Environment

- uv manages the environment. Python version is pinned in `.python-version` (3.13).
- Set up: `uv sync` (add `--extra hardware` on the rig to get PyVCAM).
- Run: `uv run python ...`, tests: `uv run pytest`.
- Add packages with `uv add <name>`. Do not use `pip install` or conda directly.
- If conda is ever needed: conda-forge or bioconda only, never the `defaults` channel (lab has no license).
- PyVCAM is on PyPI and needs the Photometrics PVCAM runtime installed on the computer. `nidaqmx` needs the NI-DAQmx driver.

## Architecture

- `src/fiberquest/engine/`: plain Python, **no Qt imports**. Must work from a script without the GUI.
  Modules: `camera`, `daq`, `laser`, `protocol`, `calibration`, `recording`, `traces`, `files`.
  `daq` holds the board for the galvo mirrors and the laser gate; `waveforms` the standard galvo waveforms.
- `src/fiberquest/gui/`: PyQt6 + pyqtgraph. Only shows engine data and sends commands to the engine.
- `labstyle/`: the lab GUI style, an unchanged copy. Never edit it; a new version replaces the whole folder.
- Every device (camera, board, laser) has one common interface plus a simulated version, so the code runs and is tested away from the rig.
- The camera settings form is built from the settings list the camera module reports. A new camera needs no GUI change.
- All settings live in text configuration files.

## Hardware

Photometrics Prime 95B (PyVCAM, triggered by the NI board), Thorlabs GVS002 galvos (2 analog outputs), Coherent OBIS LX 473 nm (gate from NI board, power over USB or analog), NI board via `nidaqmx` (model still open, X Series proposed). See spec section 3.

## Rules

- The NI board is the master clock. The same board sends camera triggers and records aux, so movie and aux share one clock.
- Writing the movie, writing aux and updating the display are three independent jobs. Only the display may skip data.
- Raw data first: the camera and the file writing run in their own process (`engine/engine_process.py`). The GUI talks to it through `EngineProcess` and never touches the camera directly. Nothing the GUI does may be able to slow acquisition or saving.
- Laser pulses go only in the dark gap of each frame. Refuse to start if exposure + readout + pulse do not fit. Details: `.claude/rules/timing-and-safety.md`.
- Laser off on stop, on close, and on any error. Never exceed the max power from the config file.
- Files must stay valid if a recording is stopped early.
- Output file formats (`.pid`, `.pii`, `.lvd`, `.ach`, stackID): `.claude/rules/file-formats.md`.

## GUI style

This GUI follows the Keller lab GUI guidelines v1.0.0 (https://github.com/KellerLabFMI/i-gui-guidelines). Spec section 8.14 lists how.

- All looks come from `labstyle` (`set_kind`, `set_state`, `icon`, `Panel`, `StatusDot`, `ProblemStrip`, `COLOR`, `SIZE`). No color codes, `setStyleSheet` or `QFont(` in `src/fiberquest`; `tests/test_gui_style.py` checks this.
- Icons are Phosphor, regular weight, through `icon()` of `gui/parts.py`. It finds the icons of `labstyle` and the extra ones in `gui/icons`. A new icon goes into `gui/icons`, never into `labstyle`.
- Shared helpers for the views (label above a field, readout rows, pens) are in `gui/parts.py`.
- An error that appears by itself goes to the problem strip (`window.problems.add`). An error that answers a click may be a dialog.

## Code style

- Simple and readable over short and clever. Use the standard library, numpy and the vendor wrappers before writing your own helpers.
- Plain language in comments, docs and messages.

## Build order

1. Engine skeleton with simulated camera, board and laser
2. File writing and a check that MATLAB `load_wid_data` reads a `.pid` file
3. Real camera with triggered acquisition; real board with aux recording
4. GUI: live preview, ROIs, camera settings
5. GUI: main view with live traces; baseline-only recordings
6. Galvo and laser calibration screens
7. Protocols: file format, editor, trial order, timed stimulation
8. Stimulation response preview

Open points are listed in spec section 11. Do not decide them silently; ask.
