"""The look of the GUI comes from the folder labstyle and from nowhere else.

These are the three searches of the lab GUI guidelines (guidelines/03-styling.md):
the project's own code holds no color code, no setStyleSheet and no QFont(.
"""

import re
from pathlib import Path

SOURCE_FOLDER = Path(__file__).parent.parent / "src" / "fiberquest"
# A "#" followed by six hex digits, a style sheet set by hand, a font made by hand.
FORBIDDEN = re.compile(r"#[0-9a-fA-F]{6}\b|setStyleSheet|QFont\(")


def test_no_colors_fonts_or_style_sheets_outside_labstyle():
    found = []
    for path in sorted(SOURCE_FOLDER.rglob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if FORBIDDEN.search(line):
                found.append(f"{path.relative_to(SOURCE_FOLDER)}:{number}: {line.strip()}")
    assert not found, "\n".join(found)


def test_the_engine_does_not_use_the_style():
    for path in sorted((SOURCE_FOLDER / "engine").rglob("*.py")):
        assert "labstyle" not in path.read_text(encoding="utf-8"), path
