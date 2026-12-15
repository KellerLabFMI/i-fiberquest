"""A label for a file path that may be longer than the space it has."""

from PyQt6 import QtCore, QtWidgets


class PathLabel(QtWidgets.QLabel):
    """Shows a path. If it does not fit, the start is replaced by "..." so the
    end of the path stays visible. The tooltip always holds the full path."""

    def __init__(self):
        super().__init__()
        self.full_text = ""
        # Let the layout make the label narrower than its text.
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred
        )
        self.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)

    def set_path(self, path):
        self.full_text = str(path)
        self.setToolTip(self.full_text)
        self.show_fitting_text()

    def show_fitting_text(self):
        shown = self.fontMetrics().elidedText(
            self.full_text, QtCore.Qt.TextElideMode.ElideLeft, self.width()
        )
        self.setText(shown)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.show_fitting_text()
