"""Dialog with the settings of the online analysis widgets, one page per widget.

Each page is built from the list the widget reports (list_settings), so a new
widget brings its own page and needs no change here.
"""

from PyQt6 import QtWidgets

from zapmap.gui.settings_form import SettingsForm


class OnlineAnalysisDialog(QtWidgets.QDialog):
    def __init__(self, widgets, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Online analysis settings")
        self.widgets = widgets
        self.forms = []

        tabs = QtWidgets.QTabWidget()
        for widget in widgets:
            form = SettingsForm()
            form.rebuild(widget.list_settings())
            page = QtWidgets.QWidget()
            page_layout = QtWidgets.QVBoxLayout(page)
            page_layout.addWidget(form)
            page_layout.addStretch()
            tabs.addTab(page, widget.title)
            self.forms.append(form)

        note = QtWidgets.QLabel("Changing these settings clears the trials collected so far.")
        note.setWordWrap(True)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(note)
        layout.addWidget(buttons)
        self.setMinimumWidth(420)

    def changed_values(self):
        """Return {widget settings_name: {setting name: new value}} for changed pages."""
        changed = {}
        for widget, form in zip(self.widgets, self.forms):
            values = form.changed_values()
            if values:
                changed[widget.settings_name] = values
        return changed
