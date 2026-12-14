<p align="center">
  <img src="assets/banner.png" alt="Sync Files to Cloud" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.8+-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.8+">
  <img src="https://img.shields.io/badge/Google_Drive-Supported-34A853?style=for-the-badge&logo=googledrive&logoColor=white" alt="Google Drive">
  <img src="https://img.shields.io/badge/Proton_Drive-Supported-6D4AFF?style=for-the-badge&logo=protondrive&logoColor=white" alt="Proton Drive">
  <img src="https://img.shields.io/badge/Git-Supported-F05032?style=for-the-badge&logo=git&logoColor=white" alt="Git">
</p>

<p align="center">
  <em>A Python-based application that automatically synchronizes local folders to cloud storage providers on a scheduled basis.</em>
</p>

---

## Features

- **Automatic Synchronization**: Schedule periodic uploads of local folders to cloud storage
- **Multiple Folders**: Configure multiple folders with different sync intervals and settings
- **File Compression**: Optionally compress files before uploading to save storage space
- **Exclude Patterns**: Define patterns to exclude specific files or folders from sync
- **Desktop Notifications**: Get notified when reconnection to cloud provider is needed
- **Logging**: Comprehensive logging system to track all sync operations

## Supported Cloud Providers

| Provider     | Status         | Documentation                                           |
|--------------|----------------|---------------------------------------------------------|
| Google Drive | ✅ Available   | [Setup Guide](documentation/connect-to-google-drive.md) |
| Git          | ✅ Available   | [Setup Guide](documentation/connect-to-git.md)          |
| Proton Drive | ✅ Available   | [Setup Guide](documentation/connect-to-proton-drive.md) |
| OneDrive     | 🔜 Coming Soon | -                                                       |
| Dropbox      | 🔜 Coming Soon | -                                                       |

## Installation

### Linux AppImage

Download `Sync_files_to_cloud-x86_64.AppImage` from the releases (added by the `AppImage` workflow to each published release, or built by hand from the Actions tab), make it executable and run it. GTK and Python are inside; it needs glibc 2.39 or newer (Ubuntu 24.04, Debian 13, Fedora 40 and later). `git`, `rclone` or `proton-drive` still come from the system.

The AppImage is read-only, so `config.yaml`, `credentials/`, the logs and the state live in `~/.config/sync-files-to-cloud/` (or in `$SYNC_FILES_TO_CLOUD_DIR`). The first launch creates an empty `config.yaml` there: add folders from the window, or by hand. Launching it starts the scheduler and opens the window; `--minimized` starts the scheduler only, `--gui` opens the window only. A launch while a scheduler is already running just opens the window.

To start it at login, create `~/.config/autostart/sync-files-to-cloud.desktop`:

```ini
[Desktop Entry]
Type=Application
Name=Sync files to cloud
Exec=/path/to/Sync_files_to_cloud-x86_64.AppImage --minimized
```

To build it locally: `docker run --rm -v "$PWD":/src -w /src ubuntu:24.04 packaging/linux/build-appimage.sh`

### From source

1. Prerequisites

- Python 3.8 or higher

<br>

2. Get the code:

**Option A: Clone the repository**

```bash
git clone <repository-url>
cd sync-files-to-cloud
```

**Option B: Download from releases**

- Go to the [Releases page](https://github.com/MathieuMarthy/sync-files-to-cloud/releases)
- Download the latest release (Source code.zip or Source code.tar.gz)
- Extract the archive and navigate to the folder

<br>

3. Create and activate a virtual environment:

```bash
# Create virtual environment
python -m venv venv
```


4. Activate virtual environment
#### On Windows:
```powershell
venv\Scripts\activate
```
#### On macOS/Linux:
```bash
source venv/bin/activate
```

5. Install required dependencies:

```bash
pip install -r requirements.txt
```

6. Set up cloud provider credentials:
    - For Google Drive: Follow the [Google Drive Setup Guide](documentation/connect-to-google-drive.md) (place your `gdrive_credentials.json` file in the `credentials/` folder)
    - For Git: Follow the [Git Setup Guide](documentation/connect-to-git.md) (SSH or HTTPS, chosen by the repository URL; an HTTPS token is entered in the window)
    - For Proton Drive: Follow the [Proton Drive Setup Guide](documentation/connect-to-proton-drive.md) (official CLI or optional Rclone setup)


## Configuration

`config.yaml` is created empty on the first launch. Add folders from the window, or edit it by hand: `config.example.yaml` shows every option with comments.

Updating a clone from before `config.yaml` was moved out of git: set your `config.yaml` aside before `git pull`, then put it back.

```yaml
logging:
  level: "INFO"
  file_path: "app.log"

sync:
  - name: my_images
    cloud_provider: "GoogleDrive"
    sync_interval: 60  # in minutes
    compress: true
    local_path: "C:/Users/Username/Documents/Images" # Absolute path to local folder. Can be a string or a list of strings
    remote_path: "/images"
    exclude_patterns: # work like a .gitignore file
      - "*.tmp"
      - "temp_folder/*"
```

Other exemple with multiple local paths and exclude patterns:

```yaml
local_path:
  - "/home/user/.config"
  - "/home/user/.oh-my-zsh"

exclude_patterns:
  - "*"
  - "!neofetch"
  - "!kitty"
  - "!custom/themes"
  - "!nvim"
```

### Configuration Options

- **name**: Unique identifier for the sync folder
- **cloud_provider**: Cloud storage provider ("GoogleDrive", "Git", or "ProtonDrive")
- **sync_interval**: Time between syncs in minutes
- **compress**: Whether to compress files into a zip archive before upload
- **local_path**: Absolute path to the local folder to sync
- **remote_path**: Destination path in the cloud storage
- **exclude_patterns**: List of patterns to exclude files (supports wildcards like `*.tmp`, `folder/*`)
- **keep_versions** *(optional, ProtonDrive only)*: Number of old versions kept in the trash, `0` deletes them permanently. Default: all are kept
- **two_way** *(optional)*: `true` to also apply the cloud's changes locally, so several machines can share the folder: new and modified files are downloaded, files deleted on one side are deleted on the other (to the cloud trash). When a file changed on both sides, the local one is kept and the cloud one is saved next to it as `name (conflict <date>).ext`. Needs a single `local_path` folder. With `compress: true`, the cloud zip is downloaded only when another machine changed it, merged file by file, and sent back: give the folder the same `name` on every machine, since it names the zip. Default: `false`, the cloud only receives the local changes
- **paused** *(optional)*: `true` to stop the timer of this folder; "Sync now" still syncs it, and resuming syncs it at once. Set by the pause button of the window. Default: `false`

At the top of `config.yaml`, `tray: false` removes the system tray icon (default: `true`). It is read when the scheduler starts; the window's menu has the same switch.

Changes to `config.yaml` are picked up while the application runs: new or changed folders are synced right away.

## Usage

Run the application:

```bash
python main.py
```

The application will:

1. Initialize connections to configured cloud providers
2. Perform an initial sync for all configured folders
3. Schedule periodic syncs based on the configured intervals
4. Continue running until stopped (Ctrl+C)

### Window

`python gui.py` opens a window that lists the folders with their last sync, syncs, pauses or resumes a folder, adds, edits or deletes folders and shows the logs. The pause button next to the add button pauses all syncing until it is pressed again or the scheduler restarts. It talks to `main.py`, which must be running to sync: closing the window stops nothing. Its menu (top right) holds the other tray icon's actions: sync all now, stop the scheduler, and show or hide the tray icon.

It needs GTK 4 and libadwaita with PyGObject. On Linux, install your distribution's packages (`python-gobject` and `libadwaita` on Arch) and create the virtual environment with `python -m venv --system-site-packages venv`.

Saving from the window rewrites `config.yaml` without its comments.

### Running at Startup

To automatically run the script when your computer starts:

<details>
<summary>Windows Instructions</summary>

1. Setup the powershell script

Go in the `/scripts` folder, open `activate-scheduled-task.ps1`and edit the line 3:

```powershell
$projectPath = "path to the project" # Put the absolute path to this project
```

2. Run the script as administrator

open a powershell terminal as administator and run

```powershell
path/to/activate-scheduled-task.ps1
```

⚠️ *If you have issues running the script due to execution policies, you can right-click on the script → Properties →
Unblock → Apply. Then try running it again.*

<br>

#### To deactivate the scheduled task

you can run the deactivation script `scripts\remove-scheduled-task.ps1`

#### To restart the application

you can run the restart script `scripts\restart-scheduled-task.ps1`

#### Start the application through the Task Scheduler

```powershell
Start-ScheduledTask -TaskName "Sync-files-task"
```

#### Stop the application through the Task Scheduler

```powershell
Stop-ScheduledTask -TaskName "Sync-files-task"
```

</details>


<details>
<summary>Linux Instructions (systemd)</summary>

1. Create the user systemd directory if it doesn't exist:

```bash
mkdir -p ~/.config/systemd/user
```

2. Create a service file `~/.config/systemd/user/sync-files.service`:

don't forget to replace the paths

```ini
[Unit]
Description = Sync Files to Cloud
After = network.target

[Service]
; replace the paths below with the project path
ExecStart = /path/to/sync-files-to-cloud/venv/bin/python /path/to/sync-files-to-cloud/main.py --minimized
WorkingDirectory = /path/to/sync-files-to-cloud
Restart = on-failure

[Install]
WantedBy = default.target
```

3. Enable and start the service:

```bash
systemctl --user enable sync-files.service
systemctl --user start sync-files.service
```

<br>

#### Deactivate the service

To stop and disable the service:

```bash
systemctl --user stop sync-files.service
systemctl --user disable sync-files.service
```

#### Restart the application

To restart the service:

```bash
systemctl --user restart sync-files.service
```

</details>

## How It Works

1. **Configuration Loading**: The application reads `config.yaml` to load sync parameters
2. **Cloud Authentication**: Connects to cloud providers using credentials from the `credentials/` folder
3. **File Discovery**: Scans local folders and filters files based on exclude patterns
4. **Compression** (optional): Compresses files into a zip archive
5. **Upload**: Uploads files to the cloud provider while preserving folder structure
6. **Scheduling**: Repeats the process at configured intervals
7. **Error Handling**: If connection fails, sends desktop notification to reconnect

## Troubleshooting

### Files Not Syncing

- Check that the local path exists and is accessible
- Verify exclude patterns are not blocking desired files
- Review logs in `app.log` for detailed error messages

## Contributing

Contributions are welcome! Please feel free to submit pull requests or open issues.
