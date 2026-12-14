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
            local_base_path = self._common_root()

        # Upload files, the zip is removed whatever happens
        try:
            dao.upload_files(self.folder.remote_path, files, local_base_path)
            logger.info(f"Sync {len(files)} files for folder: '{self.folder.name}'")
        except NoInternet as e:
            logger.error(f"failed to upload files to the cloud, error: {str(e)}")
            raise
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
        if self.folder.compress:
            self._sync_two_way_zip(dao, root)
            return

        base = self._read_manifest()
        new_base = dict(base)
        try:
            self._merge(dao, root, base, new_base)
        except NoInternet as e:
            logger.error(f"failed to sync with the cloud, error: {str(e)}")
            raise
        finally:
            # only what was applied is recorded, the rest is retried next time
            self._write_manifest(new_base)

    def _sync_two_way_zip(self, dao, root: Path):
        """The cloud holds one zip: it is extracted, merged like a folder, and sent back if the merge changed it.

        The manifest is only written once the zip is in the cloud: changes already applied
        locally are found again by the next merge, nothing is lost.
        """
        zip_name = f"{self.folder.name}.zip"
        remote_hash = dao.file_hash(self.folder.remote_path, zip_name)
        base = self._read_manifest()

        if remote_hash is not None and remote_hash == self._read_manifest("zip_hash"):
            # the zip did not change since the last sync: no download, the local changes win
            files = self._get_files()
            if base and not files:
                logger.error(
                    f"'{self.folder.name}': the local folder is empty, sync stopped so the cloud zip is not emptied"
                )
                return
            local = self._build_manifest(
                {file.relative_to(root).as_posix(): file for file in files}, base
            )
            if {k: v["md5"] for k, v in local.items()} == {
                k: v.get("md5") for k, v in base.items()
            }:
                logger.info(f"No changes for folder: '{self.folder.name}'")
                return
            zip_path = self._compress_files(files)
            try:
                self._upload_zip(dao, zip_path, remote_hash, local)
            finally:
                os.remove(zip_path)
            return

        staging = Path(tempfile.mkdtemp(dir=self.folder.temp_dir))
        try:
            content = staging / "content"
            content.mkdir()
            if remote_hash is not None:
                dao.download_files(self.folder.remote_path, [zip_name], staging)
                with zipfile.ZipFile(staging / zip_name) as zf:
                    zf.extractall(content)  # drops absolute and ".." paths
                (staging / zip_name).unlink()

            cloud = _FolderCloud(content)
            new_base = dict(base)
            if not self._merge(cloud, root, base, new_base):
                return
            if cloud.changed:
                zip_path = shutil.make_archive(str(staging / self.folder.name), "zip", content)
                self._upload_zip(dao, zip_path, remote_hash, new_base)
            else:
                self._write_manifest(new_base, remote_hash)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def _upload_zip(self, dao, zip_path: str, expected_hash: str | None, new_base: dict):
        zip_name = f"{self.folder.name}.zip"
        # another machine sent its zip meanwhile: merge it next time rather than overwrite it
        if dao.file_hash(self.folder.remote_path, zip_name) != expected_hash:
            logger.warning(
                f"'{self.folder.name}': the zip changed in the cloud during the sync, upload postponed"
            )
            return
        try:
            dao.upload_files(self.folder.remote_path, [Path(zip_path)])
        except NoInternet as e:
            logger.error(f"failed to upload files to the cloud, error: {str(e)}")
            raise
        self._write_manifest(new_base, dao.file_hash(self.folder.remote_path, zip_name))
        logger.info(f"Sync zip for folder: '{self.folder.name}'")

    def _merge(self, dao, root: Path, base: dict, new_base: dict) -> bool:
        """Three-way merge of the local folder and `dao`, applied on both sides.

        Records in `new_base` each file once it is in sync. False if stopped before any change.
        """
        algorithm = dao.hash_algorithm
        remote_path = self.folder.remote_path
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
            return False

        downloads, conflicts, uploads, local_deletes, remote_deletes = [], [], [], [], []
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
        return True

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

    def _read_manifest(self, key: str = "files"):
        """`files`: {path: {size, mtime_ns, md5}} of the last successful upload, {} if none.

        `zip_hash`: hash of the cloud zip after the last two-way sync, None if none.
        """
        default = {} if key == "files" else None
        try:
            with open(self._manifest_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
            if data["target"] != self._manifest_target():
                return default
            return data.get(key, default)
        except FileNotFoundError:
            return default
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            logger.warning(f"Invalid manifest '{self._manifest_path()}', ignored: {e}")
            return default

    def _write_manifest(self, files: dict, zip_hash: str | None = None):
        os.makedirs(MANIFEST_DIR, exist_ok=True)
        tmp_path = self._manifest_path() + ".tmp"
        data = {"target": self._manifest_target(), "files": files}
        if zip_hash is not None:
            data["zip_hash"] = zip_hash
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f)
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

    def _common_root(self) -> Path | None:
        """Folder the remote structure is relative to; None when the paths share none."""
        if isinstance(self.folder.local_path, str):
            return Path(self.folder.local_path)
        try:
            return Path(os.path.commonpath(self.folder.local_path))
        except ValueError:
            # No common path (e.g., different drives on Windows)
            logger.warning(
                f"'{self.folder.name}': no common path between its directories, "
                "the folder structure is not kept as is."
            )
            return None

    def _compress_files(self, files_to_compress: list[Path]) -> str:
        # /tmp is often a tmpfs (RAM): temp_dir lets the user pick a folder on disk
        temp_dir = self.folder.temp_dir or tempfile.gettempdir()

        # Full path to the zip file
        zip_name = f"{self.folder.name}.zip"
        zip_path = os.path.join(temp_dir, zip_name)

        common_path = self._common_root() if isinstance(self.folder.local_path, list) else None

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


class _FolderCloud:
    """An extracted zip seen as a cloud, so the two-way merge works on it unchanged."""

    hash_algorithm = "md5"

    def __init__(self, root: Path):
        self.root = root
        self.changed = False  # the merge wrote to it: the zip must be sent again

    def list_files(self, remote_folder: str) -> dict[str, str]:
        return {
            file.relative_to(self.root).as_posix(): utils.calculate_md5(file)
            for file in self.root.rglob("*")
            if file.is_file()
        }

    def download_files(self, remote_folder: str, files: list[str], local_base_path: Path):
        for rel in files:
            target = local_base_path / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.root / rel, target)

    def upload_files(self, remote_folder: str, files: list[Path], local_base_path: Path = None):
        for file in files:
            target = self.root / file.relative_to(local_base_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, target)
        self.changed = True

    def delete_files(self, remote_folder: str, files: list[str]):
        for rel in files:
            (self.root / rel).unlink()
        self.changed = True
