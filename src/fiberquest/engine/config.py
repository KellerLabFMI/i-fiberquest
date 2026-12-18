"""Program settings, read from and written to a YAML text file.

The default file is config/fiberquest.yaml in the repository root.
"""

from dataclasses import dataclass, field
from pathlib import Path

import yaml

# <repo>/src/fiberquest/engine/config.py -> <repo>
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "fiberquest.yaml"

DEFAULT_POWER_PRESETS_MW = [1.0, 2.5, 5.0, 25.0]

_FILE_HEADER = """\
# FiberQuest settings. Plain text; edit by hand or from the app.
# Relative paths are taken from the repository root.
#
# save_folder:    where recordings are written
# stack_id_file:  text file holding the last used stackID (one number)
# default_camera: simulated or prime95b
# file_prefix:    file names are <file_prefix><stackID>, for example S1-T123
# fiber_set_folder: where the named fiber sets (ROIs of a patch cable) are kept
# fiber_set:      the fiber set that is loaded when the app starts
# protocol_folder: where the stimulation protocols are kept
# no_stimulation_ms: length of an experiment without stimulation, in ms
# experiment_recipe: how every experiment is recorded (engine/recipe.py);
#                 only values that differ from the defaults need to be here
# online_analysis: settings of the online analysis widgets, one block per widget
# laser_power_presets_mw: the four power preset buttons of the Laser group
# hardware:       NI board, galvo mirrors, laser gate and laser USB link
#                 (see engine/daq.py and engine/laser.py); only values that
#                 differ from the defaults need to be here.
#                 laser_max_power_mw: highest laser power setting FiberQuest may
#                 send. Edit it only while FiberQuest is closed: the app writes
#                 this file from what it holds in memory.
"""


@dataclass
class Config:
    save_folder: str
    stack_id_file: str
    default_camera: str = "simulated"
    file_prefix: str = "S1-T"
    fiber_set_folder: str = str(REPO_ROOT / "config" / "fiber_sets")
    fiber_set: str = ""  # name of the fiber set in use; "" means none
    protocol_folder: str = str(REPO_ROOT / "config" / "protocols")
    # Settings of the online analysis widgets: {widget name: {setting name: value}}.
    online_analysis: dict = field(default_factory=dict)
    # Board, galvo and laser gate settings: {setting name: value}. Missing ones
    # take the defaults of engine/daq.py.
    hardware: dict = field(default_factory=dict)
    # Powers of the four preset buttons in the Laser group, in mW.
    laser_power_presets_mw: list = field(default_factory=lambda: list(DEFAULT_POWER_PRESETS_MW))
    # The experiment recipe: {setting name: value}. Missing ones take the
    # defaults of engine/recipe.py.
    experiment_recipe: dict = field(default_factory=dict)
    # Length of an experiment that only records ("No stimulation"), in ms.
    no_stimulation_ms: float = 300000.0


def _absolute(path_text):
    """Turn a path from the file into an absolute path (relative to the repo root)."""
    path = Path(str(path_text)).expanduser()
    if not path.is_absolute():
        path = REPO_ROOT / path
    return str(path)


def load_config(path=None):
    """Read the configuration file. A missing file gives the default values."""
    path = Path(path) if path is not None else DEFAULT_CONFIG_PATH

    values = {}
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            values = yaml.safe_load(f) or {}
        if not isinstance(values, dict):
            raise ValueError(f"Configuration file {path} must contain 'name: value' lines.")

    return Config(
        save_folder=_absolute(values.get("save_folder", "data")),
        stack_id_file=_absolute(values.get("stack_id_file", "data/stackid.txt")),
        default_camera=str(values.get("default_camera", "simulated")),
        file_prefix=str(values.get("file_prefix", "S1-T")),
        fiber_set_folder=_absolute(values.get("fiber_set_folder", "config/fiber_sets")),
        fiber_set=str(values.get("fiber_set") or ""),
        protocol_folder=_absolute(values.get("protocol_folder", "config/protocols")),
        online_analysis=dict(values.get("online_analysis") or {}),
        hardware=dict(values.get("hardware") or {}),
        laser_power_presets_mw=_power_presets(values.get("laser_power_presets_mw")),
        experiment_recipe=dict(values.get("experiment_recipe") or {}),
        no_stimulation_ms=float(values.get("no_stimulation_ms", 300000.0)),
    )


def _power_presets(values):
    """Four powers in mW. Missing or unreadable entries take the default."""
    presets = list(DEFAULT_POWER_PRESETS_MW)
    if isinstance(values, list):
        for index, value in enumerate(values[: len(presets)]):
            try:
                presets[index] = max(float(value), 0.0)
            except (TypeError, ValueError):
                pass
    return presets


def save_config(config, path=None):
    """Write the configuration to the file that load_config reads."""
    path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)

    values = {
        "save_folder": str(config.save_folder),
        "stack_id_file": str(config.stack_id_file),
        "default_camera": str(config.default_camera),
        "file_prefix": str(config.file_prefix),
        "fiber_set_folder": str(config.fiber_set_folder),
        "fiber_set": str(config.fiber_set),
        "protocol_folder": str(config.protocol_folder),
        "online_analysis": config.online_analysis,
        "hardware": config.hardware,
        "laser_power_presets_mw": [float(value) for value in config.laser_power_presets_mw],
        "experiment_recipe": config.experiment_recipe,
        "no_stimulation_ms": float(config.no_stimulation_ms),
    }
    with open(path, "w", encoding="utf-8") as f:
        f.write(_FILE_HEADER)
        f.write("\n")
        yaml.safe_dump(values, f, sort_keys=False, allow_unicode=True)
