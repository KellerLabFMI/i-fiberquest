"""Traces cut around stimulation triggers, for the online display.

A trial is a short piece of the raw ROI traces around one trigger: n_before
samples before the trigger frame, the trigger frame, and n_after samples after
it. Trials are kept in memory only, as raw values, grouped by stimulation
power. dF/F is computed when it is shown (trial_dff), so the stored data
never depend on how the baseline is defined. Nothing here is written to disk;
the saved traces and movie are not touched.
"""

import numpy as np

# Raw samples kept in addition to one trial length, so that a trigger that is
# reported a little late still finds its samples.
EXTRA_SAMPLES_KEPT = 2000


class TrialStore:
    def __init__(self, n_before=50, n_after=150, max_trials=50):
        self.n_before = int(n_before)
        self.n_after = int(n_after)
        self.max_trials = int(max_trials)  # per power; the oldest are forgotten
        self.reset(0)

    def reset(self, n_rois):
        """Forget everything. Used when the ROIs change or the camera starts again."""
        self.n_rois = n_rois
        self._frame_numbers = np.zeros(0, dtype=np.int64)
        self._values = np.zeros((0, n_rois), dtype=np.float64)
        self._waiting = []  # triggers whose samples after the trigger are not all here yet
        self._trials = {}  # power -> list of arrays (n_samples, n_rois)

    def add_samples(self, frame_numbers, values):
        """Add raw samples (one row per frame). Returns how many trials became complete."""
        frame_numbers = np.asarray(frame_numbers, dtype=np.int64)
        values = np.asarray(values, dtype=np.float64)
        if len(frame_numbers) == 0:
            return 0
        # A lower frame number means the camera was started again.
        if len(self._frame_numbers) > 0 and frame_numbers[0] <= self._frame_numbers[-1]:
            self.reset(self.n_rois)
        n_kept = self.n_before + self.n_after + 1 + EXTRA_SAMPLES_KEPT
        self._frame_numbers = np.concatenate([self._frame_numbers, frame_numbers])[-n_kept:]
        self._values = np.concatenate([self._values, values])[-n_kept:]
        return self._finish_waiting()

    def add_trigger(self, frame_number, power):
        """A stimulation started at this frame. Returns how many trials became complete."""
        self._waiting.append((int(frame_number), power))
        return self._finish_waiting()

    def _finish_waiting(self):
        n_finished = 0
        still_waiting = []
        for frame_number, power in self._waiting:
            if len(self._frame_numbers) == 0 or self._frame_numbers[-1] < frame_number + self.n_after:
                still_waiting.append((frame_number, power))
                continue
            first = np.searchsorted(self._frame_numbers, frame_number - self.n_before)
            last = first + self.n_before + self.n_after
            # Use the trial only if every one of its samples is here, with no gap.
            complete = (
                last < len(self._frame_numbers)
                and self._frame_numbers[first] == frame_number - self.n_before
                and self._frame_numbers[last] == frame_number + self.n_after
            )
            if complete:
                trials = self._trials.setdefault(power, [])
                trials.append(self._values[first : last + 1].copy())
                del trials[: -self.max_trials]
                n_finished += 1
        self._waiting = still_waiting
        return n_finished

    def powers(self):
        """All stimulation powers that have at least one trial, lowest first."""
        return sorted(self._trials)

    def trials(self, power):
        """Raw trials of one power: array (n_trials, n_samples, n_rois)."""
        trials = self._trials.get(power, [])
        if not trials:
            return np.zeros((0, self.n_before + self.n_after + 1, self.n_rois))
        return np.array(trials)

    def time_axis(self):
        """Frames from the trigger for each sample of a trial: -n_before ... n_after."""
        return np.arange(-self.n_before, self.n_after + 1)


def trial_dff(trials, n_before, offset=0.0):
    """dF/F of each trial: (F - F0) / F0.

    trials: raw values, array (n_trials, n_samples, n_rois).
    offset: the camera bias offset in counts; it is subtracted first, so F is
    the light signal only. No background ROI is subtracted.
    F0 is the mean of F over the n_before samples before the trigger, for each
    trial and ROI. Where F0 is zero or less the result is NaN.
    """
    f = np.asarray(trials, dtype=np.float64) - offset
    f0 = f[:, :n_before].mean(axis=1, keepdims=True)
    f0 = np.where(f0 > 0, f0, np.nan)
    return (f - f0) / f0
