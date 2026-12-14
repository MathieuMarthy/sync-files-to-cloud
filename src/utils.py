import hashlib
import os.path
from pathlib import Path

from config import ROOT_DIR


def path(relative_path: str) -> str:
    """Constructs an absolute path by joining the ROOT_DIR with the given relative path."""
    return os.path.join(ROOT_DIR, relative_path)


def calculate_md5(file_path: Path) -> str:
    """Calculate MD5 hash of a file."""
    return calculate_hash(file_path, "md5")


def calculate_hash(file_path: Path, algorithm: str) -> str:
    """Hex digest of a file with a hashlib algorithm ("md5", "sha1")."""
    with open(file_path, "rb") as f:
        return hashlib.file_digest(f, algorithm).hexdigest()
