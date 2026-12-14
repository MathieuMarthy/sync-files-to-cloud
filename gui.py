"""Window of sync-files-to-cloud: folder states, sync now, folder editing and logs.

It never syncs by itself: it talks to the scheduler (main.py) through config.yaml,
state.json and sync_now/, so closing it stops nothing.
"""

import os
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from config import FoldersConfig, ProjectConfig  # noqa: E402
from src import utils  # noqa: E402
from src.dao import gitCloudDAO  # noqa: E402
from src.exceptions.ConfigException import ConfigException  # noqa: E402
from src.exceptions.DaoException import DaoException  # noqa: E402
from src.models.sync_parameters import CloudProvider, FolderParameter  # noqa: E402
from src.services import ConfigService, StateService  # noqa: E402

PROVIDERS = [p.value for p in CloudProvider]
LOG_TAIL_BYTES = 200_000


def _join(value) -> str:
    return "; ".join(value) if isinstance(value, list) else (value or "")


def _split(text: str) -> list[str]:
    return [part.strip() for part in text.split(";") if part.strip()]


def _describe(state: dict | None) -> str:
    if not state:
        return "Never synced"
    if state["status"] == "running":
        return "Syncing…"
    when = state.get("last_sync", "").replace("T", " ")[:16]
    if state["status"] == "error":
        return f"Error ({when}): {state.get('error')}"
    return f"Up to date · {when}"


def _describe_folder(folder: FolderParameter, state: dict | None) -> str:
    return f"Paused · {_describe(state)}" if folder.paused else _describe(state)


def _icon_button(icon: str, tooltip: str, on_click) -> Gtk.Button:
    button = Gtk.Button(icon_name=icon, tooltip_text=tooltip, valign=Gtk.Align.CENTER)
    button.add_css_class("flat")
    button.connect("clicked", lambda _button: on_click())
    return button


class FolderDialog(Adw.Dialog):
    def __init__(self, folder: FolderParameter | None, on_saved):
        super().__init__(title="Edit folder" if folder else "Add folder", content_width=520, content_height=640)
        self.old_name = folder.name if folder else None
        self.paused = bool(folder and folder.paused)
        self.on_saved = on_saved

        self.name = Adw.EntryRow(title="Name", text=folder.name if folder else "")
        self.provider = Adw.ComboRow(title="Cloud provider", model=Gtk.StringList.new(PROVIDERS))
        if folder:
            self.provider.set_selected(PROVIDERS.index(folder.cloud_provider.value))
        self.local_path = Adw.EntryRow(
            title="Local folders (separated by ;)", text=_join(folder.local_path if folder else None)
        )
        self.local_path.add_suffix(_icon_button("folder-open-symbolic", "Add a folder", self._browse))
        self.remote_path = Adw.EntryRow(title="Cloud folder", text=folder.remote_path if folder else "")
        self.interval = Adw.SpinRow.new_with_range(1, 10080, 1)
        self.interval.set_title("Sync interval (minutes)")
        self.interval.set_value(folder.sync_interval if folder else 60)
        self.compress = Adw.SwitchRow(title="Compress into a zip", active=bool(folder and folder.compress))
        self.two_way = Adw.SwitchRow(
            title="Two-way sync",
            subtitle="Also apply the cloud's changes locally (one local folder, same name on every machine)",
            active=bool(folder and folder.two_way),
        )
        self.exclude = Adw.EntryRow(
            title="Excluded patterns (separated by ;)", text=_join(folder.exclude_patterns if folder else None)
        )
        self.repository_url = Adw.EntryRow(
            title="Git repository URL", text=(folder.repository_url or "") if folder else ""
        )
        self.saved_token = ""
        if folder and folder.repository_url:
            try:
                self.saved_token = gitCloudDAO.token_for(folder.repository_url, gitCloudDAO.read_credentials())
            except DaoException:  # unreadable credentials file: the token can be typed again
                pass
        self.token = Adw.PasswordEntryRow(title="Access token (kept in credentials/, not config.yaml)")
        self.token.set_text(self.saved_token)
        self.test_button = Gtk.Button(label="Test", valign=Gtk.Align.CENTER)
        self.test_button.connect("clicked", lambda _button: self._test_connection())
        self.test_row = Adw.ActionRow(title="Test connection", use_markup=False)
        self.test_row.add_suffix(self.test_button)
        self.branch = Adw.EntryRow(title="Git branch", text=(folder.branch or "") if folder else "main")
        keep = folder.keep_versions if folder else None
        self.keep_versions = Adw.EntryRow(
            title="Old versions kept in the trash (empty = all)", text="" if keep is None else str(keep)
        )
        self.temp_dir = Adw.EntryRow(
            title="Folder where zips are built (empty = system temp)",
            text=(folder.temp_dir or "") if folder else "",
        )

        group = Adw.PreferencesGroup()
        for row in (
            self.name, self.provider, self.local_path, self.remote_path, self.interval, self.compress,
            self.two_way, self.exclude, self.repository_url, self.token, self.test_row,
            self.branch, self.keep_versions, self.temp_dir,
        ):
            group.add(row)
        page = Adw.PreferencesPage()
        page.add(group)

        self.provider.connect("notify::selected", lambda *_: self._show_provider_rows())
        self.repository_url.connect("changed", lambda *_: self._show_provider_rows())
        self._show_provider_rows()

        save = Gtk.Button(label="Save")
        save.add_css_class("suggested-action")
        save.connect("clicked", lambda _button: self._save())
        header = Adw.HeaderBar()
        header.pack_end(save)
        self.error = Adw.Banner(use_markup=False)
        view = Adw.ToolbarView(content=page)
        view.add_top_bar(header)
        view.add_top_bar(self.error)
        self.set_child(view)

    def _provider(self) -> str:
        return PROVIDERS[self.provider.get_selected()]

    def _show_provider_rows(self):
        is_git = self._provider() == CloudProvider.GIT.value
        self.repository_url.set_visible(is_git)
        self.branch.set_visible(is_git)
        self.test_row.set_visible(is_git)
        self.token.set_visible(is_git and gitCloudDAO.is_https(self.repository_url.get_text().strip()))
        self.keep_versions.set_visible(self._provider() == CloudProvider.PROTON_DRIVE.value)

    def _browse(self):
        def on_done(dialog, result):
            try:
                chosen = dialog.select_folder_finish(result)
            except GLib.Error:  # cancelled
                return
            paths = _split(self.local_path.get_text()) + [chosen.get_path()]
            self.local_path.set_text("; ".join(paths))

        Gtk.FileDialog().select_folder(self.get_root(), None, on_done)

    def _test_connection(self):
        url = self.repository_url.get_text().strip()
        token = self.token.get_text().strip() if gitCloudDAO.is_https(url) else ""
        self.test_button.set_sensitive(False)
        self.test_row.set_subtitle("Testing…")

        def show(error):
            self.test_row.set_subtitle(f"Failed: {error}" if error else "OK")
            self.test_button.set_sensitive(True)

        # git ls-remote can take seconds: keep the window responsive
        threading.Thread(
            target=lambda: GLib.idle_add(show, gitCloudDAO.check_connection(url, token)), daemon=True
        ).start()

    def _fail(self, message: str):
        self.error.set_title(message)
        self.error.set_revealed(True)

    def _save(self):
        paths = _split(self.local_path.get_text())
        if not paths:
            return self._fail("Choose at least one local folder")
        entry = {
            "name": self.name.get_text().strip(),
            "cloud_provider": self._provider(),
            "sync_interval": int(self.interval.get_value()),
            "compress": self.compress.get_active(),
            "local_path": paths[0] if len(paths) == 1 else paths,
            "remote_path": self.remote_path.get_text().strip(),
            "exclude_patterns": _split(self.exclude.get_text()),
        }
        if self.two_way.get_active():
            entry["two_way"] = True
        if self.paused:
            entry["paused"] = True
        if self._provider() == CloudProvider.GIT.value:
            entry["repository_url"] = self.repository_url.get_text().strip()
            entry["branch"] = self.branch.get_text().strip() or "main"
            token = self.token.get_text().strip()
            if gitCloudDAO.is_https(entry["repository_url"]) and token and token != self.saved_token:
                try:
                    gitCloudDAO.save_token(entry["repository_url"], token)
                except (DaoException, OSError) as e:
                    return self._fail(f"Could not save the token: {e}")
        keep = self.keep_versions.get_text().strip()
        if self._provider() == CloudProvider.PROTON_DRIVE.value and keep:
            if not keep.isdigit():
                return self._fail("Old versions kept must be a number")
            entry["keep_versions"] = int(keep)
        if self.temp_dir.get_text().strip():
            entry["temp_dir"] = self.temp_dir.get_text().strip()

        try:
            ConfigService.save_folder(self.old_name, entry)
        except (ConfigException, OSError) as e:
            return self._fail(str(e))
        self.close()
        self.on_saved()


class Window(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(application=app, title="Sync files to cloud", default_width=680, default_height=560)
        self.log_file = utils.path(ProjectConfig().log_file)
        self.config_mtime = None
        self.log_size = None
        self.group = None
        self.rows: dict[str, tuple[FolderParameter, Adw.ActionRow]] = {}

        self.page = Adw.PreferencesPage()
        self.log_view = Gtk.TextView(
            editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR
        )
        buffer = self.log_view.get_buffer()
        self.log_end = buffer.create_mark(None, buffer.get_end_iter(), False)
        stack = Adw.ViewStack()
        stack.add_titled_with_icon(self.page, "folders", "Folders", "folder-symbolic")
        stack.add_titled_with_icon(
            Gtk.ScrolledWindow(child=self.log_view, vexpand=True), "logs", "Logs", "text-x-generic-symbolic"
        )

        header = Adw.HeaderBar(
            title_widget=Adw.ViewSwitcher(stack=stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        )
        header.pack_start(_icon_button("list-add-symbolic", "Add a folder", self._add))
        header.pack_start(
            Gtk.ToggleButton(icon_name="media-playback-pause-symbolic", tooltip_text="Pause all syncing",
                             action_name="win.paused", css_classes=["flat"])
        )
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", tooltip_text="Menu", menu_model=self._menu()))
        self.banner = Adw.Banner(title="The scheduler is not running: start main.py to sync")
        view = Adw.ToolbarView(content=stack)
        view.add_top_bar(header)
        view.add_top_bar(self.banner)
        self.toasts = Adw.ToastOverlay(child=view)
        self.set_content(self.toasts)

        self.refresh()
        GLib.timeout_add_seconds(2, self.refresh)

    def _menu(self) -> Gio.Menu:
        """The tray menu, for when there is no tray icon; actions go to the scheduler through files."""
        self.pause_action = Gio.SimpleAction.new_stateful("paused", None, GLib.Variant.new_boolean(StateService.is_paused()))
        self.pause_action.connect("change-state", self._set_paused)
        tray = Gio.SimpleAction.new_stateful("tray", None, GLib.Variant.new_boolean(ProjectConfig().tray))
        tray.connect("change-state", self._set_tray)
        sync_all = Gio.SimpleAction.new("sync-all", None)
        sync_all.connect("activate", lambda *_: self._sync_all())
        self.stop_action = Gio.SimpleAction.new("stop", None)
        self.stop_action.connect("activate", lambda *_: self._stop())
        for action in (self.pause_action, tray, sync_all, self.stop_action):
            self.add_action(action)

        menu = Gio.Menu()
        scheduler = Gio.Menu()
        scheduler.append("Sync all now", "win.sync-all")
        scheduler.append("Stop the scheduler", "win.stop")
        menu.append_section(None, scheduler)
        menu.append("Icon in the system tray", "win.tray")
        return menu

    def _set_paused(self, action: Gio.SimpleAction, value: GLib.Variant):
        StateService.set_paused(value.get_boolean())
        action.set_state(value)

    def _set_tray(self, action: Gio.SimpleAction, value: GLib.Variant):
        try:
            ConfigService.set_tray(value.get_boolean())
        except OSError as e:
            return self.toasts.add_toast(Adw.Toast(title=str(e), use_markup=False))
        action.set_state(value)
        self.toasts.add_toast(Adw.Toast(title="Applies at the next start of the scheduler"))

    def _sync_all(self):
        for name, (folder, _row) in self.rows.items():
            if not folder.paused:
                StateService.request_sync(name)
        self.toasts.add_toast(Adw.Toast(title="Sync of all folders requested"))

    def _stop(self):
        StateService.request_quit()
        self.toasts.add_toast(Adw.Toast(title="Scheduler stopping, launch the app again to restart it"))

    def _add(self):
        FolderDialog(None, self._reload).present(self)

    def _reload(self):
        self.config_mtime = None
        self.refresh()

    def refresh(self) -> bool:
        try:
            mtime = os.path.getmtime(ConfigService.CONFIG_FILE)
        except OSError:  # an editor is replacing it
            mtime = self.config_mtime
        if mtime != self.config_mtime:
            self.config_mtime = mtime
            self._build_folders()

        state = StateService.read_state()
        for name, (folder, row) in self.rows.items():
            row.set_subtitle(_describe_folder(folder, state.get(name)))
        running = StateService.scheduler_running()
        self.banner.set_revealed(not running)
        # pause and stop only reach a running scheduler (it clears both when it starts)
        self.pause_action.set_enabled(running)
        self.stop_action.set_enabled(running)
        self.pause_action.set_state(GLib.Variant.new_boolean(StateService.is_paused()))  # also changed from the tray
        self._load_logs()
        return GLib.SOURCE_CONTINUE

    def _build_folders(self):
        if self.group:
            self.page.remove(self.group)
        self.group = Adw.PreferencesGroup(title="Folders")
        self.page.add(self.group)
        self.rows = {}
        try:
            folders = FoldersConfig().folders_parameters
        except Exception as e:  # hand-edited config.yaml: show why, keep the window alive
            self.group.add(Adw.ActionRow(title="config.yaml is invalid", subtitle=str(e), use_markup=False))
            return
        if not folders:
            add = Gtk.Button(label="Add a folder", halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
            add.connect("clicked", lambda _b: self._add())
            self.group.add(Adw.StatusPage(icon_name="folder-symbolic", title="No folders yet", child=add))
            return
        for folder in folders:
            row = Adw.ActionRow(title=folder.name, use_markup=False)
            row.add_suffix(
                _icon_button("media-playback-start-symbolic", "Resume", lambda f=folder: self._set_folder_paused(f, False))
                if folder.paused
                else _icon_button("media-playback-pause-symbolic", "Pause", lambda f=folder: self._set_folder_paused(f, True))
            )
            row.add_suffix(_icon_button("view-refresh-symbolic", "Sync now", lambda f=folder: self._sync_now(f)))
            row.add_suffix(
                _icon_button("document-edit-symbolic", "Edit", lambda f=folder: FolderDialog(f, self._reload).present(self))
            )
            row.add_suffix(_icon_button("user-trash-symbolic", "Delete", lambda f=folder: self._delete(f)))
            self.group.add(row)
            self.rows[folder.name] = (folder, row)

    def _set_folder_paused(self, folder: FolderParameter, paused: bool):
        try:
            ConfigService.set_folder_paused(folder.name, paused)
        except (ConfigException, OSError) as e:
            self.toasts.add_toast(Adw.Toast(title=str(e), use_markup=False))
        self._reload()

    def _sync_now(self, folder: FolderParameter):
        StateService.request_sync(folder.name)
        message = f"Sync of '{folder.name}' requested"
        if not StateService.scheduler_running():
            message += ", it starts with the scheduler"
        self.toasts.add_toast(Adw.Toast(title=message, use_markup=False))

    def _delete(self, folder: FolderParameter):
        dialog = Adw.AlertDialog(
            heading=f"Delete “{folder.name}”?",
            body="It is removed from config.yaml. Files stay where they are, locally and in the cloud.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(_dialog, response):
            if response != "delete":
                return
            try:
                ConfigService.delete_folder(folder.name)
            except (ConfigException, OSError) as e:
                self.toasts.add_toast(Adw.Toast(title=str(e), use_markup=False))
            self._reload()

        dialog.connect("response", on_response)
        dialog.present(self)

    def _load_logs(self):
        try:
            size = os.path.getsize(self.log_file)
        except OSError:
            size = 0
        if size == self.log_size:
            return
        self.log_size = size
        if size == 0:
            text = "No logs yet."
        else:
            with open(self.log_file, "rb") as f:
                f.seek(max(0, size - LOG_TAIL_BYTES))
                text = f.read().decode("utf-8", "replace")
        buffer = self.log_view.get_buffer()
        buffer.set_text(text)
        buffer.move_mark(self.log_end, buffer.get_end_iter())
        # scroll once the new text is laid out
        GLib.idle_add(lambda: self.log_view.scroll_to_mark(self.log_end, 0, False, 0, 0))


def main():
    app = Adw.Application(application_id="io.github.mathieumarthy.SyncFilesToCloud")
    app.connect("activate", lambda app: (app.get_active_window() or Window(app)).present())
    app.run()


if __name__ == "__main__":
    main()
