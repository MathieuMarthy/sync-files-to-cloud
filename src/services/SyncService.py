import json
import logging
import os.path
import shutil
import tempfile
import zipfile
from datetime import datetime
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

        if self.folder.two_way:
            self._sync_two_way(dao)
            return

        # Find files
        files = self._get_files()
        logger.debug(f"Found {len(files)} files to sync")

        if len(files) == 0:
            logger.info("No files to sync. Exiting.")
            return

        # Keep only what changed since the last successful upload
        old_manifest = self._read_manifest()
        manifest = self._build_manifest({str(file): file for file in files}, old_manifest)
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

    def _sync_two_way(self, dao):
        """Compares the local folder and the cloud with their common state at the last sync.

        The manifest is that common state: {path relative to local_path: {size, mtime_ns, hash}},
        hashed with the provider's algorithm so local and remote hashes compare directly.
        """
        root = Path(self.folder.local_path)
        if root.is_file():
            logger.error(f"'{self.folder.name}': two_way needs a folder, not a file")
            return
        algorithm = dao.hash_algorithm
        remote_path = self.folder.remote_path

        base = self._read_manifest()
        local = self._build_manifest(
            {file.relative_to(root).as_posix(): file for file in self._get_files()},
            base,
            algorithm,
        )
        spec = pathspec.PathSpec.from_lines(
            "gitwildmatch", self.folder.exclude_patterns or []
        )
        remote = {
            rel: hash_
            for rel, hash_ in dao.list_files(remote_path).items()
            if not spec.match_file(rel)
        }

        # an unmounted disk or a wrong remote_path must not empty the other side
        if base and (not local or not remote):
            side = "local folder" if not local else "cloud"
            logger.error(
                f"'{self.folder.name}': the {side} is empty, sync stopped so the other side is not deleted"
            )
            return

        downloads, conflicts, uploads, local_deletes, remote_deletes = [], [], [], [], []
        new_base = dict(base)
        for rel in local.keys() | remote.keys() | base.keys():
            l = local[rel][algorithm] if rel in local else None
            r = remote.get(rel)
            b = base[rel].get(algorithm) if rel in base else None
            if l == r:
                if l is None:
                    new_base.pop(rel, None)  # deleted on both sides
                else:
                    new_base[rel] = local[rel]
            elif l == b:
                (local_deletes if r is None else downloads).append(rel)
            elif r == b:
                (remote_deletes if l is None else uploads).append(rel)
            elif l is None:
                downloads.append(rel)  # deleted here, modified there: keep the modified one
            elif r is None:
                uploads.append(rel)
            else:
                conflicts.append(rel)

        logger.info(
            f"'{self.folder.name}': {len(downloads)} to download, {len(uploads)} to upload, "
            f"{len(local_deletes) + len(remote_deletes)} to delete, {len(conflicts)} conflict(s)"
        )

        try:
            if downloads or conflicts:
                self._download_two_way(
                    dao, downloads, conflicts, root, local, new_base, algorithm
                )
                uploads += conflicts  # the local version wins the name

            for rel in local_deletes:
                if self._unchanged(root / rel, local[rel]):
                    (root / rel).unlink()
                    new_base.pop(rel, None)
                    logger.debug(f"'{rel}' deleted in the cloud, deleted locally")

            if uploads:
                dao.upload_files(remote_path, [root / rel for rel in uploads], root)
                for rel in uploads:
                    new_base[rel] = local[rel]

            if remote_deletes:
                dao.delete_files(remote_path, remote_deletes)
                for rel in remote_deletes:
                    new_base.pop(rel, None)
        except NoInternet as e:
            logger.error(f"failed to sync with the cloud, error: {str(e)}")
        finally:
            # only what was applied is recorded, the rest is retried next time
            self._write_manifest(new_base)

    def _download_two_way(
        self, dao, downloads, conflicts, root: Path, local: dict, new_base: dict, algorithm
    ):
        """Downloads to a staging folder, then moves each file in place.

        A conflict keeps the local file and adds the cloud version as "name (conflict <date>).ext",
        appended to `conflicts` so it is uploaded too.
        """
        staging = Path(tempfile.mkdtemp(dir=self.folder.temp_dir))
        try:
            dao.download_files(self.folder.remote_path, downloads + conflicts, staging)
            stamp = f"{datetime.now():%Y-%m-%d %H-%M-%S}"

            for rel in downloads:
                target = root / rel
                if not self._unchanged(target, local.get(rel)):
                    logger.warning(f"'{rel}' changed during the sync, download skipped")
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(staging / rel, target)
                new_base[rel] = self._build_manifest({rel: target}, {}, algorithm)[rel]

            for rel in list(conflicts):
                target = root / rel
                copy = target.with_name(f"{target.stem} (conflict {stamp}){target.suffix}")
                shutil.move(staging / rel, copy)
                copy_rel = copy.relative_to(root).as_posix()
                local[copy_rel] = self._build_manifest({copy_rel: copy}, {}, algorithm)[copy_rel]
                conflicts.append(copy_rel)
                logger.warning(f"Conflict on '{rel}', cloud version saved as '{copy.name}'")
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    @staticmethod
    def _unchanged(path: Path, entry: dict | None) -> bool:
        """True if the file is still as scanned: same size and date, or still absent."""
        if entry is None:
            return not path.exists()
        try:
            stat = path.stat()
        except FileNotFoundError:
            return False
        return stat.st_size == entry["size"] and stat.st_mtime_ns == entry["mtime_ns"]

    def _manifest_path(self) -> str:
        return os.path.join(MANIFEST_DIR, f"{self.folder.name}.json")

    def _manifest_target(self) -> dict:
        """What the manifest was uploaded to: if it changes, the manifest says nothing."""
        target = {
            "cloud_provider": self.folder.cloud_provider.value,
            "remote_path": self.folder.remote_path,
            "compress": self.folder.compress,
            "repository_url": self.folder.repository_url,
            "branch": self.folder.branch,
        }
        if self.folder.two_way:  # added only when set, one-way manifests stay valid
            target["two_way"] = True
        return target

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

    def _build_manifest(
        self, files: dict[str, Path], old_manifest: dict, algorithm: str = "md5"
    ) -> dict:
        """{key: {size, mtime_ns, <algorithm>: hash}} for each file of `files` ({key: path})."""
        manifest = {}
        for key, file in files.items():
            stat = file.stat()
            entry = old_manifest.get(key)
            # same size and date: reuse the hash instead of reading the file again
            if not (
                entry
                and algorithm in entry
                and entry.get("size") == stat.st_size
                and entry.get("mtime_ns") == stat.st_mtime_ns
            ):
                entry = {
                    "size": stat.st_size,
                    "mtime_ns": stat.st_mtime_ns,
                    algorithm: utils.calculate_hash(file, algorithm),
                }
            manifest[key] = entry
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
