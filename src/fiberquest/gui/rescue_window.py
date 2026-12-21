"""Small window shown when the main window disappeared during an experiment.

The acquisition process starts this program by itself
(python -m fiberquest.gui.rescue_window <port>). The recording goes on to its
planned end; this window shows the progress and has a Stop button, so the
user always sees that something is running and can always stop it.
"""

import os
import sys

from PyQt6 import QtCore, QtWidgets

from labstyle import SIZE, ProblemStrip, StatusDot, apply_style, set_kind

from fiberquest.engine.engine_process import KEY_VARIABLE, EngineLink, RemoteBoard, RemoteLaser, RemoteRecorder
from fiberquest.gui.parts import add_readout, icon, numbers_label, readout_grid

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

        # What is going on, in words: a dot with the state, as in the main window.
        self.state_dot = StatusDot("active", "Recording continues")
        # Errors and lost frames stay here until acknowledged.
        self.problems = ProblemStrip()
        self.reported_error = None
        self.loss_reported = False

        self.explanation_label = QtWidgets.QLabel(
            "The main window closed unexpectedly. The recording is still running "
            "and will finish by itself. Keep this window open."
        )
        self.explanation_label.setWordWrap(True)

        self.stack_label = numbers_label()
        self.frames_label = numbers_label()
        self.time_left_label = numbers_label()
        self.lost_dot = StatusDot("ok", "0")
        self.shown_lost = 0
        self.laser_label = QtWidgets.QLabel()
        # A thin bar; the numbers are in "Frames saved" above it.
        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setTextVisible(False)

        readouts = readout_grid()
        add_readout(readouts, "Stack", self.stack_label)
        add_readout(readouts, "Frames saved", self.frames_label)
        add_readout(readouts, "Time left", self.time_left_label)
        add_readout(readouts, "Frames lost", self.lost_dot)
        add_readout(readouts, "Laser", self.laser_label)

        # Stopping a recording ends the data: a danger button.
        self.stop_button = QtWidgets.QPushButton("Stop recording now")
        set_kind(self.stop_button, "danger")
        self.stop_button.setIcon(icon("stop", "on_error"))
        self.stop_button.clicked.connect(self.stop_recording)
        self.close_button = QtWidgets.QPushButton("Close window")
        self.close_button.clicked.connect(self.close)
        self.close_button.hide()

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(SIZE["padding"], SIZE["padding"], SIZE["padding"], SIZE["padding"])
        layout.setSpacing(SIZE["padding"])
        layout.addWidget(self.state_dot)
        layout.addWidget(self.problems)
        layout.addWidget(self.explanation_label)
        layout.addLayout(readouts)
        layout.addWidget(self.progress_bar)
        layout.addStretch()
        layout.addWidget(self.stop_button)
        layout.addWidget(self.close_button)
        self.resize(440, 340)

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
        text = f"Gate {'open' if gate_open else 'closed'}"
        if laser["laser"] != "none":
            if not laser["connected"]:
                emission = "unknown (no USB link)"
            else:
                emission = "on" if laser["emission_on"] else "off"
            text += f", emission {emission}"
        return text

    def update_status(self):
        try:
            status = self.recorder.status()
        except RuntimeError as error:
            # The acquisition process itself is gone. Nothing more to show.
            self.timer.stop()
            self.show_finished("error", "Acquisition stopped", str(error))
            return

        self.laser_label.setText(self.laser_state_text())
        saved = status["frames_saved"]
        planned = status["frames_planned"]
        self.stack_label.setText(str(status["stack_name"] or "-"))
        lost = status["frames_dropped"]
        if lost != self.shown_lost:
            self.shown_lost = lost
            self.lost_dot.set_status("error" if lost else "ok", str(lost))
        if lost > 0 and not self.loss_reported:
            self.loss_reported = True
            self.problems.add("Frames are being lost. The count is under Frames lost.")
        if status["error"] and status["error"] != self.reported_error:
            self.problems.add(f"Acquisition error: {status['error']}")
        self.reported_error = status["error"]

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
            if lost > 0:
                state = ("error", f"Saved with {lost} frames lost")
            else:
                state = ("ok", "Saved")
            self.show_finished(
                *state,
                f"{saved} frames were saved as {status['stack_name']}. "
                "You can close this window and start FiberQuest again.",
            )

    def show_finished(self, status, state_text, explanation):
        self.finished = True
        self.state_dot.set_status(status, state_text)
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
    apply_style(app)
    window = RescueWindow(EngineLink(port, key))
    window.show()
    app.beep()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
