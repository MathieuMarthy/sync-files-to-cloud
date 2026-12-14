from pathlib import Path

from src.services import NotificationService as ns


def test_linux_installs_logo_and_sends_icon_name(tmp_path, monkeypatch):
    monkeypatch.setattr(ns.sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))

    icon = ns.app_icon()

    assert icon.name == "sync-files-to-cloud"
    target = tmp_path / "icons/hicolor/256x256/apps/sync-files-to-cloud.png"
    assert target.read_bytes() == Path(ns.ICON_FILE).read_bytes()


def test_linux_replaces_an_outdated_logo(tmp_path, monkeypatch):
    monkeypatch.setattr(ns.sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    target = tmp_path / "icons/hicolor/256x256/apps/sync-files-to-cloud.png"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old logo")

    ns.app_icon()

    assert target.read_bytes() == Path(ns.ICON_FILE).read_bytes()


def test_other_systems_send_logo_path(monkeypatch):
    monkeypatch.setattr(ns.sys, "platform", "win32")

    assert ns.app_icon().path == Path(ns.ICON_FILE)
