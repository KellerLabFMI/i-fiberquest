"""Shared test setup."""

import pytest

from fiberquest.engine import config


@pytest.fixture(autouse=True)
def keep_the_real_configuration_file(tmp_path, monkeypatch):
    """The app saves its settings to the configuration file. In a test that
    must be a file of the test, never config/fiberquest.yaml of the repository."""
    monkeypatch.setattr(config, "DEFAULT_CONFIG_PATH", tmp_path / "fiberquest.yaml")
