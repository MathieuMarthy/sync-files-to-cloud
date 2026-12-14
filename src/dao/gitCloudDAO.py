import hashlib
import json
import logging
import os.path
import shutil
import subprocess
import urllib.parse
from pathlib import Path

import git
from git.exc import GitCommandError

from src import utils
from src.dao.cloudDAO import CloudDAO
from src.exceptions.DaoException import (
    AuthentificationRequiredException,
    DaoConnectionException,
    DaoException,
    NoCredentialFileException,
    NoInternet,
)

logger = logging.getLogger("sync_files_to_cloud")

CREDENTIALS_PATH = "credentials/git_credentials.json"
CACHE_DIR_PATH = ".cache/git_repos"


def read_credentials() -> dict:
    """{"tokens": {host: token}}; an old file has a single "token" (and "username") for every host."""
    creds_file = utils.path(CREDENTIALS_PATH)
    if not os.path.exists(creds_file):
        return {}  # SSH needs none, HTTPS may use a git credential helper
    try:
        with open(creds_file, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        raise NoCredentialFileException(
            f"Git: invalid credentials JSON file at {CREDENTIALS_PATH}: {e}"
        )


def is_https(url: str) -> bool:
    """The URL picks the auth: http(s) uses a token, anything else (git@…, ssh://) uses SSH."""
    return urllib.parse.urlsplit(url).scheme in ("http", "https")


def token_for(url: str, creds: dict) -> str:
    host = urllib.parse.urlsplit(url).hostname or ""
    return creds.get("tokens", {}).get(host) or creds.get("token", "")


def save_token(url: str, token: str):
    """Stores the token under the URL's host, so tokens of several hosts live side by side."""
    creds = read_credentials()
    creds.setdefault("tokens", {})[urllib.parse.urlsplit(url).hostname] = token
    creds_file = utils.path(CREDENTIALS_PATH)
    tmp_path = creds_file + ".tmp"
    with os.fdopen(os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(creds, f, indent=2)
    os.replace(tmp_path, creds_file)


def _hide(text: str, token: str) -> str:
    return text.replace(token, "********") if token else text


def _auth(url: str, username: str, token: str) -> tuple[str, dict]:
    """URL to give git, and an environment where git fails instead of waiting for input."""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    if is_https(url):
        return (GitCloudDAO._get_token_url(url, username, token) if token else url), env
    # agent, ~/.ssh/config and ~/.ssh keys; BatchMode fails on a passphrase instead of hanging
    env["GIT_SSH_COMMAND"] = (
        env.get("GIT_SSH_COMMAND", "ssh") + " -o BatchMode=yes -o StrictHostKeyChecking=accept-new"
    )
    return url, env


def check_connection(url: str, token: str) -> str | None:
    """Runs git ls-remote with the auth the sync would use: None if it works, else the error."""
    try:
        auth_url, env = _auth(url, read_credentials().get("username", ""), token)
        subprocess.run(
            ["git", "ls-remote", "--heads", auth_url],
            env=env, capture_output=True, text=True, timeout=30, check=True,
        )
    except subprocess.CalledProcessError as e:
        return _hide(e.stderr.strip() or str(e), token)
    except (subprocess.TimeoutExpired, OSError, DaoException) as e:
        return _hide(str(e), token)
    return None


class GitCloudDAO(CloudDAO):
    def __init__(self):
        super().__init__()
        self.repo = None
        self.repo_url = None
        self.username = None
        self.token = None
        self.token_in_url = False
        self.branch = "main"
        self.local_repo_path = None
        self.git_env = {}

    def init_connection(self, can_open_connection_page: bool = False, folder=None):
        creds = read_credentials()

        self.repo_url = (folder and getattr(folder, "repository_url", None)) or creds.get("repository_url")
        if not self.repo_url:
            raise NoCredentialFileException(
                f"Git: 'repository_url' is missing in config.yaml or {CREDENTIALS_PATH}"
            )

        self.branch = (folder and getattr(folder, "branch", None)) or creds.get("branch", "main")
        self.username = creds.get("username", "")
        self.token = token_for(self.repo_url, creds) if is_https(self.repo_url) else ""
        auth_repo_url, self.git_env = _auth(self.repo_url, self.username, self.token)
        self.token_in_url = auth_repo_url != self.repo_url

        # Generate a unique cache directory for this repository URL
        url_hash = hashlib.md5(self.repo_url.encode("utf-8")).hexdigest()[:10]
        repo_name = os.path.basename(self.repo_url.rstrip("/")).replace(".git", "")
        self.local_repo_path = Path(
            utils.path(os.path.join(CACHE_DIR_PATH, f"{repo_name}_{url_hash}"))
        )

        try:
            if not self.local_repo_path.exists():
                logger.debug(
                    f"Git: cloning repository {self.repo_url} into {self.local_repo_path} (branch: {self.branch})"
                )
                os.makedirs(self.local_repo_path.parent, exist_ok=True)
                try:
                    self.repo = git.Repo.clone_from(
                        auth_repo_url,
                        str(self.local_repo_path),
                        branch=self.branch,
                        env=self.git_env,
                    )
                except GitCommandError as clone_err:
                    if "Remote branch" in str(clone_err) or "not found" in str(clone_err):
                        logger.debug(
                            f"Git: branch '{self.branch}' not found on remote (possibly empty repository). Cloning without branch flag..."
                        )
                        self.repo = git.Repo.clone_from(
                            auth_repo_url,
                            str(self.local_repo_path),
                            env=self.git_env,
                        )
                        try:
                            self.repo.git.checkout("-b", self.branch)
                        except GitCommandError:
                            try:
                                self.repo.git.checkout(self.branch)
                            except GitCommandError:
                                pass
                    else:
                        raise clone_err
            else:
                logger.debug(
                    f"Git: repository exists in cache at {self.local_repo_path}, updating..."
                )
                self.repo = git.Repo(str(self.local_repo_path))
                with self.repo.git.custom_environment(**self.git_env):
                    self.repo.git.remote("set-url", "origin", auth_repo_url)
                    try:
                        self.repo.git.fetch("origin", self.branch)
                        self.repo.git.reset("--hard", f"origin/{self.branch}")
                    except GitCommandError:
                        logger.debug(
                            f"Git: could not fetch origin/{self.branch} (branch may not exist remotely yet)."
                        )
                    try:
                        self.repo.git.checkout(self.branch)
                    except GitCommandError:
                        self.repo.git.checkout("-b", self.branch)

            # Restore original clean URL in git config to prevent storing tokens on disk
            if self.token_in_url:
                self.repo.git.remote("set-url", "origin", self.repo_url)
            self._fill_missing_author()

            logger.debug("Git: connection initialized successfully")
        except GitCommandError as e:
            err_str = _hide(str(e), self.token)
            logger.error(f"Git connection/sync error: {err_str}")

            if (
                "Authentication failed" in err_str
                or "Permission denied" in err_str
                or "Could not read from remote" in err_str
                or "terminal prompts disabled" in err_str  # HTTPS without a token
            ):
                if not can_open_connection_page:
                    raise AuthentificationRequiredException(
                        f"Git: Authentication failed for {self.repo_url}"
                    )
                raise DaoConnectionException(f"Git authentication error: {err_str}")
            elif (
                "Could not resolve host" in err_str
                or "unable to access" in err_str
                or "Connection timed out" in err_str
            ):
                raise NoInternet(
                    f"No Internet access or remote git server is unreachable: {err_str}"
                )
            else:
                raise DaoConnectionException(
                    f"Git synchronization failed during init: {err_str}"
                )

    def _fill_missing_author(self):
        """Commits use the machine's git user.name/user.email; the bot only fills what is missing."""
        reader = self.repo.config_reader()
        for key, default in (("name", "Sync Files Bot"), ("email", "bot@sync-files-to-cloud.local")):
            if not reader.get_value("user", key, ""):
                self.git_env.setdefault(f"GIT_AUTHOR_{key.upper()}", default)
                self.git_env.setdefault(f"GIT_COMMITTER_{key.upper()}", default)

    @staticmethod
    def _get_token_url(repo_url: str, username: str, token: str) -> str:
        """Inject username and token into HTTPS repo URL securely in memory."""
        if not repo_url.startswith("http://") and not repo_url.startswith("https://"):
            return repo_url
        parsed = urllib.parse.urlsplit(repo_url)
        user_part = (
            f"{urllib.parse.quote_plus(username) if username else 'oauth2'}:{urllib.parse.quote_plus(token)}"
        )
        netloc = f"{user_part}@{parsed.hostname}"
        if parsed.port:
            netloc += f":{parsed.port}"
        return urllib.parse.urlunsplit(
            (parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment)
        )

    def upload_files(
        self, remote_folder: str, files: list[Path], local_base_path: Path = None
    ):
        if not self.repo or not self.local_repo_path:
            raise DaoConnectionException(
                "Git: connection not initialized. Call init_connection() first."
            )

        logger.info(
            f"Git: preparing upload of {len(files)} files to folder '{remote_folder}'"
        )

        rel_target_dir = remote_folder.strip("/")
        if rel_target_dir:
            dest_folder = self.local_repo_path / rel_target_dir
        else:
            dest_folder = self.local_repo_path

        os.makedirs(dest_folder, exist_ok=True)
        files_modified = 0

        for file in files:
            if local_base_path and file.is_relative_to(local_base_path):
                rel_path = file.relative_to(local_base_path)
                target_file_path = dest_folder / rel_path
            else:
                target_file_path = dest_folder / file.name

            os.makedirs(target_file_path.parent, exist_ok=True)

            if target_file_path.exists():
                local_md5 = utils.calculate_md5(file)
                remote_md5 = utils.calculate_md5(target_file_path)
                if local_md5 == remote_md5:
                    logger.debug(
                        f"Git: file '{file.name}' already up-to-date, skipping."
                    )
                    continue

            logger.debug(f"Git: copying '{file}' -> '{target_file_path}'")
            shutil.copy2(file, target_file_path)
            files_modified += 1

        self._commit_and_push(
            rel_target_dir or ".",
            f"Sync: update {files_modified} file(s) in {remote_folder or '/'}",
        )

    def _commit_and_push(self, add_path: str, commit_msg: str):
        """Stages `add_path` (deletions included), commits and pushes if anything changed."""
        try:
            with self.repo.git.custom_environment(**self.git_env):
                self.repo.git.add(add_path)

                status = self.repo.git.status("--porcelain")
                if not status.strip():
                    logger.info(
                        "Git: no changes detected in files, nothing to commit or push."
                    )
                    return

                self.repo.git.commit("-m", commit_msg)
                logger.debug(f"Git: committed changes with message: '{commit_msg}'")

                if self.token_in_url:
                    self.repo.git.remote(
                        "set-url", "origin", self._get_token_url(self.repo_url, self.username, self.token)
                    )

                try:
                    self.repo.git.push("-u", "origin", self.branch)
                    logger.info(f"Git: pushed commit successfully to {self.branch}")
                finally:
                    if self.token_in_url:
                        self.repo.git.remote("set-url", "origin", self.repo_url)

        except GitCommandError as e:
            err_str = _hide(str(e), self.token)
            logger.error(f"Git error during commit/push: {err_str}")
            if (
                "Could not resolve host" in err_str
                or "unable to access" in err_str
                or "Connection timed out" in err_str
            ):
                raise NoInternet(f"Failed to push to remote server: {err_str}")
            raise DaoConnectionException(f"Git push failed: {err_str}")

    def _remote_folder_path(self, remote_folder: str) -> Path:
        """Folder of the cached clone, already reset to the remote branch by init_connection."""
        if not self.repo or not self.local_repo_path:
            raise DaoConnectionException(
                "Git: connection not initialized. Call init_connection() first."
            )
        return self.local_repo_path / remote_folder.strip("/")

    def list_files(self, remote_folder: str) -> dict[str, str]:
        folder = self._remote_folder_path(remote_folder)
        return {
            file.relative_to(folder).as_posix(): utils.calculate_md5(file)
            for file in folder.rglob("*")
            if file.is_file() and ".git" not in file.relative_to(self.local_repo_path).parts
        }

    def file_hash(self, remote_folder: str, file: str) -> str | None:
        path = self._remote_folder_path(remote_folder) / file
        return utils.calculate_md5(path) if path.is_file() else None

    def delete_files(self, remote_folder: str, files: list[str]):
        folder = self._remote_folder_path(remote_folder)
        for rel_path in files:
            (folder / rel_path).unlink(missing_ok=True)
        self._commit_and_push(
            remote_folder.strip("/") or ".",
            f"Sync: delete {len(files)} file(s) in {remote_folder or '/'}",
        )

    def download_files(
        self, remote_folder: str, files: list[str], local_base_path: Path
    ):
        source_folder = self._remote_folder_path(remote_folder)
        for rel_path in files:
            source = source_folder / rel_path
            if not source.is_file():
                raise DaoException(f"Git: '{rel_path}' not found in '{remote_folder}'")
            target = local_base_path / rel_path
            os.makedirs(target.parent, exist_ok=True)
            shutil.copy2(source, target)
            logger.debug(f"Git: downloaded '{rel_path}' -> '{target}'")
