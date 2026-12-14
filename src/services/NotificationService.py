import filecmp
import functools
import logging
import os
import shutil
import sys
from pathlib import Path
from typing import Callable

from desktop_notifier import DesktopNotifier, Button, Icon

from src.models.sync_parameters import CloudProvider
from src.services.TrayService import ICON_FILE

logger = logging.getLogger("sync_files_to_cloud")

ICON_NAME = "sync-files-to-cloud"


def app_icon() -> Icon:
    """Icon of the notifications. On Linux a theme icon name: some daemons (Quickshell/Caelestia)
    look the file:// URI up as a theme name and show the "missing icon" checkerboard."""
    if sys.platform != "linux":
        return Icon(path=Path(ICON_FILE))
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    target = data_home / "icons" / "hicolor" / "256x256" / "apps" / f"{ICON_NAME}.png"
    try:
        if not target.exists() or not filecmp.cmp(ICON_FILE, target, shallow=False):  # replace an old logo
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ICON_FILE, target)
    except OSError:
        logger.warning(f"Could not install the notification icon in {target}")
        return Icon(path=Path(ICON_FILE))
    return Icon(name=ICON_NAME)


@functools.cache
def notifier() -> DesktopNotifier:
    # built on first use, not at import, so importing main does not write to the home folder
    return DesktopNotifier(app_name="Sync Files", app_icon=app_icon())


class NotificationService:

    @staticmethod
    async def send_reconnection_notification(
        cloud_provider: CloudProvider, reconnect_function: Callable = None
    ):
        try:
            await notifier().send(
                title="Reconnection Required",
                message=f"Please reconnect to {cloud_provider.value} to continue syncing files.",
                buttons=[
                    Button(
                        title="Reconnect",
                        on_pressed=reconnect_function,
                    )
                ],
            )
        except Exception:
            logger.warning(
                "Notification failed (desktop notifications unavailable — "
                "DBUS_SESSION_BUS_ADDRESS may not be set in this environment)."
            )

    @staticmethod
    async def send_error_notification(message: str):
        try:
            await notifier().send(title="Sync Error", message=message)
        except Exception:
            logger.warning(
                "Notification failed (desktop notifications unavailable — "
                "DBUS_SESSION_BUS_ADDRESS may not be set in this environment)."
            )
