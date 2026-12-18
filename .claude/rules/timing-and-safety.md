---
paths:
  - "src/fiberquest/engine/**"
  - "src/fiberquest/gui/**"
---

# Timing and safety

Source: `docs/specification.md` sections 4, 7.3 and 9.

## Timing

- The NI board is the only clock. Camera triggers, laser gate and galvo outputs are hardware-timed from it. Do not time stimulation with Python sleeps or Qt timers.
- The board that sends camera triggers also records aux, so they share one clock.
- Frame period (about 20 ms at 50 Hz) = exposure + readout + dark gap.
- Laser pulses (2 to 5 ms) only inside the dark gap. So pulse rate within a train = frame rate / whole number.
- Before start: get readout time from the camera, check exposure + readout + pulse width <= frame period. If not, refuse to start and say why.
- Galvos move only between trials. When no stimulation is planned they sit at the park position.
- Laser power changes only between trials.

## Protocol checks before running

- Pulses fit in the dark gap.
- Requested power is inside the calibrated range and below the safety limit.
- Every site in the protocol exists in the current calibration.

## Safety

- Laser off when a recording stops, when the program closes, and on any error. Use `try/finally` so this happens even after an exception.
- Max laser power comes from a config file. Neither the GUI nor a protocol can go above it.
- Laser state must always be visible in the GUI.
- Galvos to park position when not stimulating.

## Data flow

- Movie writing, aux writing and display are separate jobs. Only the display may drop data. A slow GUI must never cause lost frames or aux samples.
