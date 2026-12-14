from abc import ABC
from pathlib import Path


class CloudDAO(ABC):
    # hash given by list_files, local files are hashed the same way to compare them
    hash_algorithm = "md5"

    def upload_files(
        self, remote_folder: str, files: list[Path], local_base_path: Path = None
    ):
        pass

    def download_files(
        self, remote_folder: str, files: list[str], local_base_path: Path
    ):
        """Downloads `files` (POSIX paths relative to `remote_folder`) under `local_base_path`.

        Existing local files are overwritten: pass a staging folder, not the user's folder.
        Raises DaoException if a file does not exist remotely.
        """
        pass

    def list_files(self, remote_folder: str) -> dict[str, str]:
        """Returns {POSIX path relative to `remote_folder`: hash} of every remote file.

        {} if the folder does not exist. The hash is "" when the provider has none.
        """
        pass

    def file_hash(self, remote_folder: str, file: str) -> str | None:
        """Hash of one remote file (path relative to `remote_folder`), None if it does not exist."""
        pass

    def delete_files(self, remote_folder: str, files: list[str]):
        """Deletes `files` (POSIX paths relative to `remote_folder`), to the trash when there is one."""
        pass

    def init_connection(self, can_open_connection_page: bool = False, folder=None):
        """Establishes a connection to the cloud service and save credentials locally.

        Args:
            can_open_connection_page (bool): If True, the method can open the browser
                to complete the OAuth2 authentication flow. If False, it will raise an exception
                if no valid credentials are found.
        Raises:
            DaoConnectionException: If authentication is required but can_open_connection_page is False.
        """
        pass
