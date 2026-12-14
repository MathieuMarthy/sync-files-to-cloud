from types import SimpleNamespace

import pytest
import schedule

import main
from src.models.sync_parameters import CloudProvider, FolderParameter
from src.services import StateService


@pytest.fixture(autouse=True)
def state_files(tmp_path, monkeypatch):
    # never write state files into the project during tests
    monkeypatch.setattr(StateService, "STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.setattr(StateService, "SYNC_NOW_DIR", str(tmp_path / "sync_now"))
    monkeypatch.setattr(StateService, "LOCK_FILE", str(tmp_path / "scheduler.lock"))
    monkeypatch.setattr(StateService, "PAUSE_FILE", str(tmp_path / "paused"))
    monkeypatch.setattr(StateService, "QUIT_FILE", str(tmp_path / "quit"))
    yield
    schedule.clear()


def _folder(name="a", interval=60):
    return FolderParameter(
        name=name,
        cloud_provider=CloudProvider.PROTON_DRIVE,
        sync_interval=interval,
        compress=False,
        local_path="/tmp",
        remote_path="/backups",
        exclude_patterns=[],
    )


def test_folder_state():
    assert StateService.read_state() == {}

    StateService.set_folder_state("a", "running")
    assert StateService.read_state() == {"a": {"status": "running", "error": None}}

    StateService.set_folder_state("a", "error", "boom")
    StateService.set_folder_state("b", "ok")
    state = StateService.read_state()
    assert state["a"]["status"] == "error" and state["a"]["error"] == "boom"
    assert "last_sync" in state["a"]

    StateService.set_folder_state("a", "running")  # keeps the last finished sync
    assert StateService.read_state()["a"]["last_sync"] == state["a"]["last_sync"]
    assert StateService.read_state()["b"]["status"] == "ok"


def test_sync_requests():
    assert StateService.pop_sync_requests() == []
    StateService.request_sync("a")
    StateService.request_sync("b")
    StateService.request_sync("a")
    assert sorted(StateService.pop_sync_requests()) == ["a", "b"]
    assert StateService.pop_sync_requests() == []


def test_pause_and_quit_commands():
    assert not StateService.is_paused()
    StateService.set_paused(True)
    assert StateService.is_paused()
    StateService.set_paused(False)
    StateService.set_paused(False)  # already resumed: no error
    assert not StateService.is_paused()

    assert not StateService.pop_quit_request()
    StateService.request_quit()
    assert StateService.pop_quit_request()
    assert not StateService.pop_quit_request()


def test_scheduler_lock_is_exclusive():
    lock = StateService.acquire_scheduler_lock()
    assert lock is not None
    assert StateService.acquire_scheduler_lock() is None
    lock.close()
    assert StateService.acquire_scheduler_lock() is not None


def test_apply_config_keeps_unchanged_jobs(monkeypatch):
    synced = []
    folders = [_folder("a"), _folder("b")]
    monkeypatch.setattr(main, "start_sync_folder", lambda folder: synced.append(folder.name))
    monkeypatch.setattr(main, "FoldersConfig", lambda: SimpleNamespace(folders_parameters=folders))

    jobs = main.apply_config([])
    assert synced == ["a", "b"]
    job_a = jobs[0][1]

    # b changed, c added, a untouched
    folders[:] = [_folder("a"), _folder("b", interval=5), _folder("c")]
    synced.clear()
    jobs = main.apply_config(jobs)
    assert synced == ["b", "c"]
    assert jobs[0][1] is job_a
    assert len(schedule.get_jobs()) == 3

    # b removed
    folders[:] = [_folder("a"), _folder("c")]
    synced.clear()
    jobs = main.apply_config(jobs)
    assert synced == []
    assert [f.name for f, _ in jobs] == ["a", "c"]
    assert len(schedule.get_jobs()) == 2


def test_scheduler_running_probes_without_keeping_the_lock():
    assert not StateService.scheduler_running()
    lock = StateService.acquire_scheduler_lock()
    assert lock is not None  # the probe released it
    assert StateService.scheduler_running()
    lock.close()
