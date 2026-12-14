import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from src import utils
from src.dao.cloudDAO import CloudDAO
from src.exceptions.DaoException import (
    AuthentificationRequiredException,
    DaoConnectionException,
    DaoException,
    NoInternet,
)

logger = logging.getLogger("sync_files_to_cloud")

CREDENTIALS_PATH = "credentials/protondrive_credentials.json"
DEFAULT_CONFLICT_STRATEGY = "replace"
DEFAULT_CLI_PATH = "proton-drive"
DEFAULT_RCLONE_PATH = "rclone"
DEFAULT_RCLONE_REMOTE = "protondrive"


class ProtonDriveCloudDAO(CloudDAO):
    hash_algorithm = "sha1"

    def __init__(self):
        super().__init__()
        self.backend = "official_cli"
        self.cli_path = DEFAULT_CLI_PATH
        self.rclone_path = DEFAULT_RCLONE_PATH
        self.rclone_remote = DEFAULT_RCLONE_REMOTE
        self.conflict_strategy = DEFAULT_CONFLICT_STRATEGY
        self.keep_versions = None
        self._folder_cache = set(["/my-files", "/devices", "/shared-with-me"])
        self._load_config()


    def _load_config(self):
        """Loads configuration from credentials/protondrive_credentials.json if available."""
        creds_file = utils.path(CREDENTIALS_PATH)
        if not os.path.exists(creds_file):
            logger.debug(
                f"ProtonDrive: No credentials file at {CREDENTIALS_PATH}, using default CLI settings."
            )
            return

        try:
            with open(creds_file, "r", encoding="utf-8") as f:
                config = json.load(f)

            self.backend = config.get("backend", self.backend).lower()
            self.cli_path = config.get("cli_path", self.cli_path)
            self.rclone_path = config.get("rclone_path", self.rclone_path)
            self.rclone_remote = config.get("rclone_remote", self.rclone_remote)
            self.conflict_strategy = config.get(
                "conflict_strategy", self.conflict_strategy
            )
            logger.debug("ProtonDrive: Configuration loaded successfully.")
        except Exception as e:
            logger.warning(
                f"ProtonDrive: Failed to parse credentials file {CREDENTIALS_PATH}: {e}. Using defaults."
            )

    def init_connection(self, can_open_connection_page: bool = False, folder=None):
        """Initializes connection to Proton Drive and verifies authentication.

        Args:
            can_open_connection_page (bool): If True, allows launching interactive login flow.
            folder: Optional folder configuration.
        """
        self._load_config()
        self.keep_versions = folder.keep_versions if folder else None

        if self.backend == "rclone":
            if self.keep_versions is not None:
                logger.warning(
                    "ProtonDrive (rclone): keep_versions is only supported by the official CLI, ignored."
                )
            self._init_rclone_connection(can_open_connection_page)
        else:
            self._init_cli_connection(can_open_connection_page)

    def _init_cli_connection(self, can_open_connection_page: bool = False):
        resolved_bin = shutil.which(self.cli_path)
        if not resolved_bin:
            if os.path.isfile(self.cli_path) and os.access(self.cli_path, os.X_OK):
                resolved_bin = self.cli_path
            elif not os.path.isabs(self.cli_path):
                common_paths = [
                    Path.home() / ".local" / "bin" / self.cli_path,
                    Path.home() / "bin" / self.cli_path,
                    Path("/usr/local/bin") / self.cli_path,
                    Path("/usr/bin") / self.cli_path,
                ]
                for candidate in common_paths:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        resolved_bin = str(candidate)
                        break

        if not resolved_bin:
            raise DaoConnectionException(
                f"ProtonDrive: CLI executable '{self.cli_path}' not found in PATH or not executable. "
                f"Please install the Proton Drive CLI or configure 'cli_path' in {CREDENTIALS_PATH}. "
                "See documentation/connect-to-proton-drive.md for setup instructions."
            )

        self.cli_path = resolved_bin


        cmd = [self.cli_path, "filesystem", "list", "/"]
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise NoInternet("ProtonDrive: Connection check timed out.")
        except Exception as e:
            raise DaoConnectionException(
                f"ProtonDrive: Failed to execute CLI command: {e}"
            )

        if res.returncode != 0:
            err_output = (res.stderr or res.stdout or "").strip()
            err_lower = err_output.lower()

            if any(
                k in err_lower
                for k in [
                    "not logged in",
                    "unauthorized",
                    "unauthenticated",
                    "authentication required",
                    "session expired",
                    "no active session",
                    "login required",
                ]
            ):
                if can_open_connection_page:
                    logger.info("ProtonDrive: Launching interactive login...")
                    try:
                        login_res = subprocess.run([self.cli_path, "auth", "login"])
                        if login_res.returncode != 0:
                            raise DaoConnectionException(
                                "ProtonDrive: Interactive authentication failed or was cancelled."
                            )
                    except Exception as e:
                        raise DaoConnectionException(
                            f"ProtonDrive: Failed to run login command: {e}"
                        )
                else:
                    raise AuthentificationRequiredException(
                        "ProtonDrive: Authentication required. Please run 'proton-drive auth login' or click Reconnect."
                    )
            elif any(
                k in err_lower
                for k in [
                    "could not resolve",
                    "connection refused",
                    "network is unreachable",
                    "no internet",
                    "timed out",
                ]
            ):
                raise NoInternet(
                    f"ProtonDrive: Network error while checking connection: {err_output}"
                )
            else:
                logger.warning(
                    f"ProtonDrive: Status check non-zero return code ({res.returncode}): {err_output}"
                )

        logger.debug("ProtonDrive: Connection and session verified successfully.")

    def _init_rclone_connection(self, can_open_connection_page: bool = False):
        resolved_bin = shutil.which(self.rclone_path)
        if not resolved_bin:
            if os.path.isfile(self.rclone_path) and os.access(self.rclone_path, os.X_OK):
                resolved_bin = self.rclone_path
            elif not os.path.isabs(self.rclone_path):
                common_paths = [
                    Path.home() / ".local" / "bin" / self.rclone_path,
                    Path.home() / "bin" / self.rclone_path,
                    Path("/usr/local/bin") / self.rclone_path,
                    Path("/usr/bin") / self.rclone_path,
                ]
                for candidate in common_paths:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        resolved_bin = str(candidate)
                        break

        if not resolved_bin:
            raise DaoConnectionException(
                f"ProtonDrive: Rclone executable '{self.rclone_path}' not found in PATH or not executable. "
                "Please install rclone or configure 'rclone_path'."
            )

        self.rclone_path = resolved_bin


        cmd = [self.rclone_path, "lsf", f"{self.rclone_remote}:", "--max-depth", "1"]
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise NoInternet("ProtonDrive (rclone): Connection check timed out.")
        except Exception as e:
            raise DaoConnectionException(
                f"ProtonDrive (rclone): Execution failure: {e}"
            )

        if res.returncode != 0:
            err_output = (res.stderr or res.stdout or "").strip()
            err_lower = err_output.lower()
            if any(
                k in err_lower
                for k in [
                    "could not resolve",
                    "connection refused",
                    "network is unreachable",
                    "dial tcp",
                ]
            ):
                raise NoInternet(
                    f"ProtonDrive (rclone): Network error: {err_output}"
                )
            elif any(
                k in err_lower
                for k in ["unauthorized", "authentication failed", "auth"]
            ):
                raise AuthentificationRequiredException(
                    f"ProtonDrive (rclone): Remote '{self.rclone_remote}' requires authentication: {err_output}"
                )
            else:
                raise DaoConnectionException(
                    f"ProtonDrive (rclone): Failed to list remote '{self.rclone_remote}': {err_output}"
                )

    def _normalize_remote_path(self, remote_folder: str) -> str:
        """Normalizes remote path according to the active backend (official CLI root is /my-files)."""
        clean = remote_folder.strip("/") if remote_folder else ""
        if self.backend == "rclone":
            return f"/{clean}" if clean else "/"

        if not clean:
            return "/my-files"
        if (
            clean.startswith("my-files")
            or clean.startswith("devices")
            or clean.startswith("shared-with-me")
        ):
            return f"/{clean}"
        return f"/my-files/{clean}"


    def _ensure_folder_exists(self, target_folder: str):
        """Ensures that the remote parent folder structure exists on Proton Drive."""
        parts = [p for p in target_folder.split("/") if p]
        if not parts:
            return

        current_path = f"/{parts[0]}"
        for part in parts[1:]:
            folder_path = f"{current_path}/{part}"
            if folder_path not in self._folder_cache:
                info_res = subprocess.run(
                    [self.cli_path, "filesystem", "info", folder_path],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                output = (info_res.stderr or "") + " " + (info_res.stdout or "")
                if info_res.returncode != 0 or "node not found" in output.lower():
                    logger.debug(
                        f"ProtonDrive: Creating remote folder '{folder_path}'..."
                    )
                    create_res = subprocess.run(
                        [
                            self.cli_path,
                            "filesystem",
                            "create-folder",
                            current_path,
                            part,
                        ],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if create_res.returncode != 0:
                        err = (
                            create_res.stderr or create_res.stdout or ""
                        ).strip()
                        if "already exists" not in err.lower():
                            logger.warning(
                                f"ProtonDrive: Failed to create folder '{folder_path}': {err}"
                            )
                self._folder_cache.add(folder_path)
            current_path = folder_path

    def upload_files(
        self, remote_folder: str, files: list[Path], local_base_path: Path = None
    ):
        """Uploads files to the specified remote folder on Proton Drive."""
        if not files:
            logger.info("ProtonDrive: No files to upload.")
            return

        normalized_remote = self._normalize_remote_path(remote_folder)
        logger.info(
            f"ProtonDrive: Preparing upload of {len(files)} files to '{normalized_remote}'"
        )

        for file_entry in files:
            file_path = Path(file_entry)
            if not file_path.exists():
                logger.warning(
                    f"ProtonDrive: File '{file_path}' does not exist, skipping."
                )
                continue

            target_folder = self._determine_target_folder(
                file_path, normalized_remote, local_base_path
            )

            if self.backend == "rclone":
                self._upload_single_file_rclone(file_path, target_folder)
            else:
                self._upload_single_file_cli(file_path, target_folder)

    def _determine_target_folder(
        self,
        file: Path,
        remote_folder: str,
        local_base_path: Path = None,
    ) -> str:
        """Determines remote destination folder preserving relative subdirectory structure."""
        if (
            local_base_path
            and isinstance(local_base_path, Path)
            and file.is_relative_to(local_base_path)
        ):
            relative_path = file.relative_to(local_base_path)
            if relative_path.parent != Path("."):
                sub_dir = relative_path.parent.as_posix().strip("/")
                if remote_folder == "/":
                    return f"/{sub_dir}"
                return f"{remote_folder.rstrip('/')}/{sub_dir}"

        return remote_folder

    def _upload_single_file_cli(self, file_path: Path, target_folder: str):
        self._ensure_folder_exists(target_folder)

        if self.keep_versions is None:
            self._cli_upload(file_path, target_folder)
        else:
            self._upload_keeping_versions(file_path, target_folder)

    def _upload_keeping_versions(self, file_path: Path, target_folder: str):
        """Uploads the file, then keeps only the `keep_versions` newest old versions in the trash.

        The CLI cannot delete one of several trashed items sharing a name, so the old
        version gets a unique timestamped name before it goes to the trash.
        """
        remote_path = f"{target_folder}/{file_path.name}"
        remote = self._cli_info(remote_path)
        if remote is None:
            self._cli_upload(file_path, target_folder)
            return

        with open(file_path, "rb") as f:
            local_sha1 = hashlib.file_digest(f, "sha1").hexdigest()
        revision = remote.get("activeRevision") or {}
        if revision.get("claimedDigests", {}).get("sha1") == local_sha1:
            logger.debug(f"ProtonDrive: '{file_path.name}' unchanged, upload skipped.")
            return

        old_name = f"{file_path.stem} ({datetime.now():%Y-%m-%d %H-%M-%S}){file_path.suffix}"
        self._cli_run(["rename", remote_path, old_name])
        try:
            self._cli_upload(file_path, target_folder)
        except Exception:
            # put the old version back, the remote keeps a usable copy
            try:
                self._cli_run(["rename", f"{target_folder}/{old_name}", file_path.name])
            except DaoConnectionException as e:
                logger.warning(f"ProtonDrive: could not restore '{old_name}': {e}")
            raise

        self._cli_run(["trash", f"{target_folder}/{old_name}"])
        self._purge_old_versions(file_path, remote["parentUid"])

    def _purge_old_versions(self, file_path: Path, parent_uid: str):
        """Permanently deletes the trashed versions of the file beyond `keep_versions`."""
        res = subprocess.run(
            [self.cli_path, "filesystem", "list", "--json", "/trash"],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            logger.warning(f"ProtonDrive: could not list the trash: {res.stderr.strip()}")
            return

        # only versions renamed by _upload_keeping_versions, from the same folder
        pattern = re.compile(
            re.escape(file_path.stem)
            + r" \(\d{4}-\d{2}-\d{2} \d{2}-\d{2}-\d{2}\)"
            + re.escape(file_path.suffix)
        )
        versions = [
            node
            for node in json.loads(res.stdout)
            if node.get("parentUid") == parent_uid
            and pattern.fullmatch(node.get("name", {}).get("value", ""))
        ]
        versions.sort(key=lambda node: node["trashTime"], reverse=True)

        for node in versions[self.keep_versions :]:
            name = node["name"]["value"]
            try:
                self._cli_run(["delete", f"/trash/{name}"])
                logger.debug(f"ProtonDrive: old version '{name}' deleted.")
            except DaoConnectionException as e:
                logger.warning(f"ProtonDrive: could not delete old version '{name}': {e}")

    def _cli_info(self, path: str) -> dict | None:
        """Returns the remote node metadata, or None if it does not exist."""
        res = subprocess.run(
            [self.cli_path, "filesystem", "info", "--json", path],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            return None
        return json.loads(res.stdout)

    def _cli_run(self, args: list[str]):
        res = subprocess.run(
            [self.cli_path, "filesystem", *args],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            raise DaoConnectionException(
                f"ProtonDrive: '{' '.join(args)}' failed: {(res.stderr or res.stdout).strip()}"
            )

    def _cli_upload(self, file_path: Path, target_folder: str):
        cmd = [
            self.cli_path,
            "filesystem",
            "upload",
            "-f",
            self.conflict_strategy,
            "-d",
            "merge",
            str(file_path),
            target_folder,
        ]

        logger.debug(
            f"ProtonDrive: Uploading '{file_path.name}' to '{target_folder}'..."
        )
        try:
            res = subprocess.run(

                cmd,
                capture_output=True,
                text=True,
                check=False,
            )
        except Exception as e:
            raise DaoConnectionException(
                f"ProtonDrive: Error invoking CLI for '{file_path.name}': {e}"
            )

        if res.returncode != 0:
            err_output = (res.stderr or res.stdout or "").strip()
            err_lower = err_output.lower()

            if any(
                k in err_lower
                for k in [
                    "could not resolve",
                    "connection refused",
                    "network is unreachable",
                    "no internet",
                    "connection reset",
                    "timed out",
                ]
            ):
                raise NoInternet(
                    f"ProtonDrive: Network error uploading '{file_path.name}': {err_output}"
                )
            elif any(
                k in err_lower
                for k in [
                    "not logged in",
                    "unauthorized",
                    "authentication required",
                    "session expired",
                    "login required",
                ]
            ):
                raise AuthentificationRequiredException(
                    f"ProtonDrive: Authentication expired during upload of '{file_path.name}': {err_output}"
                )
            else:
                raise DaoConnectionException(
                    f"ProtonDrive: Failed to upload '{file_path.name}': {err_output}"
                )

        logger.debug(f"ProtonDrive: Successfully uploaded '{file_path.name}'.")

    def _upload_single_file_rclone(self, file_path: Path, target_folder: str):
        remote_dest = (
            f"{self.rclone_remote}:{target_folder.lstrip('/')}/{file_path.name}"
        )
        cmd = [self.rclone_path, "copyto", str(file_path), remote_dest]

        logger.debug(
            f"ProtonDrive (rclone): Copying '{file_path.name}' -> '{remote_dest}'..."
        )
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                check=False,
            )
        except Exception as e:
            raise DaoConnectionException(
                f"ProtonDrive (rclone): Execution error for '{file_path.name}': {e}"
            )

        if res.returncode != 0:
            err_output = (res.stderr or res.stdout or "").strip()
            err_lower = err_output.lower()

            if any(
                k in err_lower
                for k in [
                    "could not resolve",
                    "connection refused",
                    "network is unreachable",
                    "dial tcp",
                ]
            ):
                raise NoInternet(
                    f"ProtonDrive (rclone): Network error uploading '{file_path.name}': {err_output}"
                )
            elif any(
                k in err_lower
                for k in ["unauthorized", "authentication failed", "auth"]
            ):
                raise AuthentificationRequiredException(
                    f"ProtonDrive (rclone): Auth error uploading '{file_path.name}': {err_output}"
                )
            else:
                raise DaoConnectionException(
                    f"ProtonDrive (rclone): Upload error for '{file_path.name}': {err_output}"
                )

    def list_files(self, remote_folder: str) -> dict[str, str]:
        root = self._normalize_remote_path(remote_folder).rstrip("/")

        if self.backend == "rclone":
            res = subprocess.run(
                [
                    self.rclone_path,
                    "lsjson",
                    "-R",
                    "--files-only",
                    "--hash",
                    "--hash-type",
                    "sha1",
                    f"{self.rclone_remote}:{root.lstrip('/')}",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                if "directory not found" in res.stderr.lower():
                    return {}
                raise DaoException(
                    f"ProtonDrive (rclone): Failed to list '{root}': {res.stderr.strip()}"
                )
            return {
                item["Path"]: (item.get("Hashes") or {}).get("sha1", "")
                for item in json.loads(res.stdout)
            }

        files = {}
        pending = [""]
        while pending:
            prefix = pending.pop()
            res = subprocess.run(
                [self.cli_path, "filesystem", "list", "--json", f"{root}/{prefix}".rstrip("/")],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                if not prefix and "not found" in (res.stderr + res.stdout).lower():
                    return {}
                raise DaoException(
                    f"ProtonDrive: Failed to list '{root}/{prefix}': {(res.stderr or res.stdout).strip()}"
                )
            for node in json.loads(res.stdout):
                path = prefix + node["name"]["value"]
                if node["type"] == "folder":
                    pending.append(path + "/")
                elif node["type"] == "file":
                    revision = node.get("activeRevision") or {}
                    files[path] = revision.get("claimedDigests", {}).get("sha1") or ""
        return files

    def file_hash(self, remote_folder: str, file: str) -> str | None:
        root = self._normalize_remote_path(remote_folder).rstrip("/")
        if self.backend == "rclone":
            res = subprocess.run(
                [
                    self.rclone_path,
                    "lsjson",
                    "--hash",
                    "--hash-type",
                    "sha1",
                    f"{self.rclone_remote}:{root.lstrip('/')}/{file}",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            items = json.loads(res.stdout) if res.returncode == 0 else []
            if not items:
                return None
            return (items[0].get("Hashes") or {}).get("sha1", "")

        node = self._cli_info(f"{root}/{file}")
        if node is None:
            return None
        return ((node.get("activeRevision") or {}).get("claimedDigests") or {}).get("sha1") or ""

    def delete_files(self, remote_folder: str, files: list[str]):
        root = self._normalize_remote_path(remote_folder).rstrip("/")
        for rel_path in files:
            if self.backend == "rclone":
                cmd = [
                    self.rclone_path,
                    "deletefile",
                    f"{self.rclone_remote}:{root.lstrip('/')}/{rel_path}",
                ]
            else:
                cmd = [self.cli_path, "filesystem", "trash", f"{root}/{rel_path}"]
            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if res.returncode != 0:
                raise DaoException(
                    f"ProtonDrive: Failed to delete '{root}/{rel_path}': {(res.stderr or res.stdout).strip()}"
                )
            logger.debug(f"ProtonDrive: '{root}/{rel_path}' deleted.")

    def download_files(
        self, remote_folder: str, files: list[str], local_base_path: Path
    ):
        normalized_remote = self._normalize_remote_path(remote_folder).rstrip("/")
        for rel_path in files:
            remote_path = f"{normalized_remote}/{rel_path}"
            target = local_base_path / rel_path
            os.makedirs(target.parent, exist_ok=True)

            if self.backend == "rclone":
                cmd = [
                    self.rclone_path,
                    "copyto",
                    f"{self.rclone_remote}:{remote_path.lstrip('/')}",
                    str(target),
                ]
            else:
                # the CLI downloads into a folder, "remove" overwrites the local copy
                cmd = [
                    self.cli_path,
                    "filesystem",
                    "download",
                    "-f",
                    "remove",
                    remote_path,
                    str(target.parent),
                ]

            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if res.returncode != 0:
                err_output = (res.stderr or res.stdout or "").strip()
                if any(
                    k in err_output.lower()
                    for k in [
                        "could not resolve",
                        "connection refused",
                        "network is unreachable",
                        "dial tcp",
                        "timed out",
                    ]
                ):
                    raise NoInternet(
                        f"ProtonDrive: Network error downloading '{rel_path}': {err_output}"
                    )
                raise DaoException(
                    f"ProtonDrive: Failed to download '{remote_path}': {err_output}"
                )
            logger.debug(f"ProtonDrive: downloaded '{remote_path}' -> '{target}'")
