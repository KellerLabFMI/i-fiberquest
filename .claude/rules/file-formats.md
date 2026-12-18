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

All files of one recording share one base name: `S1-T<stackID>.<ext>`.

## `.pid` movie (same layout as lab `.wid`)

- No file header. The file is just frames, one after the other.
- Each frame: `uint16` height, `uint16` width, then height x width pixels as `uint16`.
- Little-endian.
- Pixels in column order (MATLAB order): `frame.astype("<u2").tobytes(order="F")` for an array of shape (height, width).
- No timestamp pixels (unlike pco `.wid`). Frame times come from the aux file. Do not use the `'meta'` option of `load_wid_data` on `.pid` files.
- Write each frame as it arrives so the file is valid after an early stop.

## `.pii` camera settings

Text, `.wii` style: a `[section]` line, then `name = value` lines. Python's `configparser` writes this.
At least: frame rate, exposure time, camera ROI (position and size), binning, bit depth mode, number of frames saved, camera model.

## `.lvd` aux data (status: Proposed, header meaning to confirm)

- 32-byte header: four 64-bit big-endian numbers (assumed `float64`, `>f8`; check against the example file): sampling rate, number of channels, date-time number, input range. Numbers 3 and 4 were inferred from one file.
- Then samples as `>f8`, interleaved: all channels for time point 1, then all channels for time point 2, and so on.
- Write with numpy: `data.astype(">f8").tofile(f)` for an array of shape (n_samples, n_channels) in C order.
- About 720 MB for 10 channels, 15 minutes, 10 kHz.

## `.ach` aux channel list

Text file. For each channel: name, value range, key, description, physical channel (for example `Dev1/ai4`).
Copy the exact layout from a lab example file before writing the writer.

## StackID

- One number in a text file on the shared drive.
- At recording start: read, add one, write back, use the new number. Lock the file while doing this (Proposed).
- If the shared drive is not reachable, refuse to record with a clear message (Proposed).

## Checks

- Before start: enough free disk space (`shutil.disk_usage`).
- After stop: frames saved == camera triggers sent; warn if not.

## Minimal version files (Proposed, see spec section 5.3)

- `<name>_rois.csv`: the ROI set used for the recording. Header `name,x,y,radius,is_background,color,number`. `number` is the fixed number of the ROI in its fiber set (the name can change, the number does not); files without this column are numbered 1, 2, ... in file order. x is the centre column and y the centre row, in pixels of the saved frame. `color` is the display color (for example `#4dd0e1`); files without this column still load.
- `<name>_traces.csv`: raw mean of each ROI for every saved frame. Header `frame` then the ROI names. The frame column counts from 1 and is the position in the `.pid`.
- The `.pii` also holds `trigger_mode` (`internal` or `external`) and `fiber_set` (name of the fiber set in use, with "(changed, not saved)" added if the ROIs differed from the saved set; empty if none).
- The `.pii` has a section `[galvo_calibration]` when a fiber scan was done: `time`, `summary`, one line `fiber_<number> = <name>; x_v <volts>; y_v <volts>` (or `not found`) per ROI, and `volts_to_sensor` and `sensor_to_volts` (6 numbers each, a 2 x 3 matrix row by row) when the fit was possible.
- Fiber sets (not recording files): one `<set name>.csv` per set in the fiber set folder (`fiber_set_folder` in `config/fiberquest.yaml`, default `config/fiber_sets`), same format as `_rois.csv`, but with positions in pixels of the whole sensor and a first line `# positions in sensor pixels` (older sets without this line are in image pixels). Saving replaces the file; no older versions are kept.
- StackID: a local counter file for now. Its path and the save folder are in `config/fiberquest.yaml` and can be changed from the app.
- `<name>_frames.csv` (Proposed): one line per saved frame. Header `frame,computer_time_s,camera_frame_number,camera_time_s`. `frame` is the position in the `.pid`. `camera_frame_number` is the camera's own count; a jump means the camera or its driver lost frames. `camera_time_s` is the start of exposure on the camera clock (Prime 95B frame metadata), empty if not reported. Camera timestamps are never written into the pixels.
- `<name>_protocol.yaml` and `<name>_trials.csv` (Proposed, spec section 7.6): written when the experiment runs a protocol. The first is a copy of the protocol file. The second has three comment lines (`# seed`, `# frame_ms`, `# total_frames`), then the header `trial,block,fiber,name,power_mw,start_frame,stim_frame,stim_frames,post_frames` and one row per trial; frames count from 0, so `stim_frame + 1` is the position of the first stimulation frame in the `.pid`. The `.pii` gets a section `[protocol]` (name, seed, trials, planned_frames).
