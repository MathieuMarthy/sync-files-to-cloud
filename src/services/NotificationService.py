import logging
from typing import Callable

from desktop_notifier import DesktopNotifier, Button

from src.models.sync_parameters import CloudProvider

logger = logging.getLogger("sync_files_to_cloud")


class NotificationService:
    notifier = DesktopNotifier(app_name="Sync Files")

    @staticmethod
    async def send_reconnection_notification(
        cloud_provider: CloudProvider, reconnect_function: Callable = None
    ):
        try:
            await NotificationService.notifier.send(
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
            await NotificationService.notifier.send(title="Sync Error", message=message)
        except Exception:
            logger.warning(
                "Notification failed (desktop notifications unavailable — "
                "DBUS_SESSION_BUS_ADDRESS may not be set in this environment)."
            )
