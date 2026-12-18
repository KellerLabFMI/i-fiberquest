"""Small window shown when the main window disappeared during an experiment.

The acquisition process starts this program by itself
(python -m fiberquest.gui.rescue_window <port>). The recording goes on to its
planned end; this window shows the progress and has a Stop button, so the
user always sees that something is running and can always stop it.
"""

import os
import sys

from PyQt6 import QtCore, QtWidgets

from fiberquest.engine.engine_process import KEY_VARIABLE, EngineLink, RemoteBoard, RemoteLaser, RemoteRecorder
from fiberquest.gui import theme

POLL_INTERVAL_MS = 500


def format_duration(seconds):
    if seconds < 120:
        return f"{seconds:.0f} s"
    return f"{seconds / 60:.1f} min"


class RescueWindow(QtWidgets.QWidget):
    def __init__(self, link):
        super().__init__()
        self.link = link
        self.recorder = RemoteRecorder(link)
        self.board = RemoteBoard(link)
        self.laser = RemoteLaser(link)
        self.finished = False
        self.setWindowTitle("FiberQuest: recording continues")
        # Stay above other windows, so it is not overlooked.
        self.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint, True)

        self.state_label = QtWidgets.QLabel("RECORDING CONTINUES")
        self.state_label.setObjectName("stateLabel")
        self.state_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        theme.set_style_flag(self.state_label, "recording", True)

        self.explanation_label = QtWidgets.QLabel(
            "The main window closed unexpectedly. The recording is still running "
            "and will finish by itself. Keep this window open."
        )
        self.explanation_label.setWordWrap(True)

        self.stack_label = QtWidgets.QLabel()
        self.frames_label = QtWidgets.QLabel()
        self.time_left_label = QtWidgets.QLabel()
        self.dropped_label = QtWidgets.QLabel()
        self.laser_label = QtWidgets.QLabel()
        self.progress_bar = QtWidgets.QProgressBar()
        self.error_label = QtWidgets.QLabel()
        self.error_label.setWordWrap(True)
        theme.set_style_flag(self.error_label, "error", True)

        form = QtWidgets.QFormLayout()
        form.addRow("Stack", self.stack_label)
        form.addRow("Frames saved", self.frames_label)
        form.addRow("Time left", self.time_left_label)
        form.addRow("Dropped frames", self.dropped_label)
        form.addRow("Laser", self.laser_label)

        self.stop_button = QtWidgets.QPushButton("Stop recording now")
        self.stop_button.setObjectName("stopButton")
        self.stop_button.clicked.connect(self.stop_recording)
        self.close_button = QtWidgets.QPushButton("Close")
        self.close_button.clicked.connect(self.close)
        self.close_button.hide()

        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.state_label)
        layout.addWidget(self.explanation_label)
        layout.addLayout(form)
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.error_label)
        layout.addWidget(self.stop_button)
        layout.addWidget(self.close_button)
        self.resize(420, 330)

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.update_status)
        self.timer.start(POLL_INTERVAL_MS)
        self.update_status()

    def laser_state_text(self):
        """Gate and emission, as the acquisition process reports them."""
        try:
            gate_open = self.board.status()["laser_on"]
            laser = self.laser.status()
        except Exception as error:
            return f"unknown ({error})"
        text = f"gate {'OPEN' if gate_open else 'closed'}"
        if laser["laser"] != "none":
            if not laser["connected"]:
                emission = "unknown (no USB link)"
            else:
                emission = "ON" if laser["emission_on"] else "off"
            text += f", emission {emission}"
        return text

    def update_status(self):
        try:
            status = self.recorder.status()
        except RuntimeError as error:
            # The acquisition process itself is gone. Nothing more to show.
            self.timer.stop()
            self.show_finished("Acquisition stopped", str(error))
            return

        self.laser_label.setText(self.laser_state_text())
        saved = status["frames_saved"]
        planned = status["frames_planned"]
        self.stack_label.setText(str(status["stack_name"] or "-"))
        self.dropped_label.setText(str(status["frames_dropped"]))
        theme.set_style_flag(self.dropped_label, "warning", status["frames_dropped"] > 0)
        self.error_label.setText(f"Error: {status['error']}" if status["error"] else "")

        if planned:
            self.frames_label.setText(f"{saved} / {planned}")
            self.progress_bar.setRange(0, planned)
            self.progress_bar.setValue(min(saved, planned))
            if status["frame_rate_hz"] > 0:
                seconds_left = max(planned - saved, 0) / status["frame_rate_hz"]
                self.time_left_label.setText(format_duration(seconds_left))
        else:
            # A recording without a planned length runs until Stop is pressed.
            self.frames_label.setText(str(saved))
            self.progress_bar.setRange(0, 0)
            self.time_left_label.setText("until stopped")

        if not status["recording"] and not self.finished:
            self.recorder.stop()  # tidy up: stops the camera, the files are already closed
            self.timer.stop()
            self.show_finished(
                "Recording finished",
                f"{saved} frames were saved as {status['stack_name']}. "
                "You can close this window and start FiberQuest again.",
            )

    def show_finished(self, state_text, explanation):
        self.finished = True
        self.state_label.setText(state_text)
        theme.set_style_flag(self.state_label, "recording", False)
        self.explanation_label.setText(explanation)
        self.time_left_label.setText("-")
        self.stop_button.hide()
        self.close_button.show()

    def stop_recording(self):
        answer = QtWidgets.QMessageBox.question(
            self, "Stop recording", "Stop the recording now? The frames saved so far are kept."
        )
        if answer == QtWidgets.QMessageBox.StandardButton.Yes:
            self.recorder.stop()
            self.update_status()

    def closeEvent(self, event):
        if not self.finished:
            # Closing must not hide a running recording.
            QtWidgets.QMessageBox.information(
                self,
                "Recording continues",
                "The recording is still running. Use 'Stop recording now' to end it, "
                "or wait until it has finished.",
            )
            event.ignore()
            return
        self.link.close()  # ends the acquisition process, which closes the camera
        event.accept()


def main():
    port = int(sys.argv[1])
    key = bytes.fromhex(os.environ[KEY_VARIABLE])
    app = QtWidgets.QApplication(sys.argv)
    theme.apply_theme(app)
    window = RescueWindow(EngineLink(port, key))
    window.show()
    app.beep()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
