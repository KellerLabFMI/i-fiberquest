"""Stimulation protocols: the text file, the checks and the trial order.

A protocol holds only the stimulation (specification section 7). How the
camera records is fixed by the experiment recipe, so the frame period is
passed in where times have to be turned into frames.

A trial is: pre time, stimulation, post time. The stimulation is one laser
pulse in the dark gap of every frame for the given duration. The post time
is random, flat between a minimum and a maximum. Every block contains each
condition once, in shuffled order.

Each protocol is one text file <name>.yaml in the protocol folder.
"""

import random
from dataclasses import dataclass, field
from itertools import product
from pathlib import Path

import yaml

from fiberquest.engine.fiber_sets import check_name

DEFAULT_FRAME_MS = 20.0  # 50 Hz, the experiment recipe


@dataclass
class Condition:
    fiber: int  # number of the fiber in the fiber set: the reference
    name: str  # name of that fiber when the protocol was written: a check
    power_mw: float  # laser set power


@dataclass
class Protocol:
    name: str = ""
    baseline_before_ms: float = 30000.0
    baseline_after_ms: float = 30000.0
    blocks: int = 10
    pre_ms: float = 2000.0
    stim_ms: float = 1000.0  # length of the pulse train, the same in every trial
    post_min_ms: float = 3000.0
    post_max_ms: float = 6000.0
    never_same_fiber_twice: bool = False
    conditions: list = field(default_factory=list)


@dataclass
class Trial:
    number: int  # 1 for the first trial
    block: int  # 1 for the first block
    condition: Condition
    start_frame: int  # first frame of the pre time
    stim_frame: int  # frame of the first laser pulse
    stim_frames: int  # number of pulses, one per frame
    post_frames: int


@dataclass
class Schedule:
    """The planned experiment: every trial with its times in frames."""

    seed: int
    frame_ms: float
    trials: list
    total_frames: int


@dataclass
class Problem:
    is_error: bool  # False: a warning, the experiment may still start
    text: str


# ---------------------------------------------------------------- files


def _path(folder, name):
    return Path(folder) / f"{check_name(name)}.yaml"


def list_protocols(folder):
    """Names of all saved protocols, in alphabetical order."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    return sorted((path.stem for path in folder.glob("*.yaml")), key=str.lower)


def protocol_to_dict(protocol):
    """The protocol as plain values, in the layout of the text file."""
    return {
        "name": protocol.name,
        "baseline_before_ms": float(protocol.baseline_before_ms),
        "baseline_after_ms": float(protocol.baseline_after_ms),
        "blocks": int(protocol.blocks),
        "pre_ms": float(protocol.pre_ms),
        "stim_ms": float(protocol.stim_ms),
        "post_ms": {"min": float(protocol.post_min_ms), "max": float(protocol.post_max_ms)},
        "never_same_fiber_twice": bool(protocol.never_same_fiber_twice),
        "conditions": [
            {
                "fiber": int(c.fiber),
                "name": str(c.name),
                "power_mw": float(c.power_mw),
            }
            for c in protocol.conditions
        ],
    }


def protocol_from_dict(values):
    """Build a protocol from the values of a text file. Raises ValueError if they cannot be read."""
    if not isinstance(values, dict):
        raise ValueError("A protocol file must contain 'name: value' lines.")
    defaults = Protocol()
    post = values.get("post_ms") or {}
    if not isinstance(post, dict):
        raise ValueError("post_ms must have a min and a max, for example {min: 3000, max: 6000}.")
    try:
        conditions = [
            Condition(
                fiber=int(row["fiber"]),
                name=str(row.get("name", "")),
                power_mw=float(row["power_mw"]),
            )
            for row in (values.get("conditions") or [])
        ]
        return Protocol(
            name=str(values.get("name", "")),
            baseline_before_ms=float(values.get("baseline_before_ms", defaults.baseline_before_ms)),
            baseline_after_ms=float(values.get("baseline_after_ms", defaults.baseline_after_ms)),
            blocks=int(values.get("blocks", defaults.blocks)),
            pre_ms=float(values.get("pre_ms", defaults.pre_ms)),
            stim_ms=float(values.get("stim_ms", defaults.stim_ms)),
            post_min_ms=float(post.get("min", defaults.post_min_ms)),
            post_max_ms=float(post.get("max", defaults.post_max_ms)),
            never_same_fiber_twice=bool(values.get("never_same_fiber_twice", False)),
            conditions=conditions,
        )
    except KeyError as error:
        raise ValueError(f"A condition has no {error}.") from None
    except (TypeError, ValueError) as error:
        raise ValueError(f"The protocol has a value that cannot be read: {error}") from None


def load_protocol(folder, name):
    """Read the protocol with this name. The name of the file wins over a name inside it."""
    path = _path(folder, name)
    with open(path, "r", encoding="utf-8") as f:
        protocol = protocol_from_dict(yaml.safe_load(f) or {})
    protocol.name = path.stem
    return protocol


def save_protocol(folder, protocol):
    """Save the protocol under its name. A protocol with the same name is replaced."""
    path = _path(folder, protocol.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(protocol_to_dict(protocol), f, sort_keys=False, allow_unicode=True)
    return path


def delete_protocol(folder, name):
    """Delete the file of a protocol. Recordings keep their own copy."""
    _path(folder, name).unlink(missing_ok=True)


# ---------------------------------------------------------------- conditions


def fill_combinations(fibers, powers_mw):
    """One condition for every fiber with every power. fibers is a list of (number, name)."""
    return [
        Condition(fiber=int(number), name=str(name), power_mw=float(power))
        for (number, name), power in product(fibers, powers_mw)
    ]


def to_frames(time_ms, frame_ms=DEFAULT_FRAME_MS):
    """A time as a whole number of frames (nearest)."""
    return int(round(float(time_ms) / float(frame_ms)))


# ---------------------------------------------------------------- checks


def check_protocol(protocol, fibers, max_power_mw, frame_ms=DEFAULT_FRAME_MS, found_fibers=None):
    """Return the list of problems of this protocol (empty: ready to run).

    fibers:       {number: name} of the fiber set in use
    max_power_mw: the laser safety limit from the configuration file
    found_fibers: numbers of the fibers the last fiber scan found, or None
                  when this is not to be checked
    """
    problems = []

    def error(text):
        problems.append(Problem(True, text))

    if protocol.blocks < 1:
        error("The number of blocks must be 1 or more.")
    if protocol.baseline_before_ms < 0 or protocol.baseline_after_ms < 0:
        error("A baseline time cannot be negative.")
    if protocol.pre_ms < 0:
        error("The pre time cannot be negative.")
    if to_frames(protocol.stim_ms, frame_ms) < 1:
        error(f"The stimulation is shorter than one frame ({frame_ms:g} ms).")
    if protocol.post_min_ms < 0:
        error("The post time cannot be negative.")
    if protocol.post_max_ms < protocol.post_min_ms:
        error("The longest post time is shorter than the shortest post time.")
    if not protocol.conditions:
        error("The protocol has no conditions.")

    for row, condition in enumerate(protocol.conditions, start=1):
        where = f"Condition {row}"
        if condition.fiber not in fibers:
            error(f"{where}: fiber {condition.fiber} is not in the fiber set in use.")
        else:
            name_now = fibers[condition.fiber]
            if condition.name != name_now:
                problems.append(
                    Problem(
                        False,
                        f"{where}: fiber {condition.fiber} is called '{name_now}' now, "
                        f"the protocol says '{condition.name}'.",
                    )
                )
            if found_fibers is not None and condition.fiber not in found_fibers:
                error(f"{where}: fiber {condition.fiber} was not found by the fiber scan.")
        if condition.power_mw <= 0:
            error(f"{where}: the power must be above 0 mW.")
        elif condition.power_mw > max_power_mw:
            error(
                f"{where}: {condition.power_mw:g} mW is above the laser limit of {max_power_mw:g} mW."
            )

    fibers_used = {condition.fiber for condition in protocol.conditions}
    if protocol.never_same_fiber_twice and len(protocol.conditions) > 1 and len(fibers_used) < 2:
        error("'Never the same fiber twice in a row' needs at least two different fibers.")
    return problems


def has_errors(problems):
    return any(problem.is_error for problem in problems)


# ---------------------------------------------------------------- trial order


def _shuffled_block(conditions, rng, last_fiber, never_same_fiber_twice):
    """The conditions of one block in random order."""
    block = list(conditions)
    if not never_same_fiber_twice:
        rng.shuffle(block)
        return block
    for _ in range(10000):
        rng.shuffle(block)
        fibers = [last_fiber] + [condition.fiber for condition in block]
        if all(a != b for a, b in zip(fibers, fibers[1:])):
            return block
    raise ValueError(
        "No trial order without the same fiber twice in a row was found. "
        "Use more fibers or switch the option off."
    )


def make_schedule(protocol, seed=None, frame_ms=DEFAULT_FRAME_MS):
    """Draw the trial order and the post times, and lay the trials out in frames.

    Everything random is drawn here, before the start, so the length of the
    experiment is known. The same seed gives the same schedule.
    """
    if seed is None:
        seed = random.SystemRandom().randrange(2**31)
    rng = random.Random(seed)

    pre_frames = to_frames(protocol.pre_ms, frame_ms)
    stim_frames = max(to_frames(protocol.stim_ms, frame_ms), 1)
    post_min = to_frames(protocol.post_min_ms, frame_ms)
    post_max = max(to_frames(protocol.post_max_ms, frame_ms), post_min)

    trials = []
    frame = to_frames(protocol.baseline_before_ms, frame_ms)
    last_fiber = None
    for block_number in range(1, int(protocol.blocks) + 1):
        block = _shuffled_block(
            protocol.conditions, rng, last_fiber, protocol.never_same_fiber_twice
        )
        for condition in block:
            post_frames = rng.randint(post_min, post_max)  # flat, both ends included
            trials.append(
                Trial(
                    number=len(trials) + 1,
                    block=block_number,
                    condition=condition,
                    start_frame=frame,
                    stim_frame=frame + pre_frames,
                    stim_frames=stim_frames,
                    post_frames=post_frames,
                )
            )
            frame += pre_frames + stim_frames + post_frames
            last_fiber = condition.fiber
    frame += to_frames(protocol.baseline_after_ms, frame_ms)
    return Schedule(seed=seed, frame_ms=float(frame_ms), trials=trials, total_frames=frame)


def expected_frames(protocol, frame_ms=DEFAULT_FRAME_MS):
    """Length of the experiment with the middle post time, for showing while editing."""
    post = (protocol.post_min_ms + protocol.post_max_ms) / 2
    trial_ms = len(protocol.conditions) * (protocol.pre_ms + protocol.stim_ms + post)
    total_ms = protocol.baseline_before_ms + protocol.baseline_after_ms + protocol.blocks * trial_ms
    return to_frames(total_ms, frame_ms)


def schedule_table(schedule):
    """The trial list as columns {column name: list}, one entry per trial.

    Frames count from 0, so stim_frame is the index of the first stimulation
    frame in the movie when it is read with Python (stim_frame + 1 in MATLAB).
    """
    trials = schedule.trials
    return {
        "trial": [t.number for t in trials],
        "block": [t.block for t in trials],
        "fiber": [t.condition.fiber for t in trials],
        "name": [str(t.condition.name) for t in trials],
        "power_mw": [float(t.condition.power_mw) for t in trials],
        "start_frame": [t.start_frame for t in trials],
        "stim_frame": [t.stim_frame for t in trials],
        "stim_frames": [t.stim_frames for t in trials],
        "post_frames": [t.post_frames for t in trials],
    }
