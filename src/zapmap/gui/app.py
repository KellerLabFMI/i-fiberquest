"""Start the zapmap window: `uv run zapmap` or `uv run python -m zapmap.gui.app`."""

import sys

from PyQt6 import QtWidgets

from zapmap.engine.camera import create_camera
from zapmap.engine.config import load_config
from zapmap.gui.main_window import MainWindow
from zapmap.gui.theme import apply_theme


def open_default_camera(config):
    """Open the camera named in the config. Use the simulated one if that fails."""
    name = config.default_camera
    try:
        camera = create_camera(name)
        camera.open()
    except Exception as error:
        QtWidgets.QMessageBox.warning(
            None, "Camera", f"{error}\n\nUsing the simulated camera instead."
        )
        name = "simulated"
        camera = create_camera(name)
        camera.open()
    return camera, name


def main():
    app = QtWidgets.QApplication(sys.argv)
    apply_theme(app)  # before any window or plot is made
    config = load_config()
    camera, camera_name = open_default_camera(config)
    window = MainWindow(config, camera, camera_name)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
