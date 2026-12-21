import pytest

from fiberquest.engine import protocol as p

FIBERS = {1: "V1 left", 2: "V1 right", 3: "empty"}


def example():
    conditions = p.fill_combinations([(1, "V1 left"), (2, "V1 right")], [1, 5])
    return p.Protocol(name="test", blocks=5, conditions=conditions)


def test_fill_combinations_gives_one_row_per_combination():
    rows = p.fill_combinations([(1, "a"), (2, "b"), (3, "c")], [1, 5])
    assert len(rows) == 6
    assert rows[0] == p.Condition(1, "a", 1.0)


def test_save_and_load_give_the_same_protocol(tmp_path):
    protocol = example()
    p.save_protocol(tmp_path, protocol)
    assert p.list_protocols(tmp_path) == ["test"]
    assert p.load_protocol(tmp_path, "test") == protocol
    p.delete_protocol(tmp_path, "test")
    assert p.list_protocols(tmp_path) == []


def test_unreadable_file_is_refused():
    with pytest.raises(ValueError):
        p.protocol_from_dict({"conditions": [{"fiber": 1}]})
    with pytest.raises(ValueError):
        p.protocol_from_dict({"blocks": "many"})


def test_good_protocol_has_no_problems():
    assert p.check_protocol(example(), FIBERS, max_power_mw=75) == []


def test_checks_find_the_problems():
    protocol = example()
    protocol.conditions.append(p.Condition(9, "gone", 1))
    protocol.conditions.append(p.Condition(1, "V1 left", 100))
    protocol.stim_ms = 5
    protocol.post_max_ms = 10
    texts = " ".join(x.text for x in p.check_protocol(protocol, FIBERS, max_power_mw=75))
    assert "fiber 9 is not in the fiber set" in texts
    assert "above the laser limit" in texts
    assert "shorter than one frame" in texts
    assert "longest post time" in texts


def test_changed_fiber_name_is_a_warning_only():
    protocol = example()
    problems = p.check_protocol(protocol, {1: "renamed", 2: "V1 right"}, max_power_mw=75)
    assert problems and not p.has_errors(problems)


def test_fiber_not_found_by_the_scan_is_an_error():
    problems = p.check_protocol(example(), FIBERS, max_power_mw=75, found_fibers={1})
    assert p.has_errors(problems)


def test_every_block_has_each_condition_once():
    protocol = example()
    schedule = p.make_schedule(protocol, seed=1)
    assert len(schedule.trials) == 20
    for block in range(1, 6):
        in_block = [t.condition for t in schedule.trials if t.block == block]
        assert sorted(in_block, key=repr) == sorted(protocol.conditions, key=repr)


def test_same_seed_gives_the_same_schedule():
    protocol = example()
    assert p.make_schedule(protocol, seed=7) == p.make_schedule(protocol, seed=7)
    assert p.make_schedule(protocol, seed=7) != p.make_schedule(protocol, seed=8)


def test_times_are_laid_out_in_frames():
    protocol = example()
    schedule = p.make_schedule(protocol, seed=3)
    first = schedule.trials[0]
    assert first.start_frame == 1500  # 30 s baseline at 20 ms per frame
    assert first.stim_frame == 1600  # 2 s pre
    assert first.stim_frames == 50  # 1 s of one pulse per frame
    frame = first.start_frame
    for trial in schedule.trials:
        assert trial.start_frame == frame
        assert 150 <= trial.post_frames <= 300
        frame += 100 + trial.stim_frames + trial.post_frames
    assert schedule.total_frames == frame + 1500
    posts = {t.post_frames for t in schedule.trials}
    assert len(posts) > 5  # really random


def test_never_the_same_fiber_twice_in_a_row():
    protocol = example()
    protocol.never_same_fiber_twice = True
    protocol.blocks = 30
    fibers = [t.condition.fiber for t in p.make_schedule(protocol, seed=5).trials]
    assert all(a != b for a, b in zip(fibers, fibers[1:]))


def test_never_twice_with_one_fiber_is_refused():
    protocol = p.Protocol(
        blocks=2,
        never_same_fiber_twice=True,
        conditions=p.fill_combinations([(1, "a")], [1, 5]),
    )
    assert p.has_errors(p.check_protocol(protocol, {1: "a"}, max_power_mw=75))
    with pytest.raises(ValueError):
        p.make_schedule(protocol, seed=1)


def test_schedule_table():
    schedule = p.make_schedule(example(), seed=2)
    table = p.schedule_table(schedule)
    assert list(table) == [
        "trial", "block", "fiber", "name", "power_mw", "start_frame", "stim_frame",
        "stim_frames", "post_frames",
    ]
    assert all(len(column) == 20 for column in table.values())
    assert table["trial"] == list(range(1, 21))
