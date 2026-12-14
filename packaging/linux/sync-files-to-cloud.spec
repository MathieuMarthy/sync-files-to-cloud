# PyInstaller build of the Linux AppImage (packaging/linux/build-appimage.sh).
# One executable: the scheduler, and the window when run with --gui (see main.py).
import os

from PyInstaller.utils.hooks import collect_data_files

ROOT = os.path.join(SPECPATH, "..", "..")

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    datas=[
        (os.path.join(ROOT, "assets", "logo.png"), "assets"),
        (os.path.join(ROOT, "config.yaml"), "."),  # copied to the data folder on first launch
    ]
    + collect_data_files("desktop_notifier"),
    hooksconfig={
        "gi": {
            "module-versions": {"Gtk": "4.0"},
            "icons": ["Adwaita"],
            "themes": ["Adwaita"],
            "languages": ["en_US", "fr_FR"],
        }
    },
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="sync-files-to-cloud", console=True)
coll = COLLECT(exe, a.binaries, a.datas, name="sync-files-to-cloud")
