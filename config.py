import os.path

import yaml

from src.exceptions.ConfigException import ConfigException
from src.models.sync_parameters import FolderParameter

# Code and bundled files (read-only inside the AppImage)
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
# config.yaml, credentials, state, logs: next to the code unless set (the AppImage sets it)
DATA_DIR = os.environ.get("SYNC_FILES_TO_CLOUD_DIR", ROOT_DIR)

DEFAULT_CONFIG = 'logging:\n  level: "INFO"\n  file_path: "app.log"\n\nsync: []\n'


def create_config_if_missing(data_dir: str):
    """First launch: an empty config.yaml (examples are in config.example.yaml)."""
    try:
        # "x": never overwrites, even if the scheduler and the window start together
        with open(os.path.join(data_dir, "config.yaml"), "x", encoding="utf-8") as f:
            f.write(DEFAULT_CONFIG)
    except FileExistsError:
        pass


create_config_if_missing(DATA_DIR)


class ProjectConfig:
    _instance = None

    log_level: str = "WARN"
    log_file: str = "app.log"
    tray: bool = True  # tray icon of the scheduler, read once at its start

    def __init__(self):
        self._load_config_yaml()

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(ProjectConfig, cls).__new__(cls)
        return cls._instance

    def _load_config_yaml(self, file_path: str = "config.yaml"):
        absolute_path = os.path.join(DATA_DIR, file_path)

        # check if config.yaml exists
        if not os.path.exists(absolute_path):
            raise FileNotFoundError(f"{absolute_path} not found")

        # load the yaml file
        with open(absolute_path, "r") as config_file:
            config = yaml.safe_load(config_file)

        # load logging configuration if present
        if "logging" in config:
            logging_config = config["logging"]
            self.log_level = logging_config.get("level", self.log_level)
            self.log_file = logging_config.get("file_path", self.log_file)
        self.tray = bool(config.get("tray", True))


# Declare the Config class that loads folders configuration from a YAML file
class FoldersConfig:
    folders_parameters: list[FolderParameter]

    def __init__(self):
        self._load_config_yaml()

    def _load_config_yaml(self, file_path: str = "config.yaml"):
        """Load configuration from a YAML file."""
        absolute_path = os.path.join(DATA_DIR, file_path)

        # check if config.yaml exists
        if not os.path.exists(absolute_path):
            raise FileNotFoundError(f"{absolute_path} not found")

        # load the yaml file
        with open(absolute_path, "r", encoding="utf-8") as config_file:
            config = yaml.safe_load(config_file)

        # a missing or empty 'sync' section means no folders
        sync_folders = (config or {}).get("sync") or []
        if not isinstance(sync_folders, list):
            raise ConfigException("'sync' section must be a list")

        # parse sync parameters
        self.folders_parameters = []
        for sync_folder in sync_folders:
            self.folders_parameters.append(FolderParameter(**sync_folder))
