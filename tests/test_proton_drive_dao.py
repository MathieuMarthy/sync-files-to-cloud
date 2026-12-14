import hashlib
import json
import re
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.dao.protonDriveCloudDAO import (
    DEFAULT_CLI_PATH,
    DEFAULT_CONFLICT_STRATEGY,
    ProtonDriveCloudDAO,
)
from src.exceptions.DaoException import (
    AuthentificationRequiredException,
    DaoConnectionException,
    DaoException,
    NoInternet,
)


@pytest.fixture
def proton_dao():
    with patch("os.path.exists", return_value=False):
        dao = ProtonDriveCloudDAO()
    return dao


def test_dao_initialization_defaults(proton_dao):
    assert proton_dao.backend == "official_cli"
    assert proton_dao.cli_path == DEFAULT_CLI_PATH
    assert proton_dao.conflict_strategy == DEFAULT_CONFLICT_STRATEGY


def test_dao_load_custom_config():
    custom_json = json.dumps(
        {
            "backend": "official_cli",
            "cli_path": "/usr/bin/custom-proton",
            "conflict_strategy": "skip",
        }
    )
    with patch("os.path.exists", return_value=True), patch(
        "builtins.open", pytest.MonkeyPatch().context()
    ):
        with patch("src.utils.path", return_value="credentials/protondrive_credentials.json"):
            with patch("builtins.open", mock_open_helper(custom_json)):
                dao = ProtonDriveCloudDAO()
                assert dao.cli_path == "/usr/bin/custom-proton"
                assert dao.conflict_strategy == "skip"


def mock_open_helper(content):
    import io

    def _open(*args, **kwargs):
        return io.StringIO(content)

    return _open


def test_determine_target_folder_root(proton_dao):
    file = Path("/home/user/docs/file.txt")
    dest = proton_dao._determine_target_folder(file, "/my_remote", None)
    assert dest == "/my_remote"


def test_determine_target_folder_subdir(proton_dao):
    base = Path("/home/user/docs")
    file = Path("/home/user/docs/sub/folder/file.txt")
    dest = proton_dao._determine_target_folder(file, "/my_remote", base)
    assert dest == "/my_remote/sub/folder"


def test_determine_target_folder_subdir_with_root_remote(proton_dao):
    base = Path("/home/user/docs")
    file = Path("/home/user/docs/sub/file.txt")
    dest = proton_dao._determine_target_folder(file, "/", base)
    assert dest == "/sub"


def test_init_connection_cli_not_found(proton_dao):
    with patch("shutil.which", return_value=None), patch("os.path.isfile", return_value=False):
        with pytest.raises(DaoConnectionException) as exc_info:
            proton_dao.init_connection()
        assert "not found in PATH" in str(exc_info.value)


def test_init_connection_success(proton_dao):
    mock_run = MagicMock(returncode=0, stdout="Folder 1\nFolder 2", stderr="")
    with patch("shutil.which", return_value="/bin/proton-drive"), patch(
        "subprocess.run", return_value=mock_run
    ) as mock_subproc:
        proton_dao.init_connection()
        mock_subproc.assert_called_once()
        assert mock_subproc.call_args[0][0] == [
            "/bin/proton-drive",
            "filesystem",
            "list",
            "/",
        ]


def test_init_connection_auto_discovers_home_local_bin(proton_dao):
    mock_run = MagicMock(returncode=0, stdout="Folder 1\nFolder 2", stderr="")
    candidate_path = Path.home() / ".local" / "bin" / "proton-drive"

    def mock_isfile(p):
        return str(p) == str(candidate_path)

    with patch("shutil.which", return_value=None), patch(
        "os.path.isfile", side_effect=mock_isfile
    ), patch("os.access", return_value=True), patch(
        "subprocess.run", return_value=mock_run
    ):
        proton_dao.init_connection()
        assert proton_dao.cli_path == str(candidate_path)


def test_init_connection_auth_required(proton_dao):
    mock_run = MagicMock(returncode=1, stdout="", stderr="Error: unauthorized, not logged in")
    with patch("shutil.which", return_value="/bin/proton-drive"), patch(
        "subprocess.run", return_value=mock_run
    ):
        with pytest.raises(AuthentificationRequiredException):
            proton_dao.init_connection(can_open_connection_page=False)


def test_init_connection_auth_login_when_allowed(proton_dao):
    mock_check = MagicMock(returncode=1, stdout="", stderr="Error: session expired")
    mock_login = MagicMock(returncode=0, stdout="Login successful", stderr="")

    with patch("shutil.which", return_value="/bin/proton-drive"), patch(
        "subprocess.run", side_effect=[mock_check, mock_login]
    ) as mock_subproc:
        proton_dao.init_connection(can_open_connection_page=True)
        assert mock_subproc.call_count == 2
        assert mock_subproc.call_args_list[1][0][0] == ["/bin/proton-drive", "auth", "login"]


def test_init_connection_network_error(proton_dao):
    mock_run = MagicMock(returncode=1, stdout="", stderr="Error: could not resolve host proton.me")
    with patch("shutil.which", return_value="/bin/proton-drive"), patch(
        "subprocess.run", return_value=mock_run
    ):
        with pytest.raises(NoInternet):
            proton_dao.init_connection()



def test_normalize_remote_path(proton_dao):
    assert proton_dao._normalize_remote_path("") == "/my-files"
    assert proton_dao._normalize_remote_path("/") == "/my-files"
    assert proton_dao._normalize_remote_path("/test") == "/my-files/test"
    assert proton_dao._normalize_remote_path("test") == "/my-files/test"
    assert proton_dao._normalize_remote_path("/my-files/test") == "/my-files/test"
    assert proton_dao._normalize_remote_path("/devices/laptop") == "/devices/laptop"


def test_upload_files_empty(proton_dao):
    with patch("subprocess.run") as mock_subproc:
        proton_dao.upload_files("/remote", [])
        mock_subproc.assert_not_called()


def test_upload_files_success(proton_dao, tmp_path):
    test_file = tmp_path / "test.txt"
    test_file.write_text("hello proton")

    proton_dao._folder_cache.add("/my-files/remote")
    proton_dao._folder_cache.add("/my-files/remote/dir")
    mock_run = MagicMock(returncode=0, stdout="uploaded", stderr="")

    with patch("subprocess.run", return_value=mock_run) as mock_subproc:
        proton_dao.upload_files("/remote/dir", [test_file])
        mock_subproc.assert_called_once()
        args = mock_subproc.call_args[0][0]
        assert args == [
            "proton-drive",
            "filesystem",
            "upload",
            "-f",
            "replace",
            "-d",
            "merge",
            str(test_file),
            "/my-files/remote/dir",
        ]


def test_upload_files_network_error(proton_dao, tmp_path):
    test_file = tmp_path / "test.txt"
    test_file.write_text("data")

    proton_dao._folder_cache.add("/my-files/remote")
    mock_run = MagicMock(returncode=1, stdout="", stderr="Error: network is unreachable")
    with patch("subprocess.run", return_value=mock_run):
        with pytest.raises(NoInternet):
            proton_dao.upload_files("/remote", [test_file])


def test_upload_files_auth_expired(proton_dao, tmp_path):
    test_file = tmp_path / "test.txt"
    test_file.write_text("data")

    proton_dao._folder_cache.add("/my-files/remote")
    mock_run = MagicMock(returncode=1, stdout="", stderr="Error: token expired, login required")
    with patch("subprocess.run", return_value=mock_run):
        with pytest.raises(AuthentificationRequiredException):
            proton_dao.upload_files("/remote", [test_file])



def test_upload_files_rclone(tmp_path):
    test_file = tmp_path / "doc.txt"
    test_file.write_text("rclone content")

    dao = ProtonDriveCloudDAO()
    dao.backend = "rclone"
    dao.rclone_path = "rclone"
    dao.rclone_remote = "myproton"

    mock_run = MagicMock(returncode=0, stdout="", stderr="")
    with patch("subprocess.run", return_value=mock_run) as mock_subproc:
        dao.upload_files("/remote/folder", [test_file])
        mock_subproc.assert_called_once()
        args = mock_subproc.call_args[0][0]
        assert args == [
            "rclone",
            "copyto",
            str(test_file),
            "myproton:remote/folder/doc.txt",
        ]


def test_ensure_folder_exists_creates_missing_folders(proton_dao):
    # Simulate /my-files/new_dir does not exist, so info fails, then create-folder succeeds
    info_fail = MagicMock(returncode=1, stdout="", stderr="Node not found: new_dir")
    create_ok = MagicMock(returncode=0, stdout="", stderr="")

    with patch("subprocess.run", side_effect=[info_fail, create_ok]) as mock_subproc:
        proton_dao._ensure_folder_exists("/my-files/new_dir")
        assert mock_subproc.call_count == 2
        assert mock_subproc.call_args_list[0][0][0] == [
            "proton-drive",
            "filesystem",
            "info",
            "/my-files/new_dir",
        ]
        assert mock_subproc.call_args_list[1][0][0] == [
            "proton-drive",
            "filesystem",
            "create-folder",
            "/my-files",
            "new_dir",
        ]
        assert "/my-files/new_dir" in proton_dao._folder_cache


def test_download_files_cli(proton_dao, tmp_path):
    with patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_run:
        proton_dao.download_files("/backup", ["sub/a.txt"], tmp_path)

    assert mock_run.call_args[0][0] == [
        "proton-drive",
        "filesystem",
        "download",
        "-f",
        "remove",
        "/my-files/backup/sub/a.txt",
        str(tmp_path / "sub"),
    ]
    assert (tmp_path / "sub").is_dir()


def test_download_files_rclone(proton_dao, tmp_path):
    proton_dao.backend = "rclone"
    with patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_run:
        proton_dao.download_files("backup", ["a.txt"], tmp_path)

    assert mock_run.call_args[0][0] == [
        "rclone",
        "copyto",
        "protondrive:backup/a.txt",
        str(tmp_path / "a.txt"),
    ]


def test_download_files_not_found_raises(proton_dao, tmp_path):
    res = MagicMock(returncode=1, stderr="", stdout="Node not found: backup")
    with patch("subprocess.run", return_value=res):
        with pytest.raises(DaoException):
            proton_dao.download_files("/backup", ["a.txt"], tmp_path)



def _fake_cli(remote=None, trash=(), fail_upload=False):
    """Fake proton-drive CLI for keep_versions tests, records every command."""
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd[2:])
        action = cmd[2]
        if action == "info":
            if remote is None:
                return MagicMock(returncode=1, stdout="", stderr="Node not found")
            return MagicMock(returncode=0, stdout=json.dumps(remote), stderr="")
        if action == "list":
            return MagicMock(returncode=0, stdout=json.dumps(list(trash)), stderr="")
        if action == "upload" and fail_upload:
            return MagicMock(returncode=1, stdout="", stderr="network is unreachable")
        return MagicMock(returncode=0, stdout="", stderr="")

    return run, calls


def _trashed(name, trash_time, parent="folder-uid"):
    return {"name": {"ok": True, "value": name}, "parentUid": parent, "trashTime": trash_time}


@pytest.fixture
def versioned_dao(proton_dao, tmp_path):
    proton_dao.keep_versions = 1
    proton_dao._folder_cache.add("/my-files/backup")
    file = tmp_path / "data.zip"
    file.write_text("new content")
    return proton_dao, file


def test_keep_versions_first_upload(versioned_dao):
    dao, file = versioned_dao
    run, calls = _fake_cli(remote=None)
    with patch("subprocess.run", side_effect=run):
        dao.upload_files("/backup", [file])
    assert [c[0] for c in calls] == ["info", "upload"]


def test_keep_versions_unchanged_file_skipped(versioned_dao):
    dao, file = versioned_dao
    sha1 = hashlib.sha1(b"new content").hexdigest()
    remote = {"parentUid": "folder-uid", "activeRevision": {"claimedDigests": {"sha1": sha1}}}
    run, calls = _fake_cli(remote=remote)
    with patch("subprocess.run", side_effect=run):
        dao.upload_files("/backup", [file])
    assert [c[0] for c in calls] == ["info"]


def test_keep_versions_purges_oldest(versioned_dao):
    dao, file = versioned_dao
    remote = {"parentUid": "folder-uid", "activeRevision": {"claimedDigests": {"sha1": "old"}}}
    trash = [
        _trashed("data (2026-12-10 10-00-00).zip", "2026-12-10T10:00:00.000Z"),
        _trashed("data (2026-12-12 10-00-00).zip", "2026-12-12T10:00:00.000Z"),
        _trashed("data (2026-12-11 10-00-00).zip", "2026-12-11T10:00:00.000Z"),
        _trashed("data (2026-12-01 10-00-00).zip", "2026-12-01T10:00:00.000Z", parent="other"),
        _trashed("data.zip", "2026-12-01T10:00:00.000Z"),
        _trashed("data (copy).zip", "2026-12-01T10:00:00.000Z"),
    ]
    run, calls = _fake_cli(remote=remote, trash=trash)
    with patch("subprocess.run", side_effect=run):
        dao.upload_files("/backup", [file])

    assert [c[0] for c in calls] == ["info", "rename", "upload", "trash", "list", "delete", "delete"]
    old_name = calls[1][2]
    assert re.fullmatch(r"data \(\d{4}-\d\d-\d\d \d\d-\d\d-\d\d\)\.zip", old_name)
    assert calls[3] == ["trash", f"/my-files/backup/{old_name}"]
    assert calls[5:] == [
        ["delete", "/trash/data (2026-12-11 10-00-00).zip"],
        ["delete", "/trash/data (2026-12-10 10-00-00).zip"],
    ]


def test_keep_versions_upload_failure_restores_old_version(versioned_dao):
    dao, file = versioned_dao
    remote = {"parentUid": "folder-uid", "activeRevision": {"claimedDigests": {"sha1": "old"}}}
    run, calls = _fake_cli(remote=remote, fail_upload=True)
    with patch("subprocess.run", side_effect=run):
        with pytest.raises(NoInternet):
            dao.upload_files("/backup", [file])

    old_name = calls[1][2]
    assert calls[-1] == ["rename", f"/my-files/backup/{old_name}", "data.zip"]


def _node(name, type_, sha1=None):
    node = {"name": {"ok": True, "value": name}, "type": type_}
    if sha1:
        node["activeRevision"] = {"claimedDigests": {"sha1": sha1}}
    return node


def test_list_files_cli_walks_subfolders(proton_dao):
    listings = {
        "/my-files/backup": [_node("sub", "folder"), _node("a.txt", "file", "sha_a")],
        "/my-files/backup/sub": [_node("b.txt", "file")],
    }

    def run(cmd, **kwargs):
        return MagicMock(returncode=0, stdout=json.dumps(listings[cmd[-1]]))

    with patch("subprocess.run", side_effect=run):
        assert proton_dao.list_files("backup") == {"a.txt": "sha_a", "sub/b.txt": ""}


def test_list_files_cli_missing_folder(proton_dao):
    res = MagicMock(returncode=1, stderr="", stdout="Node not found: backup")
    with patch("subprocess.run", return_value=res):
        assert proton_dao.list_files("backup") == {}


def test_list_files_rclone(proton_dao):
    proton_dao.backend = "rclone"
    out = json.dumps([{"Path": "sub/a.txt", "Hashes": {"sha1": "sha_a"}}])
    with patch("subprocess.run", return_value=MagicMock(returncode=0, stdout=out)) as mock_run:
        assert proton_dao.list_files("backup") == {"sub/a.txt": "sha_a"}
    assert mock_run.call_args[0][0][-1] == "protondrive:backup"


def test_delete_files_cli_trashes(proton_dao):
    with patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_run:
        proton_dao.delete_files("backup", ["sub/a.txt"])
    assert mock_run.call_args[0][0] == [
        "proton-drive", "filesystem", "trash", "/my-files/backup/sub/a.txt"
    ]


def test_file_hash_cli(proton_dao):
    found = MagicMock(returncode=0, stdout=json.dumps(_node("shared.zip", "file", "sha_zip")))
    with patch("subprocess.run", return_value=found) as mock_run:
        assert proton_dao.file_hash("backup", "shared.zip") == "sha_zip"
    assert mock_run.call_args[0][0][-1] == "/my-files/backup/shared.zip"

    with patch("subprocess.run", return_value=MagicMock(returncode=1, stdout="")):
        assert proton_dao.file_hash("backup", "shared.zip") is None
