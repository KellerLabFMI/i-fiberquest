"""Log file of the acquisition process: logs/fiberquest_engine.log in the repository.

Errors with their full details, and the camera settings at every start, are
written here, so a problem on the rig can be sent to someone who was not there.
The file is kept small: when it reaches about 1 MB a new one is started and
three old ones are kept.
"""

import logging
from logging.handlers import RotatingFileHandler

from fiberquest.engine.config import REPO_ROOT

LOG_FOLDER = REPO_ROOT / "logs"
LOG_FILE = LOG_FOLDER / "fiberquest_engine.log"


def start_log_file(path=None):
    """Send all "fiberquest" log messages to the log file. Returns the logger."""
    path = LOG_FILE if path is None else path
    logger = logging.getLogger("fiberquest")
    logger.setLevel(logging.INFO)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger.addHandler(handler)
    except OSError:
        pass  # no log file is not a reason to stop acquiring
    return logger
