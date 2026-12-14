import pytest
import yaml

import config
from config import FoldersConfig
from src.exceptions.ConfigException import ConfigException
from src.services import ConfigService


def _entry(name="a", **extra):
    return {
        "name": name,
        "cloud_provider": "ProtonDrive",
        "sync_interval": 60,
        "compress": False,
        "local_path": "/tmp",
        "remote_path": "/backups",
        "exclude_patterns": [],
        **extra,
    }


@pytest.fixture
def config_file(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"logging": {"level": "INFO"}, "sync": [_entry("a")]}))
    monkeypatch.setattr(ConfigService, "CONFIG_FILE", str(path))
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))  # FoldersConfig reads the same file
    return path


def _names(path):
    return [f["name"] for f in yaml.safe_load(path.read_text())["sync"]]


def test_add_edit_delete(config_file):
    ConfigService.save_folder(None, _entry("b"))
    assert _names(config_file) == ["a", "b"]

    ConfigService.save_folder("a", _entry("renamed", keep_versions=2))
    config = yaml.safe_load(config_file.read_text())
    assert [f["name"] for f in config["sync"]] == ["renamed", "b"]
    assert config["sync"][0]["keep_versions"] == 2
    assert config["logging"] == {"level": "INFO"}  # other sections kept

    ConfigService.delete_folder("b")
    assert _names(config_file) == ["renamed"]


@pytest.mark.parametrize(
    "old_name, entry",
    [
        (None, _entry("a")),  # duplicate name
        ("a", _entry("../x")),  # name used as a file name
        (None, _entry("b", sync_interval=0)),  # FolderParameter validation
        (None, _entry("b", two_way=True, local_path=["/x", "/y"])),
    ],
)
def test_invalid_folder_writes_nothing(config_file, old_name, entry):
    before = config_file.read_text()
    with pytest.raises(ConfigException):
        ConfigService.save_folder(old_name, entry)
    assert config_file.read_text() == before


def test_delete_last_folder_then_add_one(config_file):
    ConfigService.delete_folder("a")
    assert _names(config_file) == []
    assert FoldersConfig().folders_parameters == []

    ConfigService.save_folder(None, _entry("b"))
    assert _names(config_file) == ["b"]


@pytest.mark.parametrize("sync", ["sync: []", "sync:", ""])
def test_empty_sync_section(config_file, sync):
    config_file.write_text(f"logging:\n  level: INFO\n{sync}\n")
    assert FoldersConfig().folders_parameters == []

    ConfigService.save_folder(None, _entry("b"))
    assert _names(config_file) == ["b"]


def test_first_launch_writes_an_empty_config(tmp_path, monkeypatch):
    config.create_config_if_missing(str(tmp_path))
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    assert FoldersConfig().folders_parameters == []

    (tmp_path / "config.yaml").write_text("sync:\n  - edited\n")
    config.create_config_if_missing(str(tmp_path))  # never overwrites
    assert (tmp_path / "config.yaml").read_text() == "sync:\n  - edited\n"


def test_set_tray(config_file):
    ConfigService.set_tray(False)
    config = yaml.safe_load(config_file.read_text())
    assert list(config)[0] == "tray" and config["tray"] is False
    assert _names(config_file) == ["a"]  # folders kept

    ConfigService.set_tray(True)
    assert yaml.safe_load(config_file.read_text())["tray"] is True


def test_pause_and_resume_folder(config_file):
    ConfigService.set_folder_paused("a", True)
    assert FoldersConfig().folders_parameters[0].paused is True

    ConfigService.set_folder_paused("a", False)
    assert "paused" not in yaml.safe_load(config_file.read_text())["sync"][0]

    with pytest.raises(ConfigException):
        ConfigService.set_folder_paused("missing", True)
