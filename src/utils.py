import hashlib
import os.path
from pathlib import Path

from config import DATA_DIR


def path(relative_path: str) -> str:
    """Absolute path of a data file (config, credentials, state...) from its path relative to DATA_DIR."""
    return os.path.join(DATA_DIR, relative_path)


def calculate_md5(file_path: Path) -> str:
    """Calculate MD5 hash of a file."""
    return calculate_hash(file_path, "md5")


def calculate_hash(file_path: Path, algorithm: str) -> str:
    """Hex digest of a file with a hashlib algorithm ("md5", "sha1")."""
    with open(file_path, "rb") as f:
        return hashlib.file_digest(f, algorithm).hexdigest()
