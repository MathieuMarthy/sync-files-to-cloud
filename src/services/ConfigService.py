"""Edits the sync folders of config.yaml for the window; the scheduler reloads the file on change."""

import os

import yaml

from src import utils
from src.exceptions.ConfigException import ConfigInvalidValueException
from src.models.sync_parameters import FolderParameter

CONFIG_FILE = utils.path("config.yaml")


def _read() -> dict:
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}
    config["sync"] = config.get("sync") or []  # missing or empty section: no folders
    return config


def _write(config: dict):
    # shortcut: comments of config.yaml are lost on save, use ruamel.yaml if hand-written comments matter
    tmp_path = CONFIG_FILE + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(config, f, sort_keys=False, allow_unicode=True)
    os.replace(tmp_path, CONFIG_FILE)  # the scheduler never reads a half-written file


def save_folder(old_name: str | None, entry: dict):
    """Adds the folder (old_name None) or replaces the one named old_name.

    Raises ConfigException (or TypeError for missing keys) without writing anything if entry is invalid.
    """
    name = entry.get("name", "")
    # the name is also a file name: sync_now/<name>, manifests/<name>.json
    if not name.strip() or name in (".", "..") or any(c in name for c in '/\\:*?"<>|'):
        raise ConfigInvalidValueException(f"Invalid folder name: '{name}'")
    FolderParameter(**entry)

    config = _read()
    folders = config["sync"]
    if any(f["name"] == name for f in folders if f["name"] != old_name):
        raise ConfigInvalidValueException(f"A folder named '{name}' already exists")
    if old_name is None:
        folders.append(entry)
    else:
        folders[[f["name"] for f in folders].index(old_name)] = entry
    _write(config)


def set_tray(enabled: bool):
    """The scheduler reads it at its next start."""
    config = _read()
    config.pop("tray", None)
    _write({"tray": enabled, **config})  # at the top, easy to find by hand


def set_folder_paused(name: str, paused: bool):
    """The scheduler reloads config.yaml: a paused folder loses its timer, a resumed one syncs now."""
    config = _read()
    folder = next((f for f in config["sync"] if f["name"] == name), None)
    if folder is None:  # removed from config.yaml meanwhile
        raise ConfigInvalidValueException(f"No folder named '{name}'")
    if paused:
        folder["paused"] = True
    else:
        folder.pop("paused", None)
    _write(config)


def delete_folder(name: str):
    config = _read()
    config["sync"] = [f for f in config["sync"] if f["name"] != name]
    _write(config)
