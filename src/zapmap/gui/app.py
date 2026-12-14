"""Start the zapmap window: `uv run zapmap` or `uv run python -m zapmap.gui.app`."""

import sys

import pyqtgraph as pg
from PyQt6 import QtWidgets

from zapmap.engine.camera import create_camera
from zapmap.engine.config import load_config
from zapmap.gui.main_window import MainWindow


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
    # Images are (height, width): the first index is the row.
    pg.setConfigOptions(imageAxisOrder="row-major")

    app = QtWidgets.QApplication(sys.argv)
    config = load_config()
    camera, camera_name = open_default_camera(config)
    window = MainWindow(config, camera, camera_name)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
