import pytest
import yaml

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


def test_last_folder_cannot_be_deleted(config_file):
    with pytest.raises(ConfigException):
        ConfigService.delete_folder("a")
    assert _names(config_file) == ["a"]
