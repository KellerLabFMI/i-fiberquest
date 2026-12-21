---
paths:
  - "src/fiberquest/engine/files*"
  - "src/fiberquest/engine/recording*"
  - "src/fiberquest/engine/daq*"
  - "src/fiberquest/engine/camera*"
  - "tests/**"
---

# Output file formats

Source: `docs/specification.md` section 6. Keep this file and the spec in agreement.
Decided by Leonardo on 21 December 2026. It replaces the lab formats `.pid`, `.pii`, `.lvd`, `.ach` and the `_rois.csv`, `_traces.csv`, `_frames.csv`, `_protocol.yaml`, `_trials.csv` files.

A recording makes exactly three files. The stack ID is the file name and is not repeated inside the movie.

| File | Content |
|---|---|
| `S1-T<stackID>.tif` | The movie |
| `S1-T<stackID>_config.h5` | All settings and everything else that describes the recording |
| `S1-T<stackID>_aux.h5` | Signals recorded during the recording |

All writers and readers are in `engine/files.py`.

## `.tif` movie

- BigTIFF (normal TIFF stops at 4 GB), `uint16`, one page per frame, no compression. Written with `tifffile`.
- Write each frame as its own complete page (`contiguous=False`) and flush, so the file is a valid movie after an early stop or a crash. Do not use `contiguous=True`: tifffile then writes the page list only on close, and a crash leaves a movie of one frame.
- `ImageDescription` tag of the first page: a short JSON text with exactly these fields.
  - `technique`: how it was recorded, `"fiber_photometry"` (`files.TECHNIQUE`).
  - `fps`: frame rate in Hz.
  - `acquisition_start`: date and time the recording was started, ISO 8601, local time of the computer, no time zone, for example `2026-12-21T14:43:40.123` (taken just before the camera starts).
- `Software` tag: `FiberQuest <version>`.
- No other text from tifffile (`metadata=None`). No timestamps in the pixels.
- Read the header without loading frames with `files.read_tif_header(path)`.

## `_config.h5` configuration

Written and closed before the camera starts; opened again once at the end to add the final numbers. It is never open while frames are written.

- `/` attributes: `file_type`, `format_version`, `software`, `stack_name`, `technique`, `fps`, `acquisition_start`, `acquisition_end`, `trigger_mode` (`internal` or `external`), `fiber_set` (name of the fiber set in use, with "(changed, not saved)" added if the ROIs differed from the saved set; empty if none), `movie_file`, `aux_file`, `frames_saved`, `frames_dropped`, `finished` (true once the recording was closed in the normal way).
- `/camera` attributes: `camera_model` and every camera setting under the name the camera uses (frame rate, exposure, camera ROI position and size, binning, bit depth, ...).
- `/rois`: one dataset per column, one entry per ROI: `number`, `name`, `x`, `y`, `radius`, `is_background`, `color`. `number` is the fixed number of the ROI in its fiber set. x is the centre column and y the centre row, in pixels of the saved frame.
- `/settings`: the program settings of `config/fiberquest.yaml` at the start of the recording (hardware, recipe, folders, ...). Nested settings are nested groups.
- `/experiment_recipe` attributes: the experiment recipe in use (experiments started from the GUI).
- `/galvo_calibration` attributes, when a fiber scan was done: `time`, `summary`, `fiber_number`, `fiber_name`, `fiber_found`, `x_v`, `y_v` (one entry per fiber, NaN volts where not found), `volts_to_sensor` and `sensor_to_volts` (2 x 3 matrices, when the fit was possible), `fit_error_px`.
- `/protocol`, when the experiment runs a protocol: attributes `name`, `seed`, `n_trials`, `planned_frames`, `frame_ms`, `protocol_yaml` (the protocol file as YAML text); group `/protocol/trials` with one dataset per column, one entry per trial: `trial`, `block`, `fiber`, `name`, `power_mw`, `start_frame`, `stim_frame`, `stim_frames`, `post_frames`. Frames count from 0, so `stim_frame + 1` is the first stimulation frame in MATLAB.
- New content goes in as a new group through `config_sections` of `start_recording` (`files.write_values`: a dictionary becomes a group, numbers, text and lists become attributes, `"tables"` become groups of datasets).
- True and false are written as the numbers 1 and 0 (`uint8`) in both HDF5 files, because MATLAB reads the HDF5 true/false type as text.
- `finish_config_h5` tries again for a few seconds if another program has the file open.

## `_aux.h5` signals

Every signal is a dataset that grows along its first axis and has the attributes `description`, `unit` and `sampling_rate_hz`.

- `/` attributes: `file_type`, `format_version`, `software`, `stack_name`, `acquisition_start`, `movie_file`, `config_file`.
- `/frames/computer_time_s`: when the frame reached the program, seconds since the first frame.
- `/frames/camera_frame_number`: the camera's own count; a jump means the camera or its driver lost frames; -1 if not reported.
- `/frames/camera_time_s`: start of exposure on the camera clock (Prime 95B frame metadata); NaN if not reported.
- `/roi_traces/values`: raw mean of each ROI, array (frames, ROIs), with attributes `roi_names` and `roi_numbers`. Not there for a recording without ROIs.
- Row i of these belongs to frame i of the movie.
- Not built yet: the signals of the NI board (about 10 channels at 10 kHz). They go into their own group in this file, one dataset per channel with the same three attributes plus the physical channel (for example `Dev1/ai4`).
- Rows are collected in memory and written about once a second, then the file is flushed. A crash loses at most the last second of these signals and never a frame of the movie. Writing the movie always comes first, and an error while writing this file is reported but does not stop the movie.
- On Windows a file name that is only `aux.h5` cannot be made (`AUX` is a reserved name); with the stack name in front it is fine.

## StackID

- One number in a text file. A local counter file for now; its path and the save folder are in `config/fiberquest.yaml` and can be changed from the app. Later on the shared drive.
- At recording start: read, add one, write back, use the new number. Lock the file while doing this (Proposed).
- If the file is not reachable, refuse to record with a clear message.

## Checks

- Before start: enough free disk space (`shutil.disk_usage`); none of the three files exists already (nothing is ever overwritten).
- After stop: frames saved == camera triggers sent; warn if not.

## Fiber sets (not recording files)

One `<set name>.csv` per set in the fiber set folder (`fiber_set_folder` in `config/fiberquest.yaml`, default `config/fiber_sets`). Header `name,x,y,radius,is_background,color,number`, with positions in pixels of the whole sensor and a first line `# positions in sensor pixels` (older sets without this line are in image pixels; files without the `color` or `number` column still load). Saving replaces the file; no older versions are kept.
