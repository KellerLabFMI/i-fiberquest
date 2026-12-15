"""Start the zapmap window: `uv run zapmap` or `uv run python -m zapmap.gui.app`."""

import sys

from PyQt6 import QtWidgets

from zapmap.engine.engine_process import EngineProcess
from zapmap.engine.config import load_config
from zapmap.gui.main_window import RESCUE_WINDOW_MODULE, MainWindow
from zapmap.gui.theme import apply_theme


def start_engine(config):
    """Start the acquisition process with the camera named in the config.

    Uses the simulated camera if that one cannot be opened.
    """
    name = config.default_camera
    try:
        engine = EngineProcess(name, config, RESCUE_WINDOW_MODULE)
    except Exception as error:
        QtWidgets.QMessageBox.warning(
            None, "Camera", f"{error}\n\nUsing the simulated camera instead."
        )
        name = "simulated"
        engine = EngineProcess(name, config, RESCUE_WINDOW_MODULE)
    return engine, name


def main():
    app = QtWidgets.QApplication(sys.argv)
    apply_theme(app)  # before any window or plot is made
    config = load_config()
    engine, camera_name = start_engine(config)
    window = MainWindow(config, engine, camera_name)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
