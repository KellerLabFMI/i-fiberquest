import sys

import fiberquest.engine


def test_engine_does_not_import_qt():
    # The engine must work without the GUI, so importing it must not load Qt.
    qt_modules = [name for name in sys.modules if name.startswith("PyQt")]
    assert qt_modules == []
