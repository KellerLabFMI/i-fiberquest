"""Start the FiberQuest window: `uv run fiberquest` or `uv run python -m fiberquest.gui.app`."""

import sys

from PyQt6 import QtWidgets

from labstyle import apply_plot_style, apply_style

from fiberquest.engine.config import load_config
from fiberquest.engine.engine_process import EngineProcess
from fiberquest.gui.main_window import RESCUE_WINDOW_MODULE, MainWindow


def start_engine(config):
    """Start the acquisition process with the camera named in the config.

    Uses the simulated camera if that one cannot be opened. Returns the engine,
    the name of the camera in use and a problem text ("" if all went well).
    """
    name = config.default_camera
    try:
        return EngineProcess(name, config, RESCUE_WINDOW_MODULE), name, ""
    except Exception as error:
        problem = f"The camera '{name}' could not be opened: {error} Using the simulated camera instead."
    return EngineProcess("simulated", config, RESCUE_WINDOW_MODULE), "simulated", problem


def main():
    app = QtWidgets.QApplication(sys.argv)
    # The look of the whole app comes from labstyle (lab GUI guidelines).
    # These two calls are the only place where it is set, before any window or plot is made.
    apply_style(app)
    apply_plot_style()
    config = load_config()
    engine, camera_name, problem = start_engine(config)
    window = MainWindow(config, engine, camera_name)
    if problem:
        window.problems.add(problem)  # stays on screen until acknowledged
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
