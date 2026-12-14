from pathlib import Path

from zapmap.engine.config import Config, load_config, save_config


def test_missing_file_gives_defaults(tmp_path):
    config = load_config(tmp_path / "nothing.yaml")
    assert config.default_camera == "simulated"
    assert config.file_prefix == "S1-T"
    assert Path(config.save_folder).is_absolute()
    assert Path(config.stack_id_file).is_absolute()
    assert Path(config.save_folder).name == "data"
    assert Path(config.stack_id_file).name == "stackid.txt"


def test_default_file_loads():
    config = load_config()
    assert Path(config.save_folder).is_absolute()


def test_save_then_load(tmp_path):
    path = tmp_path / "sub" / "zapmap.yaml"
    config = Config(
        save_folder=str(tmp_path / "movies"),
        stack_id_file=str(tmp_path / "id" / "stackid.txt"),
        default_camera="prime95b",
        file_prefix="S2-T",
    )
    save_config(config, path)
    assert load_config(path) == config
    assert path.read_text().startswith("#")  # the comments are kept at the top
