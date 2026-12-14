import os
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src import utils
from src.exceptions.DaoException import NoInternet
from src.models.sync_parameters import CloudProvider, FolderParameter
from src.services.SyncService import SyncService


@pytest.fixture(autouse=True)
def manifest_dir(tmp_path, monkeypatch):
    # never write manifests into the project during tests
    path = tmp_path / "manifests"
    monkeypatch.setattr("src.services.SyncService.MANIFEST_DIR", str(path))
    return path


@pytest.fixture
def make_folder():
    def _create(
        name="test_sync",
        cloud_provider=CloudProvider.PROTON_DRIVE,
        sync_interval=60,
        compress=False,
        local_path="/tmp",
        remote_path="/backups",
        exclude_patterns=None,
        temp_dir=None,
        two_way=False,
    ):
        return FolderParameter(
            name=name,
            cloud_provider=cloud_provider,
            sync_interval=sync_interval,
            compress=compress,
            local_path=local_path,
            remote_path=remote_path,
            exclude_patterns=exclude_patterns or [],
            temp_dir=temp_dir,
            two_way=two_way,
        )

    return _create


def test_get_files_single_directory(make_folder, tmp_path):
    f1 = tmp_path / "file1.txt"
    f2 = tmp_path / "file2.log"
    sub = tmp_path / "sub"
    sub.mkdir()
    f3 = sub / "file3.txt"

    f1.write_text("1")
    f2.write_text("2")
    f3.write_text("3")

    folder = make_folder(local_path=str(tmp_path), exclude_patterns=[])
    service = SyncService(folder)
    files = service._get_files()

    assert len(files) == 3
    file_names = {f.name for f in files}
    assert file_names == {"file1.txt", "file2.log", "file3.txt"}


def test_get_files_with_exclude_patterns(make_folder, tmp_path):
    f1 = tmp_path / "keep.txt"
    f2 = tmp_path / "ignore.tmp"
    f3 = tmp_path / "cache.log"
    sub = tmp_path / "node_modules"
    sub.mkdir()
    f4 = sub / "package.json"

    f1.write_text("keep")
    f2.write_text("tmp")
    f3.write_text("log")
    f4.write_text("pkg")

    folder = make_folder(
        local_path=str(tmp_path),
        exclude_patterns=["*.tmp", "*.log", "node_modules/*"],
    )
    service = SyncService(folder)
    files = service._get_files()

    assert len(files) == 1
    assert files[0].name == "keep.txt"


def test_get_files_multiple_directories(make_folder, tmp_path):
    dir1 = tmp_path / "dir1"
    dir2 = tmp_path / "dir2"
    dir1.mkdir()
    dir2.mkdir()

    (dir1 / "a.txt").write_text("a")
    (dir2 / "b.txt").write_text("b")

    folder = make_folder(local_path=[str(dir1), str(dir2)])
    service = SyncService(folder)
    files = service._get_files()

    assert len(files) == 2
    assert {f.name for f in files} == {"a.txt", "b.txt"}


def test_get_files_nonexistent_directory(make_folder):
    folder = make_folder(local_path="/path/that/definitely/does/not/exist")
    service = SyncService(folder)
    files = service._get_files()
    assert files == []


def test_compress_files(make_folder, tmp_path):
    f1 = tmp_path / "hello.txt"
    f1.write_text("hello world")

    zip_dir = tmp_path / "zips"
    zip_dir.mkdir()
    folder = make_folder(local_path=str(tmp_path), compress=True, temp_dir=str(zip_dir))
    service = SyncService(folder)

    zip_path = service._compress_files([f1])
    assert os.path.exists(zip_path)
    assert zip_path.endswith(f"{folder.name}.zip")

    with zipfile.ZipFile(zip_path, "r") as zf:
        namelist = zf.namelist()
        assert "hello.txt" in namelist


def test_sync_folder_no_files_exits_early(make_folder, tmp_path):
    folder = make_folder(local_path=str(tmp_path))
    service = SyncService(folder)

    mock_dao = MagicMock()
    with patch(
        "src.services.SyncService.get_clouddao_from_cloud_enum",
        return_value=mock_dao,
    ):
        service.sync_folder()
        mock_dao.init_connection.assert_called_once()
        mock_dao.upload_files.assert_not_called()


def test_sync_folder_uncompressed(make_folder, tmp_path):
    f1 = tmp_path / "data.txt"
    f1.write_text("content")

    folder = make_folder(local_path=str(tmp_path), compress=False)
    service = SyncService(folder)

    mock_dao = MagicMock()
    with patch(
        "src.services.SyncService.get_clouddao_from_cloud_enum",
        return_value=mock_dao,
    ):
        service.sync_folder()
        mock_dao.init_connection.assert_called_once()
        mock_dao.upload_files.assert_called_once()
        args = mock_dao.upload_files.call_args[0]
        assert args[0] == folder.remote_path
        assert args[1] == [f1]
        assert args[2] == Path(folder.local_path)


def test_sync_folder_uncompressed_several_directories(make_folder, tmp_path):
    dir1 = tmp_path / "dir1"
    dir2 = tmp_path / "dir2"
    dir1.mkdir()
    dir2.mkdir()
    (dir1 / "a.txt").write_text("a")
    (dir2 / "b.txt").write_text("b")

    folder = make_folder(local_path=[str(dir1), str(dir2)], compress=False)
    mock_dao = MagicMock()
    with patch(
        "src.services.SyncService.get_clouddao_from_cloud_enum",
        return_value=mock_dao,
    ):
        SyncService(folder).sync_folder()
        # paths are kept relative to the common parent, like in the zip
        assert mock_dao.upload_files.call_args[0][2] == tmp_path


def test_sync_folder_compressed(make_folder, tmp_path):
    f1 = tmp_path / "data.txt"
    f1.write_text("content")

    folder = make_folder(local_path=str(tmp_path), compress=True)
    service = SyncService(folder)

    mock_dao = MagicMock()
    with patch(
        "src.services.SyncService.get_clouddao_from_cloud_enum",
        return_value=mock_dao,
    ):
        service.sync_folder()
        mock_dao.init_connection.assert_called_once()
        mock_dao.upload_files.assert_called_once()
        args = mock_dao.upload_files.call_args[0]
        assert args[0] == folder.remote_path
        assert len(args[1]) == 1
        assert str(args[1][0]).endswith(".zip")
        assert args[2] is None


def test_sync_folder_handles_no_internet(make_folder, tmp_path):
    f1 = tmp_path / "data.txt"
    f1.write_text("content")

    folder = make_folder(local_path=str(tmp_path))
    service = SyncService(folder)

    mock_dao = MagicMock()
    mock_dao.upload_files.side_effect = NoInternet("network down")

    with patch(
        "src.services.SyncService.get_clouddao_from_cloud_enum",
        return_value=mock_dao,
    ):
        with pytest.raises(NoInternet):
            service.sync_folder()
        mock_dao.upload_files.assert_called_once()


@pytest.mark.parametrize(
    "upload_error", [None, NoInternet("network down"), RuntimeError("boom")]
)
def test_sync_folder_removes_zip(make_folder, tmp_path, upload_error):
    src = tmp_path / "src"
    src.mkdir()
    (src / "data.txt").write_text("content")
    zip_dir = tmp_path / "zips"
    zip_dir.mkdir()

    folder = make_folder(local_path=str(src), compress=True, temp_dir=str(zip_dir))
    mock_dao = MagicMock()
    mock_dao.upload_files.side_effect = upload_error

    with patch(
        "src.services.SyncService.get_clouddao_from_cloud_enum",
        return_value=mock_dao,
    ):
        try:
            SyncService(folder).sync_folder()
        except (RuntimeError, NoInternet):
            pass

    # zip was built in temp_dir, then removed
    assert str(mock_dao.upload_files.call_args[0][1][0]).startswith(str(zip_dir))
    assert list(zip_dir.iterdir()) == []


def test_compress_files_removes_partial_zip_on_error(make_folder, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("a")
    zip_dir = tmp_path / "zips"
    zip_dir.mkdir()

    folder = make_folder(local_path=str(src), compress=True, temp_dir=str(zip_dir))
    with pytest.raises(FileNotFoundError):
        SyncService(folder)._compress_files([src / "a.txt", src / "missing.txt"])

    assert list(zip_dir.iterdir()) == []


def _sync(folder, upload_error=None):
    """Runs one sync with a mocked DAO, returns the files passed to upload_files (None if not called)."""
    mock_dao = MagicMock()
    mock_dao.upload_files.side_effect = upload_error
    with patch(
        "src.services.SyncService.get_clouddao_from_cloud_enum",
        return_value=mock_dao,
    ):
        SyncService(folder).sync_folder()
    if not mock_dao.upload_files.called:
        return None
    return mock_dao.upload_files.call_args[0][1]


def test_sync_uploads_only_changed_files(make_folder, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    a, b = src / "a.txt", src / "b.txt"
    a.write_text("a")
    b.write_text("b")
    folder = make_folder(local_path=str(src))

    assert set(_sync(folder)) == {a, b}
    assert _sync(folder) is None  # nothing changed

    b.write_text("b2")
    assert _sync(folder) == [b]

    c = src / "c.txt"
    c.write_text("c")
    a.unlink()  # a local deletion is not uploaded
    assert _sync(folder) == [c]


def test_sync_same_content_new_date_not_uploaded(make_folder, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    a = src / "a.txt"
    a.write_text("a")
    folder = make_folder(local_path=str(src))
    _sync(folder)

    os.utime(a, ns=(0, 0))
    assert _sync(folder) is None


def test_sync_failed_upload_keeps_files_pending(make_folder, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    a = src / "a.txt"
    a.write_text("a")
    folder = make_folder(local_path=str(src))

    with pytest.raises(NoInternet):
        _sync(folder, upload_error=NoInternet("network down"))
    assert _sync(folder) == [a]


def test_sync_new_target_uploads_everything(make_folder, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    a = src / "a.txt"
    a.write_text("a")
    _sync(make_folder(local_path=str(src)))

    assert _sync(make_folder(local_path=str(src), remote_path="/other")) == [a]


def test_sync_invalid_manifest_uploads_everything(make_folder, tmp_path, manifest_dir):
    src = tmp_path / "src"
    src.mkdir()
    a = src / "a.txt"
    a.write_text("a")
    folder = make_folder(local_path=str(src))
    _sync(folder)

    (manifest_dir / f"{folder.name}.json").write_text("{not json")
    assert _sync(folder) == [a]


def test_sync_compressed_skips_unchanged_and_rezips_on_delete(make_folder, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("a")
    (src / "b.txt").write_text("b")
    folder = make_folder(local_path=str(src), compress=True, temp_dir=str(tmp_path))

    assert _sync(folder) is not None
    assert _sync(folder) is None

    (src / "b.txt").unlink()
    assert _sync(folder) is not None


class FolderCloud:
    """Fake provider: the cloud is a local folder."""

    hash_algorithm = "md5"

    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(exist_ok=True)
        self.upload_error = None

    def init_connection(self, **kwargs):
        pass

    def list_files(self, remote_folder):
        return {
            f.relative_to(self.root).as_posix(): utils.calculate_md5(f)
            for f in self.root.rglob("*")
            if f.is_file()
        }

    def download_files(self, remote_folder, files, local_base_path):
        for rel in files:
            (local_base_path / rel).parent.mkdir(parents=True, exist_ok=True)
            (local_base_path / rel).write_bytes((self.root / rel).read_bytes())

    def upload_files(self, remote_folder, files, local_base_path=None):
        if self.upload_error:
            raise self.upload_error
        for file in files:
            target = self.root / (file.relative_to(local_base_path) if local_base_path else file.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(file.read_bytes())

    def delete_files(self, remote_folder, files):
        for rel in files:
            (self.root / rel).unlink()

    def file_hash(self, remote_folder, file):
        path = self.root / file
        return utils.calculate_md5(path) if path.exists() else None


@pytest.fixture
def two_way(make_folder, tmp_path):
    """Returns (local folder, fake cloud, run one sync)."""
    local = tmp_path / "local"
    local.mkdir()
    cloud = FolderCloud(tmp_path / "cloud")
    folder = make_folder(local_path=str(local), two_way=True, temp_dir=str(tmp_path))

    def run():
        with patch(
            "src.services.SyncService.get_clouddao_from_cloud_enum", return_value=cloud
        ):
            SyncService(folder).sync_folder()

    return local, cloud, run


def _tree(root: Path) -> dict:
    return {
        f.relative_to(root).as_posix(): f.read_text() for f in root.rglob("*") if f.is_file()
    }


def test_two_way_first_sync_merges_both_sides(two_way):
    local, cloud, run = two_way
    (local / "a.txt").write_text("a")
    (cloud.root / "sub").mkdir()
    (cloud.root / "sub" / "b.txt").write_text("b")
    (local / "same.txt").write_text("same")
    (cloud.root / "same.txt").write_text("same")
    (local / "d.txt").write_text("local d")
    (cloud.root / "d.txt").write_text("cloud d")

    run()

    tree = _tree(local)
    assert tree == _tree(cloud.root)
    copy = next(name for name in tree if name.startswith("d (conflict "))
    assert tree["d.txt"] == "local d" and tree[copy] == "cloud d"
    assert tree["a.txt"] == "a" and tree["sub/b.txt"] == "b"
    assert len(tree) == 5


def test_two_way_propagates_changes_and_deletions(two_way):
    local, cloud, run = two_way
    for name in ["a", "b", "c", "d"]:
        (local / f"{name}.txt").write_text(name)
    run()

    (local / "a.txt").write_text("a2")  # local change
    (cloud.root / "b.txt").write_text("b2")  # cloud change
    (local / "c.txt").unlink()  # local deletion
    (cloud.root / "d.txt").unlink()  # cloud deletion
    run()

    assert _tree(local) == {"a.txt": "a2", "b.txt": "b2"}
    assert _tree(cloud.root) == _tree(local)

    run()  # stable: nothing left to do
    assert _tree(local) == {"a.txt": "a2", "b.txt": "b2"}


def test_two_way_deleted_here_modified_there_keeps_modified(two_way):
    local, cloud, run = two_way
    (local / "a.txt").write_text("a")
    (local / "b.txt").write_text("b")
    run()

    (local / "a.txt").unlink()
    (cloud.root / "a.txt").write_text("a2")
    (cloud.root / "b.txt").unlink()
    (local / "b.txt").write_text("b2")
    run()

    assert _tree(local) == _tree(cloud.root) == {"a.txt": "a2", "b.txt": "b2"}


def test_two_way_empty_cloud_does_not_delete_local(two_way):
    local, cloud, run = two_way
    (local / "a.txt").write_text("a")
    run()

    (cloud.root / "a.txt").unlink()  # e.g. wrong remote_path
    run()

    assert _tree(local) == {"a.txt": "a"}


def test_two_way_failed_upload_is_retried(two_way):
    local, cloud, run = two_way
    (local / "a.txt").write_text("a")
    (cloud.root / "b.txt").write_text("b")
    cloud.upload_error = NoInternet("offline")
    with pytest.raises(NoInternet):
        run()

    assert _tree(local) == {"a.txt": "a", "b.txt": "b"}  # the download went through
    assert _tree(cloud.root) == {"b.txt": "b"}

    cloud.upload_error = None
    run()
    assert _tree(cloud.root) == {"a.txt": "a", "b.txt": "b"}


def test_two_way_skips_download_if_local_changed_meanwhile(two_way):
    local, cloud, run = two_way
    (local / "a.txt").write_text("a")
    run()

    (cloud.root / "a.txt").write_text("cloud")
    real_download = cloud.download_files

    def download_while_user_edits(*args):
        real_download(*args)
        (local / "a.txt").write_text("edited meanwhile")

    cloud.download_files = download_while_user_edits
    run()
    assert (local / "a.txt").read_text() == "edited meanwhile"


@pytest.fixture
def zip_machines(make_folder, tmp_path, monkeypatch):
    """Two machines sharing one cloud zip: returns (local A, local B, cloud, sync(machine))."""
    cloud = FolderCloud(tmp_path / "cloud")
    machines = {}
    for name in ["A", "B"]:
        (tmp_path / name).mkdir()
        machines[name] = make_folder(
            name="shared", local_path=str(tmp_path / name), compress=True,
            two_way=True, temp_dir=str(tmp_path),
        )

    def sync(name):
        # each machine has its own manifest folder
        monkeypatch.setattr("src.services.SyncService.MANIFEST_DIR", str(tmp_path / f"manifests_{name}"))
        with patch("src.services.SyncService.get_clouddao_from_cloud_enum", return_value=cloud):
            SyncService(machines[name]).sync_folder()

    return tmp_path / "A", tmp_path / "B", cloud, sync


def _zip_tree(cloud) -> dict:
    with zipfile.ZipFile(cloud.root / "shared.zip") as zf:
        return {n: zf.read(n).decode() for n in zf.namelist() if not n.endswith("/")}


def test_two_way_zip_merges_machines(zip_machines):
    A, B, cloud, sync = zip_machines
    (A / "a.txt").write_text("a")
    (A / "sub").mkdir()
    (A / "sub" / "b.txt").write_text("b")
    sync("A")
    assert _zip_tree(cloud) == {"a.txt": "a", "sub/b.txt": "b"}

    (B / "c.txt").write_text("c")
    sync("B")  # first sync of B: merges its file with the zip
    assert _tree(B) == {"a.txt": "a", "sub/b.txt": "b", "c.txt": "c"}
    assert _zip_tree(cloud) == _tree(B)

    (A / "a.txt").write_text("a2")
    sync("A")  # A merges c.txt and sends its change
    (B / "sub" / "b.txt").unlink()
    sync("B")
    sync("A")
    assert _tree(A) == _tree(B) == _zip_tree(cloud) == {"a.txt": "a2", "c.txt": "c"}


def test_two_way_zip_unchanged_cloud_is_not_downloaded(zip_machines):
    A, B, cloud, sync = zip_machines
    (A / "a.txt").write_text("a")
    sync("A")

    cloud.download_files = MagicMock(side_effect=AssertionError("no download expected"))
    sync("A")  # nothing changed
    (A / "a.txt").write_text("a2")
    sync("A")  # only a local change
    assert _zip_tree(cloud) == {"a.txt": "a2"}


def test_two_way_zip_conflict_keeps_both(zip_machines):
    A, B, cloud, sync = zip_machines
    (A / "c.txt").write_text("c")
    sync("A")
    sync("B")

    (A / "c.txt").write_text("by A")
    sync("A")
    (B / "c.txt").write_text("by B")
    sync("B")

    tree = _tree(B)
    copy = next(name for name in tree if name.startswith("c (conflict "))
    assert tree["c.txt"] == "by B" and tree[copy] == "by A"
    assert _zip_tree(cloud) == tree


def test_two_way_zip_postponed_if_cloud_changed_meanwhile(zip_machines):
    A, B, cloud, sync = zip_machines
    (A / "a.txt").write_text("a")
    sync("A")
    sync("B")

    (A / "a.txt").write_text("by A")
    hashes = iter([cloud.file_hash("", "shared.zip"), "changed by another machine"])
    cloud.file_hash = lambda *args: next(hashes)
    cloud.upload_files = MagicMock()
    sync("A")
    cloud.upload_files.assert_not_called()

    del cloud.file_hash, cloud.upload_files  # back to the class methods
    sync("A")  # retried on the next pass
    assert _zip_tree(cloud) == {"a.txt": "by A"}


def test_two_way_zip_empty_local_does_not_empty_cloud(zip_machines):
    A, B, cloud, sync = zip_machines
    (A / "a.txt").write_text("a")
    sync("A")

    (A / "a.txt").unlink()  # e.g. unmounted disk
    sync("A")
    assert _zip_tree(cloud) == {"a.txt": "a"}
