import json
import logging
import os.path
import tempfile
import zipfile
from pathlib import Path

import pathspec

from src import utils
from src.dao.get_clouddao_from_cloud_enum import get_clouddao_from_cloud_enum
from src.exceptions.DaoException import NoInternet
from src.models.sync_parameters import FolderParameter

# Utiliser le logger du projet
logger = logging.getLogger("sync_files_to_cloud")

# one manifest per folder: state of the files at the last successful upload
MANIFEST_DIR = utils.path("manifests")


class SyncService:
    folder: FolderParameter

    def __init__(self, folder: FolderParameter):
        self.folder = folder

    def sync_folder(self):
        logger.info(f"Starting sync for folder: '{self.folder.name}'")

        # Initialize cloud connection
        dao = get_clouddao_from_cloud_enum(self.folder.cloud_provider)
        dao.init_connection(folder=self.folder)

        # Find files
        files = self._get_files()
        logger.debug(f"Found {len(files)} files to sync")

        if len(files) == 0:
            logger.info("No files to sync. Exiting.")
            return

        # Keep only what changed since the last successful upload
        old_manifest = self._read_manifest()
        manifest = self._build_manifest(files, old_manifest)
        changed = [
            file
            for file in files
            if old_manifest.get(str(file), {}).get("md5") != manifest[str(file)]["md5"]
        ]
        # a deleted file changes the zip, not the uncompressed upload
        if not changed and (not self.folder.compress or manifest.keys() == old_manifest.keys()):
            logger.info(f"No changes for folder: '{self.folder.name}'")
            return

        if not self.folder.compress:
            files = changed

        # Compress files if needed
        zip_path = None
        if self.folder.compress:
            zip_path = self._compress_files(files)
            files = [zip_path]
            local_base_path = None  # No structure preservation needed for zip
        else:
            local_base_path = Path(self.folder.local_path)

        # Upload files, the zip is removed whatever happens
        try:
            dao.upload_files(self.folder.remote_path, files, local_base_path)
            logger.info(f"Sync {len(files)} files for folder: '{self.folder.name}'")
        except NoInternet as e:
            logger.error(f"failed to upload files to the cloud, error: {str(e)}")
        else:
            self._write_manifest(manifest)
        finally:
            if zip_path is not None and os.path.exists(zip_path):
                os.remove(zip_path)

    def _manifest_path(self) -> str:
        return os.path.join(MANIFEST_DIR, f"{self.folder.name}.json")

    def _manifest_target(self) -> dict:
        """What the manifest was uploaded to: if it changes, the manifest says nothing."""
        return {
            "cloud_provider": self.folder.cloud_provider.value,
            "remote_path": self.folder.remote_path,
            "compress": self.folder.compress,
            "repository_url": self.folder.repository_url,
            "branch": self.folder.branch,
        }

    def _read_manifest(self) -> dict:
        """Returns {path: {size, mtime_ns, md5}} of the last successful upload, {} if none."""
        try:
            with open(self._manifest_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
            if data["target"] != self._manifest_target():
                return {}
            return data["files"]
        except FileNotFoundError:
            return {}
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            logger.warning(f"Invalid manifest '{self._manifest_path()}', ignored: {e}")
            return {}

    def _write_manifest(self, files: dict):
        os.makedirs(MANIFEST_DIR, exist_ok=True)
        tmp_path = self._manifest_path() + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump({"target": self._manifest_target(), "files": files}, f)
        # atomic: a crash never leaves a half-written manifest
        os.replace(tmp_path, self._manifest_path())

    def _build_manifest(self, files: list[Path], old_manifest: dict) -> dict:
        manifest = {}
        for file in files:
            stat = file.stat()
            entry = old_manifest.get(str(file))
            # same size and date: reuse the md5 instead of reading the file again
            if not (
                entry
                and entry.get("size") == stat.st_size
                and entry.get("mtime_ns") == stat.st_mtime_ns
            ):
                entry = {
                    "size": stat.st_size,
                    "mtime_ns": stat.st_mtime_ns,
                    "md5": utils.calculate_md5(file),
                }
            manifest[str(file)] = entry
        return manifest

    def _get_files(self) -> list[Path]:
        if isinstance(self.folder.local_path, list):
            all_files = []

            for directory in self.folder.local_path:
                all_files.extend(self.__get_file_from_directory(directory))

            return all_files
        elif isinstance(self.folder.local_path, str):
            return self.__get_file_from_directory(self.folder.local_path)

        return []

    def __get_file_from_directory(self, directory: str) -> list[Path]:
        if not os.path.exists(directory):
            logger.warning(f"Folder does not exist: '{directory}'")
            return []

        local_path = Path(directory)

        # if it's a file, just return that file
        if local_path.is_file():
            folders_files = [local_path]
        else:
            folders_files = list(local_path.rglob("*"))
        folders_files = [file for file in folders_files if file.is_file()]

        if (
            self.folder.exclude_patterns is None
            or len(self.folder.exclude_patterns) == 0
        ):
            return folders_files

        # Filter files based on exclude patterns using gitignore syntax
        spec = pathspec.PathSpec.from_lines(
            "gitwildmatch", self.folder.exclude_patterns
        )

        filtered_files = [
            file
            for file in folders_files
            if not spec.match_file(str(file.relative_to(directory)))
        ]

        return filtered_files

    def _compress_files(self, files_to_compress: list[Path]) -> str:
        # /tmp is often a tmpfs (RAM): temp_dir lets the user pick a folder on disk
        temp_dir = self.folder.temp_dir or tempfile.gettempdir()

        # Full path to the zip file
        zip_name = f"{self.folder.name}.zip"
        zip_path = os.path.join(temp_dir, zip_name)

        common_path = None
        if isinstance(self.folder.local_path, list):
            try:
                common_path = Path(os.path.commonpath(self.folder.local_path))
            except ValueError:
                # No common path (e.g., different drives on Windows), use absolute paths
                logger.warning(
                    "No common path found for directories. Zip archive will store "
                    "absolute paths, which may cause unexpected directory structures "
                    "when extracting."
                )
                common_path = None

        # Create the zip file
        logger.debug(f"Compressing {len(files_to_compress)} files to '{zip_path}'")
        try:
            self._write_zip(zip_path, files_to_compress, common_path)
        except BaseException:
            # Do not leave a half-written archive behind
            if os.path.exists(zip_path):
                os.remove(zip_path)
            raise

        logger.debug("Compression completed")
        return zip_path

    def _write_zip(self, zip_path: str, files_to_compress: list[Path], common_path):
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for file in files_to_compress:
                # Add file with only its basename (not full path)
                if isinstance(self.folder.local_path, list):
                    if common_path is not None:
                        zf.write(file, str(file.relative_to(common_path)))
                    else:
                        # Use a sanitized, relative-like path to avoid name collisions
                        arcname = file.as_posix().lstrip("/").replace(":", "_")
                        zf.write(file, arcname)
                else:
                    zf.write(file, str(Path(file).relative_to(self.folder.local_path)))
