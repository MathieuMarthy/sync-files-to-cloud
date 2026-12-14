import json
from pathlib import Path
from unittest.mock import MagicMock, mock_open, patch

import pytest
from httplib2 import ServerNotFoundError

from src.dao.gdriveCloudDAO import GDriveCloudDAO
from src.exceptions.DaoException import (
    AuthentificationRequiredException,
    DaoException,
    NoCredentialFileException,
    NoInternet,
)


@pytest.fixture
def gdrive_dao():
    dao = GDriveCloudDAO()
    dao.gdrive_service = MagicMock()
    return dao


def test_init_connection_valid_token(gdrive_dao):
    mock_creds = MagicMock()
    mock_creds.valid = True

    with patch("os.path.exists", return_value=True), patch(
        "google.oauth2.credentials.Credentials.from_authorized_user_file",
        return_value=mock_creds,
    ), patch("src.dao.gdriveCloudDAO.build") as mock_build:
        gdrive_dao.init_connection()
        mock_build.assert_called_once_with("drive", "v3", credentials=mock_creds)


def test_init_connection_expired_token_refreshes(gdrive_dao):
    mock_creds = MagicMock()
    mock_creds.valid = False
    mock_creds.expired = True
    mock_creds.refresh_token = "refresh_token_123"
    mock_creds.to_json.return_value = "{}"

    with patch("os.path.exists", return_value=True), patch(
        "google.oauth2.credentials.Credentials.from_authorized_user_file",
        return_value=mock_creds,
    ), patch("google.auth.transport.requests.Request"), patch(
        "builtins.open", mock_open()
    ), patch(
        "src.dao.gdriveCloudDAO.build"
    ):
        gdrive_dao.init_connection()
        mock_creds.refresh.assert_called_once()


def test_init_connection_no_token_missing_credentials_file(gdrive_dao):
    with patch("os.path.exists", return_value=False):
        with pytest.raises(NoCredentialFileException):
            gdrive_dao.init_connection(can_open_connection_page=False)


def test_init_connection_no_token_auth_required_exception(gdrive_dao):
    def mock_exists(p):
        if "token.json" in str(p):
            return False
        if "gdrive_credentials.json" in str(p):
            return True
        return False

    with patch("os.path.exists", side_effect=mock_exists):
        with pytest.raises(AuthentificationRequiredException):
            gdrive_dao.init_connection(can_open_connection_page=False)


def test_init_connection_open_connection_page_runs_flow(gdrive_dao):
    def mock_exists(p):
        if "token.json" in str(p):
            return False
        if "gdrive_credentials.json" in str(p):
            return True
        return False

    mock_creds = MagicMock()
    mock_creds.valid = True
    mock_creds.to_json.return_value = "{}"

    mock_flow = MagicMock()
    mock_flow.run_local_server.return_value = mock_creds

    with patch("os.path.exists", side_effect=mock_exists), patch(
        "google_auth_oauthlib.flow.InstalledAppFlow.from_client_secrets_file",
        return_value=mock_flow,
    ), patch("builtins.open", mock_open()), patch(
        "src.dao.gdriveCloudDAO.build"
    ):
        gdrive_dao.init_connection(can_open_connection_page=True)
        mock_flow.run_local_server.assert_called_once_with(port=0)




def test_get_or_create_folder_root(gdrive_dao):
    assert gdrive_dao._get_or_create_folder("/") == "root"
    assert gdrive_dao._get_or_create_folder("") == "root"


def test_get_or_create_folder_cached(gdrive_dao):
    gdrive_dao._folder_cache["/photos"] = "folder_123"
    assert gdrive_dao._get_or_create_folder("/photos") == "folder_123"
    gdrive_dao.gdrive_service.files().list.assert_not_called()


def test_get_or_create_folder_existing(gdrive_dao):
    mock_list = MagicMock()
    mock_list.execute.return_value = {"files": [{"id": "found_folder_id", "name": "docs"}]}
    gdrive_dao.gdrive_service.files().list.return_value = mock_list

    folder_id = gdrive_dao._get_or_create_folder("/docs")
    assert folder_id == "found_folder_id"
    assert gdrive_dao._folder_cache["/docs"] == "found_folder_id"


def test_get_or_create_folder_creates_when_not_found(gdrive_dao):
    mock_list = MagicMock()
    mock_list.execute.return_value = {"files": []}
    gdrive_dao.gdrive_service.files().list.return_value = mock_list

    mock_create = MagicMock()
    mock_create.execute.return_value = {"id": "new_created_folder_id"}
    gdrive_dao.gdrive_service.files().create.return_value = mock_create

    folder_id = gdrive_dao._get_or_create_folder("/new_folder")
    assert folder_id == "new_created_folder_id"
    assert gdrive_dao._folder_cache["/new_folder"] == "new_created_folder_id"
    gdrive_dao.gdrive_service.files().create.assert_called_once()


def test_determine_target_folder(gdrive_dao):
    base = Path("/home/user/mydata")
    sub_file = Path("/home/user/mydata/sub/test.txt")
    root_file = Path("/home/user/mydata/test.txt")

    with patch.object(gdrive_dao, "_get_or_create_folder", return_value="sub_id") as mock_get_folder:
        target = gdrive_dao._determine_target_folder(sub_file, "/backup", "default_id", base)
        assert target == "sub_id"
        mock_get_folder.assert_called_once_with("/backup/sub")

    target_root = gdrive_dao._determine_target_folder(root_file, "/backup", "default_id", base)
    assert target_root == "default_id"


def test_upload_files_creates_new_file(gdrive_dao, tmp_path):
    test_file = tmp_path / "hello.txt"
    test_file.write_text("content")

    with patch.object(gdrive_dao, "_get_or_create_folder", return_value="folder_id"), patch.object(
        gdrive_dao, "_find_existing_file", return_value=None
    ), patch.object(gdrive_dao, "_create_new_file") as mock_create:
        gdrive_dao.upload_files("/remote", [test_file])
        mock_create.assert_called_once_with(test_file, "hello.txt", "folder_id")


def test_upload_files_skips_when_md5_matches(gdrive_dao, tmp_path):
    test_file = tmp_path / "hello.txt"
    test_file.write_text("content")

    import hashlib
    file_md5 = hashlib.md5(b"content").hexdigest()

    mock_get = MagicMock()
    mock_get.execute.return_value = {"md5Checksum": file_md5}
    gdrive_dao.gdrive_service.files().get.return_value = mock_get

    with patch.object(gdrive_dao, "_get_or_create_folder", return_value="folder_id"), patch.object(
        gdrive_dao, "_find_existing_file", return_value="existing_file_id"
    ):
        gdrive_dao.upload_files("/remote", [test_file])
        gdrive_dao.gdrive_service.files().update.assert_not_called()


def test_upload_files_updates_when_md5_differs(gdrive_dao, tmp_path):
    test_file = tmp_path / "hello.txt"
    test_file.write_text("content")

    mock_get = MagicMock()
    mock_get.execute.return_value = {"md5Checksum": "different_hash"}
    gdrive_dao.gdrive_service.files().get.return_value = mock_get

    mock_update = MagicMock()
    mock_update.execute.return_value = {"id": "existing_file_id"}
    gdrive_dao.gdrive_service.files().update.return_value = mock_update

    with patch.object(gdrive_dao, "_get_or_create_folder", return_value="folder_id"), patch.object(
        gdrive_dao, "_find_existing_file", return_value="existing_file_id"
    ), patch("googleapiclient.http.MediaFileUpload"):
        gdrive_dao.upload_files("/remote", [test_file])
        gdrive_dao.gdrive_service.files().update.assert_called_once()


def test_upload_files_network_error(gdrive_dao, tmp_path):
    test_file = tmp_path / "hello.txt"
    test_file.write_text("content")

    with patch.object(
        gdrive_dao, "_get_or_create_folder", side_effect=ServerNotFoundError("Server not found")
    ):
        with pytest.raises(NoInternet):
            gdrive_dao.upload_files("/remote", [test_file])


def test_find_path_id_walks_without_creating(gdrive_dao):
    with patch.object(
        gdrive_dao, "_find_existing_file", side_effect=["folder_id", "file_id"]
    ) as mock_find:
        assert gdrive_dao._find_path_id("/backup/it's.txt") == "file_id"
    mock_find.assert_any_call("backup", "root")
    mock_find.assert_any_call("it\\'s.txt", "folder_id")
    gdrive_dao.gdrive_service.files().create.assert_not_called()


def test_download_files_writes_file(gdrive_dao, tmp_path):
    def fake_downloader(fh, request):
        fh.write(b"remote")
        downloader = MagicMock()
        downloader.next_chunk.return_value = (None, True)
        return downloader

    with patch.object(gdrive_dao, "_find_path_id", return_value="file_id"), patch(
        "googleapiclient.http.MediaIoBaseDownload", side_effect=fake_downloader
    ):
        gdrive_dao.download_files("/backup", ["sub/a.txt"], tmp_path)

    gdrive_dao.gdrive_service.files().get_media.assert_called_with(fileId="file_id")
    assert (tmp_path / "sub" / "a.txt").read_bytes() == b"remote"


def test_download_files_missing_raises(gdrive_dao, tmp_path):
    with patch.object(gdrive_dao, "_find_path_id", return_value=None):
        with pytest.raises(DaoException):
            gdrive_dao.download_files("/backup", ["a.txt"], tmp_path)


def test_list_files_walks_subfolders_and_pages(gdrive_dao):
    pages = {
        ("folder_id", None): {
            "files": [
                {"id": "sub_id", "name": "sub", "mimeType": "application/vnd.google-apps.folder"},
                {"id": "doc_id", "name": "notes", "mimeType": "application/vnd.google-apps.document"},
            ],
            "nextPageToken": "p2",
        },
        ("folder_id", "p2"): {
            "files": [{"id": "a_id", "name": "a.txt", "mimeType": "text/plain", "md5Checksum": "md5a"}]
        },
        ("sub_id", None): {
            "files": [{"id": "b_id", "name": "b.txt", "mimeType": "text/plain", "md5Checksum": "md5b"}]
        },
    }

    def fake_list(q, pageToken=None, **kwargs):
        request = MagicMock()
        request.execute.return_value = pages[(q.split("'")[1], pageToken)]
        return request

    gdrive_dao.gdrive_service.files().list.side_effect = fake_list
    with patch.object(gdrive_dao, "_find_path_id", return_value="folder_id"):
        assert gdrive_dao.list_files("/backup") == {"a.txt": "md5a", "sub/b.txt": "md5b"}


def test_list_files_missing_folder(gdrive_dao):
    with patch.object(gdrive_dao, "_find_path_id", return_value=None):
        assert gdrive_dao.list_files("/backup") == {}


def test_delete_files_trashes(gdrive_dao):
    with patch.object(gdrive_dao, "_find_path_id", side_effect=["file_id", None]):
        gdrive_dao.delete_files("/backup", ["a.txt", "gone.txt"])
    gdrive_dao.gdrive_service.files().update.assert_called_once_with(
        fileId="file_id", body={"trashed": True}
    )


def test_file_hash(gdrive_dao):
    gdrive_dao.gdrive_service.files().get().execute.return_value = {"md5Checksum": "md5zip"}
    with patch.object(gdrive_dao, "_find_path_id", side_effect=["file_id", None]):
        assert gdrive_dao.file_hash("/backup", "a.zip") == "md5zip"
        assert gdrive_dao.file_hash("/backup", "b.zip") is None
