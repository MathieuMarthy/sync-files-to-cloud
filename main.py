import asyncio
import logging
import os
import subprocess
import sys
import threading
from time import sleep
import traceback

import schedule

from config import ROOT_DIR, ProjectConfig, FoldersConfig
from src import utils
from src.dao.get_clouddao_from_cloud_enum import get_clouddao_from_cloud_enum
from src.exceptions.DaoException import AuthentificationRequiredException, NoInternet
from src.models.sync_parameters import FolderParameter
from src.services import StateService, TrayService
from src.services.NotificationService import NotificationService
from src.services.SyncService import SyncService

CONFIG_FILE = utils.path("config.yaml")

if getattr(sys, "frozen", False) and sys.platform == "linux":
    # PyInstaller points LD_LIBRARY_PATH at its bundled libs: the host programs we start
    # (git, rclone, proton-drive, the browser for a login) must get the original value back
    original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if original is None:
        os.environ.pop("LD_LIBRARY_PATH", None)
    else:
        os.environ["LD_LIBRARY_PATH"] = original

projectConfig = ProjectConfig()

logger = logging.getLogger("sync_files_to_cloud")
logger.setLevel(projectConfig.log_level)

file_handler = logging.FileHandler(utils.path(projectConfig.log_file))
file_handler.setLevel(projectConfig.log_level)
file_handler.setFormatter(
    logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
)
logger.addHandler(file_handler)

# Global event loop for async operations
event_loop = None


def start_event_loop(loop):
    """Start the event loop in a separate thread."""
    asyncio.set_event_loop(loop)
    loop.run_forever()


def start_sync_folder(folder: FolderParameter, is_second_attempt: bool = False):
    sync_service = SyncService(folder)
    StateService.set_folder_state(folder.name, "running")

    try:
        sync_service.sync_folder()
        StateService.set_folder_state(folder.name, "ok")
    except NoInternet:
        StateService.set_folder_state(folder.name, "error", "No internet connection")
    except AuthentificationRequiredException:
        StateService.set_folder_state(folder.name, "error", "Reconnection required")
        if is_second_attempt:
            logger.error(
                f"Reconnection attempt failed for folder: {folder.name}. Check credentials."
            )
        else:
            logger.info(
                f"Failed to connect to cloud provider for folder: {folder.name}, send a notification to reconnect"
            )

            # Use asyncio.run_coroutine_threadsafe to run the async notification
            asyncio.run_coroutine_threadsafe(
                NotificationService.send_reconnection_notification(
                    folder.cloud_provider, lambda: reconnect_and_sync(folder)
                ),
                event_loop,
            )
    except Exception as e:
        StateService.set_folder_state(folder.name, "error", str(e) or type(e).__name__)
        logger.error(
            f"An unexpected error occurred during sync for folder: {folder.name}. Error: {traceback.format_exc()}"
        )
        asyncio.run_coroutine_threadsafe(
            NotificationService.send_error_notification(
                f"Error syncing folder '{folder.name}'. Check logs for details."
            ),
            event_loop,
        )


def reconnect_and_sync(folder: FolderParameter):
    dao = get_clouddao_from_cloud_enum(folder.cloud_provider)
    dao.init_connection(can_open_connection_page=True, folder=folder)

    start_sync_folder(folder, is_second_attempt=True)


def open_window():
    # the window is its own process: GTK stays out of the scheduler's memory
    if getattr(sys, "frozen", False):  # PyInstaller build: one executable, see the end of this file
        subprocess.Popen([sys.executable, "--gui"])
    else:
        subprocess.Popen([sys.executable, os.path.join(ROOT_DIR, "gui.py")], cwd=ROOT_DIR)


def apply_config(jobs: list) -> list:
    """Schedules the folders of config.yaml; jobs = [(folder, job)] already scheduled.

    Unchanged folders keep their job and timer, removed or changed ones are cancelled,
    new or changed ones are synced now then scheduled. Paused folders get no job (None).
    """
    folders = FoldersConfig().folders_parameters
    kept = []
    for folder, job in jobs:
        if folder in folders:
            kept.append((folder, job))
        elif job:
            schedule.cancel_job(job)
    for folder in folders:
        if all(folder != f for f, _ in kept):
            job = None
            if not folder.paused:
                start_sync_folder(folder)
                job = schedule.every(folder.sync_interval).minutes.do(
                    start_sync_folder, folder=folder
                )
            kept.append((folder, job))
    return kept


def main():
    global event_loop

    lock = StateService.acquire_scheduler_lock()
    if lock is None:
        # a second launch only opens the window (done before main()): not an error
        logger.info("A scheduler is already running on this config.yaml, exiting.")
        return

    # Create and start the event loop in a separate thread
    event_loop = asyncio.new_event_loop()
    loop_thread = threading.Thread(
        target=start_event_loop, args=(event_loop,), daemon=True
    )
    loop_thread.start()

    jobs = []
    quitting = threading.Event()
    # leftovers of a previous run: a pause does not outlive the scheduler, a quit asked while none ran is moot
    StateService.set_paused(False)
    StateService.pop_quit_request()
    paused = False

    def sync_all():
        for folder, _ in jobs:
            if not folder.paused:
                StateService.request_sync(folder.name)

    if projectConfig.tray:
        # menu actions run in the event loop thread: they only set flags or write requests
        TrayService.start(
            event_loop,
            [
                (lambda: "Open window", open_window),
                (
                    lambda: "Resume syncing" if StateService.is_paused() else "Pause syncing",
                    lambda: StateService.set_paused(not StateService.is_paused()),
                ),
                (lambda: "Sync all now", sync_all),
                (lambda: "Quit", quitting.set),
            ],
        )

    config_mtime = os.path.getmtime(CONFIG_FILE)
    jobs = apply_config([])

    try:
        while not quitting.is_set() and not StateService.pop_quit_request():
            if StateService.is_paused() != paused:
                paused = not paused
                logger.info("Syncing paused" if paused else "Syncing resumed")
            # paused: no timer and no reload (it would sync new folders), resuming catches up;
            # an explicit sync request (window, "Sync all now") still runs
            if not paused:
                schedule.run_pending()

                # config.yaml edited (by hand or by the window): reload it
                try:
                    mtime = os.path.getmtime(CONFIG_FILE)
                except FileNotFoundError:  # an editor is replacing it
                    mtime = config_mtime
                if mtime != config_mtime:
                    config_mtime = mtime
                    try:
                        jobs = apply_config(jobs)
                        logger.info("config.yaml reloaded")
                    except Exception:
                        logger.error(
                            f"Invalid config.yaml, previous config kept: {traceback.format_exc()}"
                        )

            for name in StateService.pop_sync_requests():
                folder = next((f for f, _ in jobs if f.name == name), None)
                if folder is None:
                    logger.warning(f"Sync requested for unknown folder: '{name}'")
                else:
                    start_sync_folder(folder)

            sleep(1)
    except KeyboardInterrupt:
        pass
    logger.info("Shutting down...")
    TrayService.stop()
    event_loop.call_soon_threadsafe(event_loop.stop)

if __name__ == "__main__":
    if "--gui" in sys.argv:  # the packaged app has no gui.py to run, it runs itself with --gui
        import gui

        gui.main()
    elif StateService.scheduler_running():
        # only the window to show: run it here, a child would lose the AppImage mount when we exit
        if "--minimized" not in sys.argv:
            import gui

            gui.main()
    else:
        if "--minimized" not in sys.argv:  # --minimized: autostart, scheduler only
            open_window()
        main()
