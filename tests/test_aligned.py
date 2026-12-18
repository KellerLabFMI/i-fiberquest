import numpy as np

from fiberquest.engine.aligned import TrialStore, trial_dff


def make_store():
    store = TrialStore(n_before=5, n_after=10, max_trials=2)
    store.reset(2)
    return store


def samples(first, last):
    frames = np.arange(first, last + 1)
    values = np.column_stack([frames * 1.0, frames * 2.0])
    return frames, values


def test_trial_is_cut_around_the_trigger_once_all_samples_are_here():
    store = make_store()
    assert store.add_samples(*samples(1, 25)) == 0
    assert store.add_trigger(20, 2.0) == 0  # frames after the trigger are still missing
    assert store.add_samples(*samples(26, 30)) == 1
    trials = store.trials(2.0)
    assert trials.shape == (1, 16, 2)
    assert trials[0, 0, 0] == 15 and trials[0, 5, 0] == 20 and trials[0, -1, 0] == 30
    assert list(store.time_axis()[[0, 5, -1]]) == [-5, 0, 10]
    assert store.powers() == [2.0]


def test_trials_are_grouped_by_power_and_the_oldest_are_forgotten():
    store = make_store()
    store.add_samples(*samples(1, 200))
    for frame, power in [(20, 1.0), (40, 2.0), (60, 1.0), (80, 1.0)]:
        store.add_trigger(frame, power)
    assert store.powers() == [1.0, 2.0]
    assert store.trials(2.0).shape[0] == 1
    kept = store.trials(1.0)
    assert kept.shape[0] == 2  # max_trials
    assert list(kept[:, 5, 0]) == [60, 80]


def test_trial_with_missing_samples_is_not_used():
    store = make_store()
    store.add_samples(*samples(1, 18))
    store.add_samples(*samples(22, 40))  # frames 19 to 21 never arrived
    assert store.add_trigger(20, 1.0) == 0
    assert store.add_trigger(3, 1.0) == 0  # starts before the first sample
    assert store.powers() == []


def test_camera_restart_forgets_everything():
    store = make_store()
    store.add_samples(*samples(1, 50))
    store.add_trigger(20, 1.0)
    store.add_samples(*samples(1, 5))
    assert store.powers() == []


def test_trial_dff_subtracts_the_offset_and_uses_the_time_before_the_trigger():
    trials = np.full((1, 6, 1), 300.0)
    trials[0, 3:, 0] = 400.0
    result = trial_dff(trials, n_before=3, offset=100)
    assert np.allclose(result[0, :3, 0], 0.0)
    assert np.allclose(result[0, 3:, 0], 0.5)  # (300 - 200) / 200
