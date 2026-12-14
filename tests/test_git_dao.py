import io
import json
import os
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from git.exc import GitCommandError

from src.dao import gitCloudDAO
from src.dao.gitCloudDAO import GitCloudDAO
from src.exceptions.DaoException import (
    AuthentificationRequiredException,
    DaoConnectionException,
    DaoException,
    NoCredentialFileException,
    NoInternet,
)


@pytest.fixture
def git_dao():
    return GitCloudDAO()


def test_init_connection_invalid_json(git_dao):
    with patch("os.path.exists", return_value=True), patch(
        "builtins.open", return_value=io.StringIO("invalid json")
    ):
        with pytest.raises(NoCredentialFileException) as exc_info:
            git_dao.init_connection()
        assert "invalid credentials JSON" in str(exc_info.value)


def test_init_connection_missing_repo_url(git_dao):
    creds_json = json.dumps({"auth_type": "none"})
    with patch("os.path.exists", return_value=True), patch(
        "builtins.open", return_value=io.StringIO(creds_json)
    ):
        with pytest.raises(NoCredentialFileException) as exc_info:
            git_dao.init_connection()
        assert "repository_url' is missing" in str(exc_info.value)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr("src.utils.DATA_DIR", str(tmp_path))
    (tmp_path / "credentials").mkdir()
    return tmp_path


def _write_creds(data_dir, creds):
    (data_dir / "credentials" / "git_credentials.json").write_text(json.dumps(creds))


def _init(git_dao, url):
    folder = MagicMock(repository_url=url, branch="main")
    with patch("git.Repo.clone_from") as mock_clone:
        git_dao.init_connection(folder=folder)
    return mock_clone.call_args


def test_ssh_url_needs_no_credentials_file(git_dao, data_dir):
    clone_args = _init(git_dao, "git@github.com:user/repo.git")

    assert clone_args[0][0] == "git@github.com:user/repo.git"
    assert "BatchMode=yes" in git_dao.git_env["GIT_SSH_COMMAND"]
    assert git_dao.git_env["GIT_TERMINAL_PROMPT"] == "0"
    assert not git_dao.token_in_url


def test_https_url_uses_the_token_of_its_host(git_dao, data_dir):
    _write_creds(data_dir, {"tokens": {"github.com": "gh_tok", "gitlab.com": "gl_tok"}})

    clone_args = _init(git_dao, "https://gitlab.com/user/repo.git")

    assert clone_args[0][0] == "https://oauth2:gl_tok@gitlab.com/user/repo.git"
    assert "GIT_SSH_COMMAND" not in git_dao.git_env or "BatchMode" not in git_dao.git_env["GIT_SSH_COMMAND"]
    assert git_dao.token_in_url


def test_old_single_token_serves_every_host(git_dao, data_dir):
    _write_creds(data_dir, {"auth_type": "token", "username": "me", "token": "old_tok"})

    clone_args = _init(git_dao, "https://gitlab.com/user/repo.git")

    assert clone_args[0][0] == "https://me:old_tok@gitlab.com/user/repo.git"


def test_https_without_token_fails_instead_of_prompting(git_dao, data_dir):
    err = GitCommandError("clone", "fatal: could not read Username for 'https://github.com': terminal prompts disabled")
    with patch("git.Repo.clone_from", side_effect=err) as mock_clone:
        with pytest.raises(AuthentificationRequiredException):
            git_dao.init_connection(folder=MagicMock(repository_url="https://github.com/u/r.git", branch="main"))
    assert mock_clone.call_args[0][0] == "https://github.com/u/r.git"


@pytest.mark.parametrize("configured, expected_env", [
    ("", {"GIT_AUTHOR_NAME": "Sync Files Bot", "GIT_COMMITTER_EMAIL": "bot@sync-files-to-cloud.local"}),
    ("set", {}),
])
def test_author_comes_from_git_config_bot_only_as_fallback(git_dao, configured, expected_env):
    git_dao.repo = MagicMock()
    git_dao.repo.config_reader.return_value.get_value.return_value = configured
    git_dao.git_env = {}

    git_dao._fill_missing_author()

    for key, value in expected_env.items():
        assert git_dao.git_env[key] == value
    if not expected_env:
        assert git_dao.git_env == {}


def test_save_token_keeps_other_hosts_and_is_private(data_dir):
    _write_creds(data_dir, {"tokens": {"github.com": "gh_tok"}})

    gitCloudDAO.save_token("https://gitlab.com/user/repo.git", "gl_tok")

    creds_file = data_dir / "credentials" / "git_credentials.json"
    assert json.loads(creds_file.read_text()) == {"tokens": {"github.com": "gh_tok", "gitlab.com": "gl_tok"}}
    if os.name == "posix":
        assert creds_file.stat().st_mode & 0o777 == 0o600


def test_check_connection_reports_error_without_the_token(data_dir):
    err = subprocess.CalledProcessError(128, "git", stderr="fatal: Authentication failed for 'https://x:secret@h/r'")
    with patch("src.dao.gitCloudDAO.subprocess.run", side_effect=err) as mock_run:
        message = gitCloudDAO.check_connection("https://h/r", "secret")

    assert "secret" not in message and "Authentication failed" in message
    assert mock_run.call_args[0][0] == ["git", "ls-remote", "--heads", "https://oauth2:secret@h/r"]


def test_check_connection_ok(data_dir):
    with patch("src.dao.gitCloudDAO.subprocess.run"):
        assert gitCloudDAO.check_connection("git@h:r.git", "") is None


def test_get_token_url(git_dao):
    url = "https://github.com/owner/repo.git"
    token_url = git_dao._get_token_url(url, "myuser", "mytoken123")
    assert token_url == "https://myuser:mytoken123@github.com/owner/repo.git"

    # With default username
    token_url_default = git_dao._get_token_url(url, "", "mytoken123")
    assert token_url_default == "https://oauth2:mytoken123@github.com/owner/repo.git"


def test_init_connection_network_error(git_dao):
    creds_json = json.dumps(
        {"repository_url": "https://github.com/user/repo.git", "auth_type": "none"}
    )
    err = GitCommandError("clone", "fatal: Could not resolve host: github.com")
    with patch("os.path.exists", return_value=True), patch(
        "builtins.open", return_value=io.StringIO(creds_json)
    ), patch("pathlib.Path.exists", return_value=False), patch(
        "src.dao.gitCloudDAO.os.makedirs"
    ), patch(
        "git.Repo.clone_from", side_effect=err
    ):
        with pytest.raises(NoInternet):
            git_dao.init_connection()


def test_init_connection_auth_failed_error(git_dao):
    creds_json = json.dumps(
        {"repository_url": "https://github.com/user/repo.git", "auth_type": "none"}
    )
    err = GitCommandError("clone", "fatal: Authentication failed for 'https://...'")
    with patch("os.path.exists", return_value=True), patch(
        "builtins.open", return_value=io.StringIO(creds_json)
    ), patch("pathlib.Path.exists", return_value=False), patch(
        "src.dao.gitCloudDAO.os.makedirs"
    ), patch(
        "git.Repo.clone_from", side_effect=err
    ):
        with pytest.raises(AuthentificationRequiredException):
            git_dao.init_connection(can_open_connection_page=False)



def test_upload_files_not_initialized(git_dao):
    with pytest.raises(DaoConnectionException) as exc_info:
        git_dao.upload_files("/remote", [Path("/tmp/file.txt")])
    assert "connection not initialized" in str(exc_info.value)


def test_upload_files_no_changes(git_dao, tmp_path):
    git_dao.repo = MagicMock()
    git_dao.local_repo_path = tmp_path / "repo"
    git_dao.local_repo_path.mkdir(parents=True, exist_ok=True)

    # Empty git status (no modified files)
    git_dao.repo.git.status.return_value = ""

    src_file = tmp_path / "test.txt"
    src_file.write_text("content")

    git_dao.upload_files("backups", [src_file])

    git_dao.repo.git.add.assert_called_once()
    git_dao.repo.git.commit.assert_not_called()
    git_dao.repo.git.push.assert_not_called()


def test_upload_files_with_changes_commits_and_pushes(git_dao, tmp_path):
    git_dao.repo = MagicMock()
    git_dao.local_repo_path = tmp_path / "repo"
    git_dao.local_repo_path.mkdir(parents=True, exist_ok=True)
    git_dao.branch = "main"
    git_dao.repo_url = "https://github.com/user/repo.git"

    # Non-empty git status (changes detected)
    git_dao.repo.git.status.return_value = " M test.txt"

    src_file = tmp_path / "test.txt"
    src_file.write_text("new content")

    git_dao.upload_files("backups", [src_file])

    git_dao.repo.git.add.assert_called_once()
    git_dao.repo.git.commit.assert_called_once()
    git_dao.repo.git.push.assert_called_once_with("-u", "origin", "main")


def test_upload_files_skips_identical_md5(git_dao, tmp_path):
    git_dao.repo = MagicMock()
    git_dao.local_repo_path = tmp_path / "repo"
    git_dao.local_repo_path.mkdir(parents=True, exist_ok=True)
    git_dao.repo.git.status.return_value = ""

    src_file = tmp_path / "test.txt"
    src_file.write_text("same content")

    dest_file = git_dao.local_repo_path / "test.txt"
    dest_file.write_text("same content")

    with patch("shutil.copy2") as mock_copy:
        git_dao.upload_files("", [src_file])
        mock_copy.assert_not_called()


def test_download_files_copies_from_cached_repo(git_dao, tmp_path):
    git_dao.repo = MagicMock()
    git_dao.local_repo_path = tmp_path / "repo"
    (git_dao.local_repo_path / "backups" / "sub").mkdir(parents=True)
    (git_dao.local_repo_path / "backups" / "sub" / "a.txt").write_text("remote")

    git_dao.download_files("/backups", ["sub/a.txt"], tmp_path / "staging")

    assert (tmp_path / "staging" / "sub" / "a.txt").read_text() == "remote"


def test_download_files_missing_raises(git_dao, tmp_path):
    git_dao.repo = MagicMock()
    git_dao.local_repo_path = tmp_path / "repo"
    with pytest.raises(DaoException):
        git_dao.download_files("backups", ["nope.txt"], tmp_path)


def test_list_files_ignores_git_folder(git_dao, tmp_path):
    git_dao.repo = MagicMock()
    git_dao.local_repo_path = tmp_path / "repo"
    (git_dao.local_repo_path / ".git").mkdir(parents=True)
    (git_dao.local_repo_path / ".git" / "HEAD").write_text("ref")
    (git_dao.local_repo_path / "sub").mkdir()
    (git_dao.local_repo_path / "sub" / "a.txt").write_text("a")

    assert git_dao.list_files("/") == {"sub/a.txt": "0cc175b9c0f1b6a831c399e269772661"}
    assert git_dao.list_files("/missing") == {}


def test_delete_files_commits_removal(git_dao, tmp_path):
    git_dao.repo = MagicMock()
    git_dao.local_repo_path = tmp_path / "repo"
    (git_dao.local_repo_path / "backups").mkdir(parents=True)
    (git_dao.local_repo_path / "backups" / "a.txt").write_text("a")
    git_dao.repo.git.status.return_value = " D backups/a.txt"

    git_dao.delete_files("backups", ["a.txt"])

    assert not (git_dao.local_repo_path / "backups" / "a.txt").exists()
    git_dao.repo.git.add.assert_called_once_with("backups")
    git_dao.repo.git.commit.assert_called_once()
    git_dao.repo.git.push.assert_called_once()


def test_file_hash(git_dao, tmp_path):
    git_dao.repo = MagicMock()
    git_dao.local_repo_path = tmp_path / "repo"
    (git_dao.local_repo_path / "backups").mkdir(parents=True)
    (git_dao.local_repo_path / "backups" / "a.zip").write_text("a")

    assert git_dao.file_hash("backups", "a.zip") == "0cc175b9c0f1b6a831c399e269772661"
    assert git_dao.file_hash("backups", "b.zip") is None
