# MAP acquisition software: specification

Version 0.1, 14 December 2026. Written from the planning discussion with Leonardo.

Items marked **Decided** were stated by Leonardo. Items marked **Proposed** are suggestions that still need a yes or no. Section 11 lists the open points.

---

## 1. Purpose

Software to run the multisite fiber photometry setup with optogenetic stimulation:

- record the fiber bundle with the camera and save the raw movie
- record auxiliary analog signals with the NI board
- aim a laser at one fiber at a time with the galvos and deliver timed light pulses
- show live traces and stimulation responses during the recording

The software does not have to look fancy. It has to be reliable and simple to change.

## 2. Summary of decisions

| Topic | Decision | Status |
|---|---|---|
| Language and GUI | Python, PyQt6, pyqtgraph for images and plots | Decided (PyQt6), Proposed (pyqtgraph) |
| GUI and engine | Kept separate; engine works without the GUI | Decided |
| Camera code | Separate module, so another camera can be added later | Decided |
| Galvo control | NI board through the Python NI-DAQmx wrapper (`nidaqmx`) | Decided |
| Master clock | The NI board times everything | Decided |
| Computers | One computer for movie, aux and display | Proposed |
| Main outputs | Raw movie + aux file per recording | Decided |
| Movie format | BigTIFF, one page per frame, `<name>.tif`, with a short JSON header (technique, fps, start time). Section 6.1 | Decided 21 Dec 2026 |
| Configuration file | HDF5, `<name>_config.h5`: all settings and everything else that describes the recording. Section 6.2 | Decided 21 Dec 2026 |
| Aux format | HDF5, `<name>_aux.h5`: every signal with a description, a unit and a sampling rate. 10 kHz, up to about 10 channels from the NI board (not built). Section 6.3 | Decided 21 Dec 2026 |
| File names | Lab naming with a stackID read from a shared text file | Decided |
| Recording | One continuous movie per recording | Decided |
| Session length | 5 to 15 minutes | Decided |
| Fiber layout | 2D layout must stay possible (both galvo axes used) | Decided |
| Laser power | Changes only between trials | Decided |
| Protocols | External text files, imported and edited in the GUI | Decided |
| Trial order | Block randomization done by the software | Decided |
| Closed loop | None; stimulation never depends on behavior | Decided |
| Second LED / interleaved frames | Not planned | Decided |
| Lab metafile pipeline | Files do not need to fit it directly | Decided |
| Power meter | Values typed in by hand | Decided |
| Mouse, drug, session info | Recorded separately, not in this software | Decided |
| NI board model | NI PCIe-6321 with a BNC-2090A breakout (17 December 2026) | Decided |

## 3. Hardware

| Device | Role | Control |
|---|---|---|
| Photometrics Prime 95B | Imaging camera | Vendor Python wrapper (PyVCAM), triggered by the NI board |
| Thorlabs GVS002 galvos | Aim the laser at a fiber | 2 analog outputs |
| Coherent OBIS LX 473 nm | Stimulation light | Gate signal from the NI board; power over USB or analog input |
| LED (565 or 590 nm) | Excitation light | Open (see section 11) |
| NI board | Clock, outputs, aux inputs | `nidaqmx` |
| Eye camera | Pupil | Its strobe is recorded as an aux channel |
| Treadmill | Running | Recorded as an aux channel |

### 3.1 NI board

The USB-6211 has 2 analog outputs, 2 counters and digital lines that are not hardware-timed. With both analog outputs on the galvos, it cannot time the laser gate on selected frames in a clean way.

**Proposed:** a board with hardware-timed digital outputs (NI X Series, for example USB-6343: 32 analog inputs, 4 analog outputs, 48 digital lines, 4 counters). Then one clock drives everything:

| Signal | Line type |
|---|---|
| Galvo X | Analog output |
| Galvo Y | Analog output |
| Laser power (optional) | Analog output |
| Camera trigger | Timed digital output |
| Laser gate | Timed digital output |
| All aux channels | Analog inputs |

A smaller X Series board with 2 analog outputs also works; laser power is then set over USB between trials.

### 3.2 Aux channels (about 10, all at 10 kHz)

| Channel | Source |
|---|---|
| Camera trigger | Copy of the signal sent to the camera |
| Camera exposure | "Expose out" signal from the camera |
| Laser gate | Copy of the gate signal |
| Galvo X command | Copy of the analog output |
| Galvo Y command | Copy of the analog output |
| Running | Treadmill |
| Eye camera strobe | Eye camera |
| Spare channels | Other behavior signals |

### 3.3 Prime 95B: what the manual says (read 15 December 2026)

Source: Prime 95B manual (2019 edition) and the PyVCAM 2.3.2 source. Nothing here has been tried on the camera yet.

- **Speed.** 16-bit mode ("Combined Gain") reads one row in 20 us: 1200 rows take 24 ms, so at most 41 frames per second at full frame. 12-bit mode reads in half the time (12.5 ms, 80 frames per second) but has about ten times less well depth. Only the number of rows matters for speed; columns are free. 2x2 binning is a sum made after readout and does not make the camera faster.
- **50 Hz needs fewer rows.** With exposure + rows x row time + dark gap <= 20 ms and a 5 ms dark gap: 16-bit allows about 500 rows at 5 ms exposure or 250 rows at 10 ms; 12-bit allows about 960 or 480 rows. Full frame at 50 Hz in 16-bit is not possible.
- **Trigger.** "Edge Mode": each rising edge starts one frame, exposure time set in software. This is the mode for experiments. The manual does not give the minimum trigger pulse width or the trigger delay; measure them on the rig.
- **Expose out.** With "Any Row" the signal is high while any row is exposing, which is exposure + rows x row time. Low means the sensor is dark, so this is the signal for placing laser pulses. The expose-out mode also changes when the camera accepts the next trigger.
- **Frame metadata.** The camera can send a frame number and timestamps (about 20 us accurate) next to each image without changing pixels. FiberQuest turns this on and writes it to the group `/frames` of `<name>_aux.h5`.
- **Processing that changes pixels.** Despeckle filters are on by factory default; PrimeEnhance (denoising) and PrimeLocate also change the data. **Decided:** raw data only. FiberQuest switches every such feature off at each camera start, writes what it did to the `_config.h5` (`post_processing`), and refuses to start if one stays on. The factory per-pixel gain and offset correction cannot be switched off.
- **Lost frames.** PyVCAM silently throws away the oldest frame when its buffer is full. FiberQuest uses a large buffer (up to 500 frames or about 1 GB) and counts every gap in the driver's frame count as dropped frames.
- **Connection.** PCIe is the safer choice. On USB 3 the camera needs its own port with no hub.

**Decided by Leonardo, 15 December 2026:** 16-bit mode, with about 200 rows in experiments. All on-camera processing off. If a frame is lost during an experiment, continue and flag it. USB 3 for now, PCIe if needed. Expose out "Any Row", recorded as an aux channel.

Still open: section 11, points 18 and 19.

### 3.4 Prime 95B: first run on the rig (15 Dec 2026)

- Default camera settings are the ones used in Teledyne Beacon on the rig: port 0 (CMOS), speed 1 (100 MHz), gain 1 (HDR, 16 bit), exposure 5 ms, region x 300, y 300, 600 x 600, binning 1, expose out Any Row, clearing Never, all despeckle filters off. Beacon shows ADC offset 100; FiberQuest reads it from the camera for the "Bias offset" setting. The temperature setpoint (-10 in Beacon) is not set by FiberQuest.
- The first live run stopped with "Acquisition not active" (PyVCAM reports this when PVCAM says the camera is idle). Cause not known yet. `uv run python -m fiberquest.engine.camera_check` runs a live acquisition step by step, adding one FiberQuest setting at a time, and writes `logs/camera_check.txt`.
- Result of the step by step check on the rig (PyVCAM 2.3.2, PVCAM 3.10.2, firmware 20.31, chip GS144BSI): every single FiberQuest setting works. The cause of the failure was that FiberQuest asked the camera for its readout time right after the start: that stops the acquisition at once (confirmed on the rig). **Rule: ask nothing from the camera while an acquisition runs, except frames.** Read before the start, the readout time is wrong (0.041 ms for 600 rows), so FiberQuest computes it: rows x 20.56 us in 16 bit (measured: 12.336 ms for 600 rows), rows x 10.42 us in 12 bit (from the manual, not measured). Binning does not shorten it.
- Camera region (decided 15 Dec 2026): the user sets only width and height. The region is always in the middle of the sensor, because the centre of the field of view is the best part. ROI x and y are computed (corner on an even pixel), not shown in the settings window, and still written to the `_config.h5`. Fiber ROI positions are in pixels of the image, so when the region or the binning is changed in the Camera settings window, the GUI moves the fiber ROIs to stay on the same place of the sensor. Open: fiber set files hold image pixels of the region in use when they were saved; a set saved with one region is wrong with another (see section 11).
- Readout port, speed and gain are fixed to port 0, speed 1, gain 1: the only combination with 16 bit on this camera. They are not shown in the settings window and are still written to the `_config.h5`.
- Cooling (decided 15 Dec 2026, not tested on the camera yet): fan speed (High, Medium, Low) and sensor temperature setpoint are camera settings in the Camera settings window, default fan Medium and 0 °C. The camera's fan choice "Off" is not offered, because it is only for liquid cooling. Both are sent to the camera when it is opened, when the setting is changed and before every start, always while the camera is stopped. The window also shows the sensor temperature, read only while stopped. Fan speed, setpoint and the temperature at the start are written to the `_config.h5` with the other settings. Keep one setpoint across sessions, so the dark signal stays the same.
- Status on 15 Dec 2026: live view with the internal trigger works in the app on the rig. Not tested on the camera yet: recording to disk, and everything with the external (NI board) trigger.
- The camera opens at port 0, speed 0 (12 bit), clearing Pre-Exposure. Speed 0 offers gains 1 to 3 (Full well, Balanced, Sensitivity; 12 bit); speed 1 offers only gain 1 (HDR, 16 bit). Binning 1 and 2. Exposure modes: Internal Trigger, Edge Trigger, Trigger first.
- Measured frame rates, 5 ms exposure, 16 bit: full frame 12.6 Hz with clearing Pre-Exposure and 33.7 Hz with clearing Never; 600 rows with clearing Never 57.7 Hz (5 ms + 12 ms readout, so 20 us per row holds). Clearing Never matters a lot for speed.
- The acquisition process writes `logs/fiberquest_engine.log`: camera settings at every start and every error with full details.

## 4. Timing

- Frame rate target: about 50 Hz (20 ms per frame). Exposure adjustable.
- Each frame period contains: exposure, readout, then a dark gap.
- Laser pulses (2 to 5 ms) are placed only in the dark gap, so they never overlap the exposure or readout.
- Because of this, pulse rates within a train are the frame rate or the frame rate divided by a whole number.
- The galvos move only between trials, and rest on a "park" position away from all fibers when no stimulation is planned.
- Before a recording starts, the software calculates exposure + readout + pulse width from the camera's reported readout time. It refuses to start if they do not fit in the frame period.
- The board that sends the camera triggers also records the aux channels, so the movie and the aux file share one clock.

### 4.1 Experiment recipe (Decided, 18 December 2026; built in the app except the board trigger)

Every experiment is recorded the same way, so recordings stay comparable. There is one recipe and nothing to choose.

| Part of the 20 ms frame | Time |
|---|---|
| Exposure | 11 ms |
| Readout, 160 rows x 20.56 us | 3.3 ms |
| Laser pulse | 5 ms |
| Spare | 0.7 ms |

- Frame rate 50 Hz, region 160 rows x 400 columns in the middle of the sensor, exposure 11 ms (the longest that fits is 11.2 ms with a 0.5 ms margin), laser pulse 5 ms.
- In an experiment the NI board triggers every frame and places the laser pulse at a fixed delay after the trigger (exposure + readout + margin).
- The recipe is a named block in the configuration file, shown on the Settings tab "Experiment acquisition" with a bar of one frame period drawn to scale. It is meant to be set once on the rig. A second named recipe can be added later without other changes.
- The left panel shows the recipe as one read-only line under the protocol dropdown, for example "50 Hz, 11 ms, 160 x 400". The values are written to the `_config.h5`.
- The check that exposure + readout + pulse + margin fit in the frame period stays as a guard at every start.
- Built (`engine/recipe.py`): the app sends exposure, frame rate and region to the camera at start and when the recipe changes; these are no longer on the Camera tab. The Settings tab shows the frame budget as one line of text; the bar drawn to scale is not built. A recipe that does not fit is refused when it is changed and at the start of an experiment.
- The simulated camera has its 9 fibers in the middle of the sensor (3 x 3, 120 px apart sideways, 50 px apart in height, radius 18 px), so the bundle fits in the recipe region.
- Live uses the same region and exposure, but the camera times itself and the board does not trigger it. So the image in Live looks like what will be recorded.

## 5. Software architecture

### 5.1 Two layers

**Engine** (plain Python package, no Qt code):

| Module | Job |
|---|---|
| `camera` | One common interface; one implementation for the Prime 95B; one simulated camera |
| `daq` | Output waveforms, aux input; one simulated board |
| `laser` | Power, on/off, safety limit; one simulated laser |
| `protocol` | Read, check and write protocol files; build the trial order |
| `calibration` | Galvo-to-pixel mapping, stimulation sites, power tables |
| `recording` | Runs a recording: starts devices, writes files, writes the trial log |
| `traces` | Mean of each ROI per frame, for display |
| `files` | StackID handling and file naming |

**GUI** (PyQt6): only shows data from the engine and sends commands to it.

The engine must be usable from a script without the GUI.

### 5.2 Rules

- Writing the movie, writing the aux data and updating the display are three independent jobs. Only the display is allowed to skip data.
- The camera settings form in the GUI is built from the list of settings that the camera module reports. A new camera then needs no GUI changes.
- Simulated devices allow development and testing away from the setup.
- All settings live in text configuration files.

### 5.3 Minimal version (December 2026)

First working version: camera, live view, ROIs, live traces and saving. No NI board, galvos or laser yet.

| Topic | Choice | Status |
|---|---|---|
| Acquisition modes | Two separate modes. "internal": the camera runs on its own clock (live view). "external": each frame is started by a trigger from the NI board (experiments). The mode is given when the camera starts; it is not a camera setting. All other camera settings are shared by both modes. The mode is written to the `_config.h5`. | Decided |
| External mode | The NI board part is not built yet. The simulated camera refuses "external"; the Prime 95B code maps it to the edge trigger mode but is untested. | Not built yet |
| Timing in this version | Live view and recordings both use the camera's internal clock, so there is no shared clock with aux signals yet. | Proposed |
| ROIs | Group `/rois` of `<name>_config.h5` (section 6.2). ROIs are circles in pixels of the saved frame. Saved fiber sets stay text files (`<set name>.csv`, header `name,x,y,radius,is_background,color,number`). | Decided 21 Dec 2026 |
| Traces | `/roi_traces/values` of `<name>_aux.h5` (section 6.3), one row per saved frame, written during the recording. Values are raw ROI means, no background subtraction. | Decided 21 Dec 2026 |
| Configuration file | `config/fiberquest.yaml` in the repository: save folder, stackID file, default camera, file prefix. Can be edited from the app; a change is used at the next recording. | Proposed |
| StackID | Local counter file (default `data/stackid.txt`) until the shared path is known. Its location is set in the configuration file. No file lock yet. | Proposed |
| Disk space check | A recording is refused with less than 5 GB free (the planned length is not known in this version). | Proposed |

### 5.4 Raw data first: the acquisition process (Decided, 15 December 2026)

Reading frames from the camera and writing them to disk must lose as few frames as possible. Everything else (image, traces, window) may lag.

- The camera and the file writing run in their own process (`engine/engine_process.py`), started by the window. The window process only sends short commands and fetches the newest frame, trace samples and status.
- The acquisition process has high priority on Windows.
- Inside it, one thread reads every frame from the camera and a second thread writes the files. Frames wait in a queue (up to about 1 GB) if the disk is briefly slow.
- If the window hangs, frames are still read and saved.
- **Decided (15 December 2026):** if the window process dies during an experiment, the acquisition process finishes the planned frames. It starts a small rescue window (`gui/rescue_window.py`) that stays on top and shows that the recording continues, frames saved out of planned, time left, dropped frames and a Stop button. The rescue window cannot be closed while the recording runs. If it disappears too, it is started again (up to 5 times); if no window can be shown, the recording still finishes. When the laser is added, the rescue window must also show the laser state.
- If the window process dies while nothing is being recorded (live view), the acquisition process closes everything and ends.
- Not built: starting FiberQuest again does not reattach to a running recording. Wait for the rescue window to finish first.
- Measured with the simulated camera at 50 Hz, full frame, 9 ROIs, while the display side was kept fully busy for 6 s: with everything in one process 26 of 300 frames were recorded; with the separate process 300 of 300.
- A script without a display can still use `Camera` and `Recorder` directly in one process.

## 6. Output files

Decided by Leonardo on 21 December 2026 and built the same day (simulated camera only). It replaces the lab formats (movie as raw binary, settings as text, aux in the lab binary format) and the separate text files for ROIs, traces, frame times, protocol and trial list.

A recording makes exactly three files. The stack ID is the file name.

| File | Content | Format |
|---|---|---|
| `S1-T<stackID>.tif` | Photometry movie | BigTIFF, one page per frame |
| `S1-T<stackID>_config.h5` | All settings and everything else that describes the recording | HDF5 |
| `S1-T<stackID>_aux.h5` | Signals recorded during the recording | HDF5 |

Why three and not one: the movie opens in Fiji, Python and MATLAB as it is, and a problem in one file cannot damage the others. The configuration file is only open for a moment at the start and at the end, so it cannot be harmed while frames are written.

### 6.1 `.tif` movie

- BigTIFF (a normal TIFF stops at 4 GB, about 30 minutes at 50 Hz and 160 x 400), unsigned 16-bit, no compression, one page per frame.
- Every frame is written as a complete page as it arrives. A copy of the file taken at any moment is a valid movie, so a recording that is stopped early or a program that dies loses no saved frame. Measured on the development computer: about 0.3 ms per frame of 160 x 400 (6.4 MB/s needed at 50 Hz), the same after 90 000 frames, and about 1.5 ms per full frame of 1200 x 1200 (118 MB/s needed at 41 Hz; whether the rig disk keeps that up for a long recording is not measured yet).
- The standard `ImageDescription` tag of the first page holds a short JSON text, so a script can tell in milliseconds how a `.tif` was recorded without reading frames:

  `{"technique": "fiber_photometry", "fps": 50.0, "acquisition_start": "2026-12-21T14:43:40.123"}`

  - `technique`: how it was recorded.
  - `fps`: frame rate in Hz.
  - `acquisition_start`: date and time the recording was started, ISO 8601, local time of the computer without a time zone (decided 21 December 2026). Taken just before the camera starts.
  - No stack ID: that is the file name.
- The standard `Software` tag holds `FiberQuest <version>`.
- No timestamps in the pixels. Frame times are in the aux file.
- In Python: `fiberquest.engine.files.read_tif_header(path)`, or `tifffile.TiffFile(path).pages[0].description`. In MATLAB: `imfinfo` or the `Tiff` class, tag `ImageDescription`.

### 6.2 `_config.h5` configuration

Written and closed before the camera starts. Opened once more at the end to add the number of frames saved.

| Where | Content |
|---|---|
| `/` attributes | `stack_name`, `technique`, `fps`, `acquisition_start`, `acquisition_end`, `trigger_mode`, `fiber_set`, `movie_file`, `aux_file`, `frames_saved`, `frames_dropped`, `finished`, `software`, `format_version`, `file_type` |
| `/camera` attributes | Camera model and every camera setting, under the names the camera uses |
| `/rois` | One dataset per column: `number`, `name`, `x`, `y`, `radius`, `is_background`, `color`. Pixels of the saved frame |
| `/settings` | The program settings (`config/fiberquest.yaml`) at the start: hardware, folders, recipe, ... |
| `/experiment_recipe` attributes | The experiment recipe in use |
| `/galvo_calibration` attributes | When a fiber scan was done: time, summary, per fiber number, name, found, x and y volts, the two fitted 2 x 3 matrices, fit error |
| `/protocol` | When a protocol runs: name, seed, number of trials, planned frames, frame length, the protocol as YAML text, and `/protocol/trials` with one dataset per column of the trial list |

`finished` is 0 until the recording was closed in the normal way; then `frames_saved` is the number of pages in the movie. True and false are written as 1 and 0 in both HDF5 files, because MATLAB reads the HDF5 true/false type as text.

### 6.3 `_aux.h5` signals

Every signal is a dataset with the attributes `description`, `unit` and `sampling_rate_hz`.

| Signal | Content |
|---|---|
| `/frames/computer_time_s` | When each frame reached the program, seconds since the first frame |
| `/frames/camera_frame_number` | The camera's own count; a jump means the camera or its driver lost frames; -1 if not reported |
| `/frames/camera_time_s` | Start of exposure on the camera clock; NaN if not reported |
| `/roi_traces/values` | Raw mean of each ROI, array (frames, ROIs), with `roi_names` and `roi_numbers` |

- Row i of each belongs to frame i of the movie.
- **Not built yet:** the signals of the NI board (section 3.2, about 10 channels at 10 kHz). They will be a group of this file, one dataset per channel, with the same three attributes plus the physical channel (for example `Dev1/ai4`). About 720 MB for 10 channels and 15 minutes as 64-bit numbers.
- The file is written about once a second while the recording runs. If the program dies, at most the last second of these signals is missing, never a frame of the movie. An error while writing this file is shown as a problem and the movie goes on. An HDF5 file that was open when the computer lost power can be unreadable; this is the reason the configuration is in its own file.

### 6.4 StackID

- A text file on the shared drive holds one number.
- At the start of a recording the software reads it, adds one, writes it back, and uses the new number.
- Several lab computers write to this file. This has not caused problems so far. **Proposed:** lock the file during read and write anyway.
- **Proposed:** if the shared drive cannot be reached, the software refuses to record and shows a clear message.

### 6.5 Checks

- Before starting: enough free disk space for the planned recording.
- After stopping: the number of saved frames equals the number of camera triggers sent; warn if not.
- Files stay valid if a recording is stopped early.
- **Proposed:** record to a local SSD, then copy to the shared drive.

## 7. Stimulation protocols

Design agreed with Leonardo on 18 December 2026. Not built yet.

- A protocol holds only the stimulation. How the camera records is fixed by the experiment recipe (section 4.1), so any protocol fits any recording.
- One YAML file per protocol in the protocol folder (chosen in Settings > General). The files can be shared and kept under source control.
- The GUI manages them like fiber sets: a dropdown, new, duplicate, save, delete, and a note "Changed, not saved".

### 7.1 Content of a protocol

- Baseline time before the first trial and after the last one, in ms.
- Number of blocks.
- A trial is: pre time, stimulation, post time. All times are typed in ms. Pre time and stimulation length are the same for every trial of the protocol. Trials are expected to be about 2 to 10 s long.
- The post time is random with a flat distribution between a minimum and a maximum. All post times are drawn before the start, so the exact length of the experiment is known and shown before it begins.
- List of conditions. A condition is: target fiber and laser power (the OBIS set power in mW). The stimulation length is not part of a condition (changed 18 December 2026).
- Option "never the same fiber twice in a row" (off by default).
- No control trials. A fiber that is not in the mouse can be stimulated instead.

The stimulation is a train of 5 ms pulses, one in the dark gap of every frame, for the given duration. The duration is rounded to a whole number of frames. The board snaps the start of the train to the next dark gap (at most one frame later) and the real times are saved. The pulse width and the pulse rate are not protocol settings.

Power is the OBIS set power, not the power at the fiber tip. A power table per fiber may come later; it would need regular calibration. The power is changed over USB during the pre time.

Example:

```yaml
name: four fibers two powers
baseline_before_ms: 30000
baseline_after_ms: 30000
blocks: 10
pre_ms: 2000
stim_ms: 1000
post_ms: {min: 3000, max: 6000}
never_same_fiber_twice: false
conditions:
  - {fiber: 1, name: V1 left,  power_mw: 1}
  - {fiber: 1, name: V1 left,  power_mw: 5}
  - {fiber: 2, name: V1 right, power_mw: 1}
```

### 7.2 Target fiber: number and name

- A condition saves both the number and the name of the fiber in the fiber set. The number is the reference, because it does not change within a set. The name is a check.
- If the name of that fiber differs when the protocol is loaded, the row is shown in amber and Experiment asks the user to confirm or fix it.
- A fiber number that does not exist in the fiber set in use is an error.

### 7.3 Trial order

- Block randomization: every block contains each condition once, in shuffled order. A new block starts only when the previous one is complete.
- The order used, the post times and the random seed are saved with the recording, together with a copy of the protocol.

### 7.4 Checks before running

- Every fiber in the protocol exists in the fiber set and was found by the last fiber scan, and that scan is not out of date (section 8.12).
- Requested power is below the safety limit.
- The experiment recipe fits in the frame period (section 4.1).
- The protocol has no unsaved changes.
- Experiment refuses to start if a check fails and says why.

### 7.5 Protocol view (built 18 December 2026, `gui/protocol_view.py`)

- A fourth mode, "Protocol", between Scan and Traces.
- Box "Conditions": a table with one row per condition (fiber, power). Rows are selected by clicking (Ctrl or Shift for several) and deleted with the Delete button or the Delete key. "Add" adds a row. The table is what is saved.
- No quick fill of the table from lists of fibers and powers in the GUI (tried and removed 18 December 2026). `protocol.fill_combinations` stays in the engine for scripts.
- Right panel, group "Protocol": the dropdown on one row; New, Copy, Save and Delete on the next row; the note "Changed, not saved"; then the settings shared by all trials (baseline before, blocks, pre, stimulation, post shortest and longest, baseline after, "never the same fiber twice in a row").
- Right panel, group "Checks": number of conditions, number of trials, length of one trial, length of the experiment, then "Ready to run" in green or "Cannot run yet" in red with the list of reasons. Warnings (a renamed fiber) are amber, with a button that takes the current fiber names.
- No timeline plot (removed 18 December 2026, not useful).

### 7.6 Choosing and running (built 18 December 2026 for the simulated board; NI board not built)

- A protocol dropdown in the Acquisition group of the left panel, between Live and Experiment. The first entry is "No stimulation": a recording of a typed length in frames, as before. With a protocol the length comes from the protocol and cannot be typed.
- Experiment with a protocol is refused, with the reason, if: the protocol has unsaved changes in the Protocol view, a check of 7.4 fails, the laser has no USB link, the laser emission is off, or the laser reports a problem. A renamed fiber asks for a yes first.
- The run is in the acquisition process (`engine/experiment.py`, `ProtocolRun`). During the pre time of each trial it sets the laser power over USB and points the mirrors at the fiber; after the last pulse the mirrors go to the park position. The board fires the laser pulses (`Board.prepare_pulse_plan`, `start_pulse_plan`).
- During a run the left panel shows "Trial 12 of 80: fiber 2 V1 right, 5 mW" under the recipe line.
- Stop ends the run early and the files stay valid. There is no pause.
- If the stimulation fails during a run (for example the laser link breaks), the laser gate goes off, the mirrors are parked, the message is shown, and the recording goes on to its end.
- Saved with the recording: the group `/protocol` of `<name>_config.h5` holds the name, the seed, the number of trials, the planned frames, the protocol itself as YAML text and the trial list (trial, block, fiber, name, power_mw, start_frame, stim_frame, stim_frames, post_frames; frames count from 0). See section 6.2.
- Simulated board: it only remembers the pulse plan, and the simulated camera times itself. The simulated fiber under the laser answers to each stimulation.
- NI board (PCIe-6321): not built. A protocol is refused with a clear message. To build on the rig: a counter sends the camera triggers, and the laser gate on a port0 line (hardware-timed) is clocked from the same source. Until then the steps between trials follow the count of frames that arrived; on the rig they should follow the count of triggers sent.

## 8. GUI

### 8.1 Main view

- One live trace per ROI, raw counts (no dF/F in the live view, decided 15 Dec 2026; dF/F is planned for the trigger-aligned traces)
- Markers at stimulation times
- Start and stop, protocol selection, current stackID
- Status: frames saved, dropped frames, disk space, laser state

### 8.2 Live image preview (on demand)

- Used to focus the fibers, draw ROIs and troubleshoot; not active all the time
- Saturation warning and histogram
- Draw, move and resize ROIs; one ROI per fiber plus an optional background ROI
- **Proposed:** automatic fiber detection that is then adjusted by hand
- ROI sets can be saved and loaded

### 8.3 Camera settings

- Simple form: ROI, binning, frame rate, exposure and other settings the camera reports
- Changed rarely, so no need for live interaction

### 8.4 Stimulation calibration

- **Location:** find the mapping between galvo voltages and camera pixels, then click a fiber on the image to aim at it. Fine adjustment per fiber.
- **Sites:** a named list of stimulation sites (fiber, galvo X and Y) plus the park position.
- **Power:** for each site, a table of laser setting against measured mW at the fiber tip, typed in by hand. Protocols are then written in mW.
- Test pulse button for a single site.
- Calibrations are saved with their date.

### 8.5 Stimulation response preview

- Grid: stimulated site by recorded fiber
- Stimulus-triggered average with shading, updated after each trial
- Toggle to also show the single trials

### 8.6 Window layout (Decided, 14 December 2026)

- Left panel, always visible: Live, Experiment (with its length in frames and a read-only conversion to seconds or minutes) and Stop. The status information is at the bottom of this panel.
- The rest of the window is either image mode or trace mode. Each mode has its own panel on the right.
- Image mode: camera image; right panel with contrast (auto or sliders), a small histogram, and the ROI list (add, rename, delete, save, load). Each ROI row has a color button; the color is used for the circle, its label and its trace, and is saved with the ROI set.
- Trace mode: large trace plot; right panel with y limits (auto or given), number of samples shown, stacked or overlaid, and a ROI list for display only (color button, and an eye button that hides a trace; a hidden ROI is still measured and saved). Below the plot is a bottom panel that holds one exchangeable online analysis widget; the first one is the trigger-aligned traces (below). New widget types are added to the list in `gui/bottom_widgets.py`. All panels inherit from one base class (`OnlineAnalysisPanel`) that holds the shared parts: an On/Off switch at the top right (a panel that is off does no work and forgets its data; the state is remembered), the ROI names and colors, the camera offset, and passing on new data. Each panel reports its own settings; Settings > Online analysis shows one page per panel and the values are kept in the configuration file under `online_analysis`.
- Fiber sets (decided 15 Dec 2026): the fiber positions belong to the patch cable on the rig, the same for every mouse. A fiber set is a named list of ROIs (for example "standard patch cable", "two fiber test"), one file per set in the fiber set folder, not with the data (`engine/fiber_sets.py`). The folder is chosen in App settings (Browse only). The ROI manager in image mode has the label "Fiber set" and under it one row: a dropdown that only chooses a saved set, and three icon buttons with tooltips: new set from the ROIs on the image, save to the set in use, delete the set in use. The ROI manager has no button to add a background ROI (not used); background ROIs in old files still load. Saving replaces the file; no older versions are kept, because every recording has its own ROI file. The set used last is loaded at start and drawn over the live image, so a shift of the fibers is seen at once. "Move together" moves every ROI by the same amount when one is dragged. A note "Changed, not saved" shows when the ROIs differ from the saved set. The `_config.h5` names the fiber set. ROI files are no longer loaded or saved by hand. Planned, not built: the laser aim of each fiber computed from its ROI centre through a galvo calibration against the camera.
- ROI number and name (decided 15 Dec 2026): each ROI has a fixed number within its set and a name that can be changed. A new ROI takes the smallest free number. Names stay unique. In image mode a double click on a row of the ROI list, or on the circle, opens the name for typing in the row; the Rename button does the same. The ROI list in trace mode shows number and name but cannot rename.
- Trigger-aligned traces (decided 15 Dec 2026): for quick online viewing only, nothing is saved. At each stimulation a window of the raw ROI means is cut (frames before and after the trigger, set in Settings > Online analysis, with the number of trials kept). Raw windows are kept in memory, grouped by stimulation power (`engine/aligned.py`); dF/F is computed when drawn. F is the raw mean minus the camera bias offset (camera setting "Bias offset", default 100 counts from the Prime 95B manual, to be checked with a dark frame on the rig); the background ROI is not subtracted. F0 is the mean of F before the trigger, per trial. One plot per power, side by side, all ROIs overlaid in their colors (one mouse, at most 4 ROIs for now). Not split by stimulated fiber for now (open). Until the NI board and protocols exist, the only source of stimulation events is the simulated camera (setting "Simulated stimulation"); real events will arrive through the same `Recorder.new_stim_events()`.
- No menu bar (changed 17 December 2026, see 8.9). The camera and the board are chosen in the Hardware group of the left panel; everything else is in the one Settings window.
- All colors and style values come from the lab style folder `labstyle` (changed 21 December 2026, see 8.14). `gui/theme.py` no longer exists.
- The live traces show raw counts only. dF/F was removed from the live view (decided 15 Dec 2026). It is planned for the trigger-aligned traces; its baseline is open point 10.

### 8.7 Scan mode and hardware settings (Decided, 15 December 2026; simulated board only, not tested on the rig)

- Two tabs of the Settings window: "Galvos and board" and "Opto laser" (the laser gate line; more laser settings will go there). Both are kept in the block `hardware` of `config/fiberquest.yaml`. The settings are: board (simulated or NI), NI device name (Dev1), galvo X and Y outputs (ao0, ao1), galvo scale in V/° (0.5 assumed, the jumper has to be checked), voltage limit per axis (± 5 V to start), park position, waveform output rate, fastest waveform allowed, laser gate line (empty to start: no gate). Camera trigger, expose-out and aux channels will be added to this page when the code that uses them exists.
- The board lives in the acquisition process next to the camera (`engine/daq.py`, `Board` with `NiBoard` and `SimulatedBoard`). A board that cannot be opened does not stop the camera; the reason is shown in scan mode.
- Scan mode (between Image and Traces), page "Manual": one row with the current X and Y voltages (not editable), one row with the target X and Y, a "Move to" button and Park. The current mirror position is also drawn as a ring on the fiber map. The standard waveforms (`engine/waveforms.py`, `Board.start_waveform`) stay in the engine for scripts, but their controls were removed from the GUI on 17 December 2026 (not useful there).
- Limits are checked in the engine before anything is sent: a position or waveform outside the galvo limits, or faster than the fastest waveform allowed, is refused.
- Laser gate: off unless the "Laser gate" button in the left panel is pressed. Stop in the left panel, closing the app, the window disappearing, new hardware settings and any board error switch the gate off, stop the waveform and park the mirrors (`Board.make_safe`).
- Not built yet: camera triggers and aux recording by the board, protocols. Laser power over USB: section 8.10.

### 8.8 Fiber scan: the galvo calibration (Decided, 17 December 2026; simulated only, not tested on the rig)

- Why: the camera cannot see the blue laser spot (the emission filter blocks it), but a fiber glows when the laser hits it. There is no separate calibration with a fluorescent slide.
- One button, "Find fibers", in scan mode (page "Fibers"). To be done at the start of each experiment. It needs Live, one ROI per fiber and the laser at low power.
- The scan (`engine/calibration.py`, runs in the acquisition process): the mirrors are stepped over a square grid (default 20 x 20 points, ± 1 V around 0); at each point the mean of every fiber ROI is read from one camera frame. This gives one map per fiber. The fiber is the connected bright region of its map, and its galvo voltage is the middle of that region. Then a finer grid (default 9 x 9) is scanned around each fiber found.
- Timing: no hardware link between mirrors and frames yet. After each move the scan lets 2 frames pass and uses the next one, so it takes about 3 frames per point (about 40 s at 50 Hz with 4 fibers). When the board triggers the camera this can become much faster.
- The laser gate is opened for the scan and closed at its end, also after Stop or an error; the mirrors are parked. Without a gate line the user switches the laser on by hand. Other board commands are refused while a scan runs.
- With 3 or more fibers found that are not on one line, the straight (affine) relation between galvo volts and sensor pixels is fitted from the fiber voltages and the ROI centres (in sensor pixels, so it does not depend on the camera region or binning). The fit error in pixels is shown. Not used yet; it is for aiming at any pixel later.
- The scan view is split: the live image on the left, the map of the last scan on the right, always visible (empty before the first scan).
- Shown: a map of the scan in galvo volts with one color per fiber and a cross at each fiber found, and a list of the fibers with their voltages and a "Go to" button each.
- Saved: the `_config.h5` of every recording gets a group `/galvo_calibration` with the time of the scan, the voltages of each fiber and the two fitted matrices.
- Settings (Settings > Fiber scan): centre, half width, grid points, fine grid points, frames skipped after each move.
- A fiber counts as found if its region stands out from its map by 5 times the scatter of the map. How strong the autofluorescence really is, and whether the mouse's own signal disturbs the scan, has to be seen on the rig.

### 8.9 Left panel (Decided, 17 December 2026)

- Group "Acquisition": Live (play icon) and Experiment (circle icon). The button of the mode that runs turns red and reads "Stop"; the other button is disabled meanwhile. Under them, on one line, the experiment length in frames and its duration.
- Group "Laser": a toggle button for the laser gate and a Park button. The gate state is always visible here.
- Group "Hardware": one line each for the camera, the DAQ board and the OBIS laser, with a green dot (connected) or a red dot (not connected; the reason is in the tooltip). Visible in every mode. The camera counts as connected while the acquisition process that holds it is alive. The OBIS line shows a grey dot when no USB link is chosen (gate only), see section 8.10.
- The Hardware group also holds the choice of device, right of each dot: Camera (Simulated or Prime 95B) and DAQ (Simulated or NI board). A change is used at once and remembered for the next start (`default_camera`, `hardware.board` in the configuration file). If the board cannot be opened the reason is shown in red under the rows. Both dropdowns and the Settings button are disabled during a recording.
- One "Settings" button in the Hardware group opens the Settings window, with one tab per subject: General (save folder, stackID file, fiber set folder), Camera, Galvos and board, Opto laser, Fiber scan, and one tab per online analysis panel. OK and Apply apply only what was changed; Apply keeps the window open and shows the values really in use. There is no menu bar.
- Scan mode shows a dashed crosshair at the middle of the live image. The camera region is always cut from the middle of the sensor, so this is the middle of the sensor for any region size. The "Fibers" page has a wide Park button under the fiber list.
- Stopping Live or an experiment, and the end of an experiment, also switch the laser gate off and park the mirrors.

### 8.10 OBIS laser over USB (18 December 2026; simulated only, OBIS commands not yet checked on the rig)

- The OBIS USB cable is a virtual COM port. `engine/laser.py` has `ObisLaser` (pyserial), `SimulatedLaser` and `NoLaser` ("gate only", the old behavior). The laser lives in the acquisition process next to the board. All OBIS command strings are in `ObisLaser.COMMANDS`; `python -m fiberquest.engine.obis_check COM5` lists the COM ports and prints the laser's raw answers to read-only questions, to check them on the rig.
- USB is slow and not timed: it is used only between trials, for the state, the power setting and the emission. The light pulses stay timed by the gate line of the board; the laser stays in Digital mode with blanking.
- Hardware group: the OBIS line has a dropdown (Gate only, Simulated, OBIS) and a real green or red dot; the reason for red is shown under the rows. Settings > Opto laser: the COM port, and the max power setting (read only).
- Laser group (decided 18 December 2026): the state must be readable from the controls themselves, with no line of text. First row: Emission, Gate and Park. The Emission and Gate buttons say their state in their second line ("Emission ON", "Gate closed") and are blue while on. Second row: a slider and a number box for the power in mW, from the laser's lowest power to the max; they show the laser's own setting, and the power is sent when the slider is let go or the number is confirmed. The measured output is in their tooltip. Third row: four preset buttons (defaults 1, 2.5, 5 and 25 mW, kept in `laser_power_presets_mw` of `config/fiberquest.yaml`). A click sets that power; holding a button for 1 s saves the current power in it, and the button reads "Saved" for a moment. The preset equal to the laser's setting is drawn as chosen. A preset above the max is drawn dim and refused, not clipped. With "Gate only" the emission button and the power controls are hidden.
- `laser_max_power_mw` (block `hardware` of `config/fiberquest.yaml`, default 75 mW, decided 18 December 2026; the laser is rated 110 mW) is the highest power setting FiberQuest may send. The limit in use is the lower of this value and the highest power the laser itself reports. It is the laser's setting, not the power at the fiber tip. It is changed only in the file, while FiberQuest is closed. Higher values are refused, never clipped. On connect, a setting above it is lowered to it.
- On connect FiberQuest checks that the device says "OBIS", switches the emission off, then reads the limits, the mode and auto-start. FiberQuest does not change the mode. The gate cannot open, and emission cannot be switched on, while the laser is not connected, not in a Digital mode (DIGITAL or DIGSO, which is "Digital:Power" in Coherent Connection), has its interlock open, reports a fault, or has a setting above the max (`Board.gate_check`). With "Gate only" the gate works as before.
- The power cannot be changed while the gate is open.
- The laser is read once a second by its own thread; a lost link turns the dot red, closes the gate, and a new connection (with emission off) is tried every 5 s.
- Stop and the end of Live or an experiment close the gate and keep the emission on (so the next trial does not wait for the laser start-up delay). Closing the app, the window disappearing, a laser error and new laser settings also switch the emission off. If the acquisition process dies, the window closes the gate and switches the emission off itself (`emergency_laser_off`). The rescue window shows the gate and the emission.

### 8.11 What the colors mean (Decided, 18 December 2026; replaced on 21 December 2026 by 8.14)

The list below is kept as history. The lab standard of 8.14 is what the app follows now.

Each color means one thing everywhere. All of them were set in `gui/theme.py`.

- Blue: the laser. The gate button when open, emission on, the ring where the mirrors point.
- Red: stop or danger. A button that reads "Stop" while Live, an experiment or a fiber scan runs, error messages, hardware that is not connected. Red never means "on".
- Green: OK or ready. Connected hardware, and the Live and Experiment buttons (safe to press). Never for anything that makes light.
- Amber: warnings that do not stop the work: dropped frames, saturation, a fiber set changed and not saved, fibers not found by a scan.
- Grey: idle buttons, the chosen mode tab, switched-on panels, selected rows, disabled controls, unknown state. The RECORDING indicator is a light box with dark text (not red, because red means stop).
- ROI and trace colors are data colors and stand outside this rule.

### 8.14 Lab GUI style (Decided and built 21 December 2026; simulated devices only)

FiberQuest follows the Keller lab GUI guidelines v1.0.0 (https://github.com/KellerLabFMI/i-gui-guidelines). Where this section and an older one (8.6, 8.9, 8.10, 8.11, 8.12, 8.13, 7.5) disagree about looks, this section holds. What the controls do has not changed.

- The folder `labstyle` at the top of the project is an unchanged copy of the lab style. It is never edited here; a new version replaces the whole folder. `gui/app.py` calls `apply_style(app)` and `apply_plot_style()` once at the start. No file of `src/fiberquest` holds a color code, a `setStyleSheet` or a `QFont(` (checked by `tests/test_gui_style.py`). The engine does not use `labstyle`.
- Icons (decided 21 December 2026): all icons are Phosphor icons, regular weight. The lab style brings some; the ones FiberQuest needs on top (plus, pencil, copy, eye, crossed eye, move, park, image, lightning, pulse, open lock) are in `src/fiberquest/gui/icons`, taken unchanged from the Phosphor set (MIT license, in that folder). `icon()` of `gui/parts.py` finds both. `labstyle` itself is not changed. The old Lucide icons are removed.
- Small helpers shared by the views (label above a field, row of readouts, ROI color square, pens for the plots) are in `gui/parts.py`.
- What the colors mean (lab standard, replaces 8.11): the accent (sky blue) is the main action, the selection and a running activity. Green is OK. Yellow is a warning. Red is only an error, data at risk, or a button that destroys something. Grey is idle or unknown. Blue no longer means "laser". ROI and trace colors are data colors: the default colors are the five plot colors of the style, and the color button of each ROI stays.
- Top bar, always visible: a dot and words for what the program does ("Idle", "Live, not saving", "Recording", "Saved", "Saved with N frames lost"), and while recording and after it the stack name and the count of saved frames.
- Problem strip under the top bar: an error that appears by itself (lost frames, an acquisition error, a board or laser that cannot be opened, a failed fiber scan, a protocol that stops, the acquisition process dying) is written there and stays until "Acknowledge" is pressed. An error that directly answers a click (for example a start that is refused) stays a dialog.
- The views Image, Scan, Experiment setup and Traces are tabs. The Scan pages Fibers and Manual are tabs too.
- The left panel has four groups: Acquisition, Laser, Hardware, Status. It scrolls if the window is too low for it.
- Buttons: Experiment is the one main (accent) button of the main window, while it can be pressed. A running Live or experiment turns its button into "Stop" with a stop icon, not red. Red buttons are only "Delete" of a fiber set and of a protocol, and "Stop recording now" in the rescue window. Removing a ROI or a condition from a list that is not saved yet is a normal button, "Remove".
- Toggle buttons stay (decided 21 December 2026): laser emission, laser gate, the On switch of an online analysis panel, the eye button of a trace, the power presets. The lab style does not draw a pressed button differently, so the state is always told next to the button by a dot with words ("Emission on", "Gate open"), and the button text names what a click will do ("Start emission" / "Stop emission", "Open gate" / "Close gate", "Switch on" / "Switch off"). The eye button of a trace shows an open eye or a crossed eye. The preset equal to the laser setting has a check mark; a preset above the max has a warning icon.
- Hardware group: each device has a dot with words ("Connected", "Not connected", "No USB link"); the reason is in the tooltip and under the rows.
- Frames lost (the lab word; "dropped" before): a dot with the count in the Status group, green at 0 during a recording, red above 0.
- A label is above its field, except in the Hardware group and the Manual mirror page, where it is at the left to save height. Numbers use the numbers font, with their unit.
- The power slider and the contrast sliders are a plain slider with a number box, not the `SliderWithBox` of the style, because the program itself has to set their value and range, which that widget cannot.
- Settings window: the sections are a list at the left (there are more than five), the page of the chosen section at the right, two fields per row. Buttons: Cancel, Apply, and "Apply and close" (main action, at the right).
- Closing the main window during a recording asks first ("A recording is running. Stop it and close?").
- Rescue window: a dot with "Recording continues", then "Saved" or "Saved with N frames lost"; its own problem strip; a thin progress bar. It still beeps once when it opens: the lab style asks for no sounds, but this window appears when the main window has died and must be noticed (kept on purpose, to be confirmed).
- Not done: lost frames are counted and shown, but which frames were lost is not written into the data files.

### 8.13 Acquisition group and Experiment setup (Decided and built 18 December 2026)

This replaces the parts of 7.5, 7.6, 8.9 and 8.12 that say otherwise.

- The Acquisition group has two parts with a line between them. Top: Live and a checkbox "Full frame". Bottom: the Experiment button, and under it two display-only rows, "Protocol" (what the Experiment button runs) and "Duration" (length and the time of day it ends: "5.0 min, until 17:27" before the start, "ends at" while it runs, "about" for a protocol before its post times are drawn).
- There is one protocol dropdown, in the view "Experiment setup" (the former Protocol view). What it shows is what the Experiment button runs. Its first entry is "No stimulation", which has only a length. A protocol with changes that are not saved is refused at the start.
- There is no box for the number of frames. The length of "No stimulation" is a number with a unit dropdown (ms, s, min) and is kept in ms in the configuration file (`no_stimulation_ms`, 5 minutes to start).
- Text in the left panel is kept for what needs attention. The rest is a tooltip: the experiment recipe is in the tooltip of the Experiment button, "No gate line set" in the tooltip of the Gate button.

### 8.12 Full frame in Live, ROI positions and ROI lock (Decided and built 18 December 2026; simulated camera only)

- Full frame: a small toggle button beside Live in the Acquisition group. Live only, for alignment. The camera restarts with the whole sensor (1200 x 1200) and the recipe exposure; the switch takes about a second. A dashed rectangle marks the recipe region and the fiber ROIs are drawn at their true place. While it is on, the recipe line reads "Full frame 1200 x 1200". Pressing Experiment switches it off; it is disabled during an experiment and off at every start of the app.
- ROIs are visible and can be edited in both views, in Live and during an experiment as before.
- ROI positions: a fiber set file holds sensor pixels, so the same set is correct in the recipe region and in full frame. The ROI file saved with each recording holds pixels of the saved movie (pixel 0, 0 is the first pixel of the `.tif`), so the analysis needs nothing else. The app converts at the start of each recording; the `_config.h5` holds the region and binning. A ROI partly outside the recorded region stops the start, with its name in the message. This settles open point 20.
- ROI lock: after a successful "Find fibers" the ROIs are locked (no move, rename, add or delete) and a lock button in the ROI list shows it. Unlocking is allowed but marks the fiber scan as out of date; a protocol with stimulation then refuses to start until a new scan. ROIs are also locked during every experiment.
- As built: the Full frame button is right of Live. Fiber set files start with the line `# positions in sensor pixels`; older sets without it are loaded as they are (image pixels) and should be saved again once. While the ROIs are locked after a fiber scan, a button "Unlock the ROIs" is shown under the ROI list. Loading another fiber set is also not possible while locked.

## 9. Safety and reliability

- Laser off when a recording stops, when the program closes, and when an error occurs
- Maximum laser power set in a configuration file; the GUI cannot go above it
- Laser state always visible
- Galvos on the park position when not stimulating

## 10. Not included

- Closed-loop stimulation
- A second LED or interleaved frames
- Direct output in the lab metafile format
- Reading a power meter from the computer
- Entering mouse, drug or session information

## 11. Open points

1. Decided (17 December 2026): NI PCIe-6321 with a BNC-2090A breakout. The laser gate is on a port0 line (P0.0 to the USER1 BNC); port0 is hardware-timed, the PFI and port1 lines are software-timed only.
2. Decided (18 December 2026): laser power over USB between trials (section 8.10).
3. LED: always on, or switched with the exposure? Power set by a knob or by the software?
4. Eye camera: which program records it, and how does it get the same stackID and start time?
5. Does the software need to send or receive a start signal (the lab aux files have a "Shutter" channel for this)?
6. Settled 21 December 2026: aux signals go to `<name>_aux.h5` (section 6.3). Still open: the names, units and descriptions of the NI board channels.
7. Settled 21 December 2026: the protocol copy, trial list and calibration are groups of `<name>_config.h5` (section 6.2).
8. Record to a local SSD and copy afterwards?
9. Location calibration method: fluorescent slide, or an automatic galvo scan that looks for the glow of each fiber (to be tested).
10. dF/F in the trigger-aligned traces (not in the live view): how to define the baseline; subtract a background ROI or not.
11. Installation: the lab installs Python packages only from conda-forge and bioconda. The camera wrapper (PyVCAM) is installed from GitHub as far as known, so this needs to be checked.
    *Note, 14 Dec 2026:* the environment is now managed with uv (packages from PyPI, no conda). PyVCAM 2.3.2 is on PyPI with Windows wheels for Python 3.9 to 3.14, so it installs with uv. It still needs the Photometrics PVCAM runtime installed on the computer.
12. Meaning of the `S1` prefix in file names, and whether it is always `S1` here.

13. Decided: 16-bit, about 200 rows in experiments.
14. Decided: expose out "Any Row", recorded as an aux channel. Open: record Trigger Ready Out too?
15. Decided: all on-camera processing off.
16. Decided: continue and flag it.
17. Decided: USB 3 for now, PCIe if needed.
18. Ask Teledyne: correct clear mode for the 95B (the manual contradicts itself), trigger pulse width, trigger delay and jitter.
19. Decided: if the window crashes during an experiment, the planned frames are finished and a rescue window is shown (section 5.4).
20. Decided (18 December 2026, section 8.12): fiber sets in sensor pixels, the ROI file of a recording in movie pixels. Was: store ROI positions in sensor pixels, or keep image pixels and remember the camera region with the set. Matters once the camera region differs between sessions, and for the galvo calibration.

## 12. Suggested build order

1. Engine skeleton with simulated camera, board and laser
2. File writing (`.tif`, `_config.h5`, `_aux.h5`, stackID)
3. Real camera with triggered acquisition; real board with aux recording
4. GUI: live preview, ROIs, camera settings
5. GUI: main view with live traces; baseline-only recordings
6. Galvo and laser: calibration screens
7. Protocols: file format, editor, trial order, timed stimulation
8. Stimulation response preview
