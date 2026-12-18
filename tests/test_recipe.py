import pytest

from fiberquest.engine.config import Config, load_config, save_config
from fiberquest.engine.recipe import Recipe, recipe_from_values


def test_default_recipe_fits_with_a_little_spare():
    recipe = Recipe()
    recipe.check()
    assert recipe.readout_ms() == pytest.approx(3.29, abs=0.01)
    assert recipe.longest_exposure_ms() == pytest.approx(11.2, abs=0.02)
    assert 0 < recipe.spare_ms() < 0.5
    assert recipe.summary() == "50 Hz, 11 ms, 160 x 400"


def test_laser_pulse_starts_after_exposure_and_readout_and_ends_in_the_frame():
    recipe = Recipe()
    start = recipe.pulse_delay_ms()
    assert start > recipe.exposure_ms + recipe.readout_ms()
    assert start + recipe.pulse_ms < recipe.frame_ms


def test_recipe_that_does_not_fit_is_refused():
    with pytest.raises(ValueError, match="too long"):
        Recipe(rows=600).check()
    with pytest.raises(ValueError):
        Recipe(exposure_ms=12).check()


def test_recipe_is_kept_in_the_configuration_file(tmp_path):
    config = Config(save_folder=str(tmp_path), stack_id_file=str(tmp_path / "id.txt"))
    assert recipe_from_values(config.experiment_recipe) == Recipe()
    config.experiment_recipe = {"rows": 50, "exposure_ms": 13}
    save_config(config, tmp_path / "c.yaml")
    recipe = recipe_from_values(load_config(tmp_path / "c.yaml").experiment_recipe)
    assert recipe.rows == 50 and recipe.exposure_ms == 13.0 and recipe.columns == 400
