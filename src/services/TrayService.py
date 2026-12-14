"""System tray icon of the scheduler, with a menu of actions.

Linux: StatusNotifierItem over D-Bus with dbus-fast (already pulled by desktop-notifier),
so the scheduler never loads GTK. Windows: pystray. No tray (server, no D-Bus session,
no tray host): the scheduler runs as before.
"""

import asyncio
import logging
import os
from typing import Callable

# (label, action): the label is read each time the menu is shown, so it can change
MenuItems = list[tuple[Callable[[], str], Callable[[], None]]]

from config import ROOT_DIR

logger = logging.getLogger("sync_files_to_cloud")

ICON_FILE = os.path.join(ROOT_DIR, "assets", "logo.png")
TITLE = "Sync files to cloud"
WATCHER = "org.kde.StatusNotifierWatcher"

_keep = []  # the bus or the pystray icon must outlive start()


def start(event_loop: asyncio.AbstractEventLoop, items: MenuItems):
    if os.name == "nt":
        _start_windows(items)
    else:
        asyncio.run_coroutine_threadsafe(_serve_linux(items), event_loop)


def stop():
    for kept in _keep:
        if hasattr(kept, "stop"):  # pystray's thread would keep the process alive
            kept.stop()


def _start_windows(items):
    try:
        import pystray
        from PIL import Image

        menu = pystray.Menu(
            *(pystray.MenuItem(lambda _item, label=label: label(), lambda action=action: action()) for label, action in items)
        )
        icon = pystray.Icon("sync-files-to-cloud", Image.open(ICON_FILE), TITLE, menu)
        icon.run_detached()
        _keep.append(icon)
    except Exception as e:
        logger.warning(f"No tray icon: {e!r}")


def argb_pixmap(rgba: bytes) -> bytes:
    """StatusNotifierItem pixmaps are ARGB32 in network byte order."""
    argb = bytearray(len(rgba))
    argb[0::4] = rgba[3::4]
    argb[1::4] = rgba[0::4]
    argb[2::4] = rgba[1::4]
    argb[3::4] = rgba[2::4]
    return bytes(argb)


async def _serve_linux(items):
    try:
        from dbus_fast import Message, PropertyAccess, Variant
        from dbus_fast.aio import MessageBus
        from dbus_fast.service import ServiceInterface, dbus_property, method, signal
        from PIL import Image

        size = 64
        rgba = Image.open(ICON_FILE).convert("RGBA").resize((size, size)).tobytes()
        pixmap = [[size, size, argb_pixmap(rgba)]]

        class Item(ServiceInterface):
            def __init__(self):
                super().__init__("org.kde.StatusNotifierItem")

            @dbus_property(access=PropertyAccess.READ)
            def Category(self) -> "s":
                return "ApplicationStatus"

            @dbus_property(access=PropertyAccess.READ)
            def Id(self) -> "s":
                return "sync-files-to-cloud"

            @dbus_property(access=PropertyAccess.READ)
            def Title(self) -> "s":
                return TITLE

            @dbus_property(access=PropertyAccess.READ)
            def Status(self) -> "s":
                return "Active"

            @dbus_property(access=PropertyAccess.READ)
            def IconName(self) -> "s":
                return ""

            @dbus_property(access=PropertyAccess.READ)
            def IconPixmap(self) -> "a(iiay)":
                return pixmap

            @dbus_property(access=PropertyAccess.READ)
            def ToolTip(self) -> "(sa(iiay)ss)":
                return ["", [], TITLE, ""]

            @dbus_property(access=PropertyAccess.READ)
            def ItemIsMenu(self) -> "b":
                return True  # the host shows the menu on click

            @dbus_property(access=PropertyAccess.READ)
            def Menu(self) -> "o":
                return "/MenuBar"

            # some hosts call these anyway: the menu holds every action
            @method()
            def Activate(self, x: "i", y: "i"):
                pass

            @method()
            def SecondaryActivate(self, x: "i", y: "i"):
                pass

            @method()
            def ContextMenu(self, x: "i", y: "i"):
                pass

            @method()
            def Scroll(self, delta: "i", orientation: "s"):
                pass

        class Menu(ServiceInterface):
            """com.canonical.dbusmenu: id 0 is the root, item i is id i + 1."""

            def __init__(self):
                super().__init__("com.canonical.dbusmenu")
                self.revision = 1

            def _layout(self):
                children = [
                    Variant("(ia{sv}av)", [i + 1, {"label": Variant("s", label())}, []])
                    for i, (label, _action) in enumerate(items)
                ]
                return [0, {"children-display": Variant("s", "submenu")}, children]

            def _click(self, item_id):
                if 0 < item_id <= len(items):
                    items[item_id - 1][1]()
                    self.revision += 1  # a label may have changed (pause / resume)
                    self.LayoutUpdated()

            @method()
            def GetLayout(self, parent_id: "i", depth: "i", names: "as") -> "u(ia{sv}av)":
                return [self.revision, self._layout()]

            @method()
            def GetGroupProperties(self, ids: "ai", names: "as") -> "a(ia{sv})":
                layout = self._layout()
                props = {0: layout[1], **{child.value[0]: child.value[1] for child in layout[2]}}
                return [[i, props[i]] for i in ids if i in props]

            @method()
            def GetProperty(self, item_id: "i", name: "s") -> "v":
                return Variant("s", "")

            @method()
            def Event(self, item_id: "i", event_id: "s", data: "v", timestamp: "u"):
                if event_id == "clicked":
                    self._click(item_id)

            @method()
            def EventGroup(self, events: "a(isvu)") -> "ai":
                for item_id, event_id, _data, _timestamp in events:
                    if event_id == "clicked":
                        self._click(item_id)
                return []

            @method()
            def AboutToShow(self, item_id: "i") -> "b":
                return False

            @method()
            def AboutToShowGroup(self, ids: "ai") -> "aiai":
                return [[], []]

            @signal()
            def LayoutUpdated(self) -> "ui":
                return [self.revision, 0]

            @dbus_property(access=PropertyAccess.READ)
            def Version(self) -> "u":
                return 3

            @dbus_property(access=PropertyAccess.READ)
            def TextDirection(self) -> "s":
                return "ltr"

            @dbus_property(access=PropertyAccess.READ)
            def Status(self) -> "s":
                return "normal"

            @dbus_property(access=PropertyAccess.READ)
            def IconThemePath(self) -> "as":
                return []

        bus = await MessageBus().connect()
        _keep.append(bus)
        bus.export("/StatusNotifierItem", Item())
        bus.export("/MenuBar", Menu())
        name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        await bus.request_name(name)

        async def register():
            reply = await bus.call(
                Message(
                    destination=WATCHER,
                    path="/StatusNotifierWatcher",
                    interface=WATCHER,
                    member="RegisterStatusNotifierItem",
                    signature="s",
                    body=[name],
                )
            )
            if reply.error_name:
                logger.info(f"No tray host yet ({reply.error_name}), waiting for one")

        # the tray host can start after us (login) or restart: register again each time it appears
        def on_message(message):
            if message.member == "NameOwnerChanged" and message.body[0] == WATCHER and message.body[2]:
                asyncio.ensure_future(register())

        bus.add_message_handler(on_message)
        await bus.call(
            Message(
                destination="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus",
                member="AddMatch",
                signature="s",
                body=[f"type='signal',member='NameOwnerChanged',arg0='{WATCHER}'"],
            )
        )
        await register()
    except Exception as e:
        logger.warning(f"No tray icon: {e!r}")
