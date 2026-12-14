"""Files shared by the scheduler and the window: they run in two processes."""

import json
import os
import threading
from datetime import datetime

from src import utils

STATE_FILE = utils.path("state.json")  # {folder name: {status, last_sync, error}}, written by the scheduler
SYNC_NOW_DIR = utils.path("sync_now")  # one empty file per folder to sync now, written by the window
LOCK_FILE = utils.path("scheduler.lock")
PAUSE_FILE = utils.path("paused")  # exists while syncing is paused, set by the tray menu or the window
QUIT_FILE = utils.path("quit")  # written by the window to stop the scheduler

_state_lock = threading.Lock()  # syncs also run from the notification thread


def read_state() -> dict:
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def set_folder_state(name: str, status: str, error: str | None = None):
    """status: "running", "ok" or "error"; last_sync is when the last sync ended."""
    with _state_lock:
        state = read_state()
        entry = state.get(name, {})
        entry.update(status=status, error=error)
        if status != "running":
            entry["last_sync"] = datetime.now().isoformat(timespec="seconds")
        state[name] = entry
        tmp_path = STATE_FILE + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp_path, STATE_FILE)  # the window never reads a half-written file


def request_sync(name: str):
    os.makedirs(SYNC_NOW_DIR, exist_ok=True)
    open(os.path.join(SYNC_NOW_DIR, name), "w").close()


def pop_sync_requests() -> list[str]:
    try:
        names = os.listdir(SYNC_NOW_DIR)
    except FileNotFoundError:
        return []
    for name in names:
        os.remove(os.path.join(SYNC_NOW_DIR, name))
    return names


def is_paused() -> bool:
    return os.path.exists(PAUSE_FILE)


def set_paused(paused: bool):
    if paused:
        open(PAUSE_FILE, "w").close()
    else:
        _remove(PAUSE_FILE)


def request_quit():
    open(QUIT_FILE, "w").close()


def pop_quit_request() -> bool:
    return _remove(QUIT_FILE)


def _remove(path: str) -> bool:
    try:
        os.remove(path)
        return True
    except FileNotFoundError:
        return False


def acquire_scheduler_lock():
    """Returns the open lock file (keep it until exit), None if another scheduler holds it.

    The OS releases the lock when the process dies, even after a crash.
    """
    lock_file = open(LOCK_FILE, "a")
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock_file.close()
        return None
    return lock_file


def scheduler_running() -> bool:
    """Probes the scheduler lock and releases it at once."""
    # shortcut: a scheduler starting during the probe (microseconds) exits, write a pid in the lock if it happens
    lock_file = acquire_scheduler_lock()
    if lock_file is None:
        return True
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
    lock_file.close()
    return False
