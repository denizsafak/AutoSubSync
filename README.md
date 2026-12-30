# AutoSubSync: Automatic / Manual Subtitle Synchronization Tool <img title="AutoSubSync Icon" src='https://raw.githubusercontent.com/denizsafak/AutoSubSync/main/images/AutoSubSync.ico' align="right" style="padding-left: 10px; padding-top:5px;">

[![Build Status](https://github.com/denizsafak/AutoSubSync/actions/workflows/publish-github.yml/badge.svg)](https://github.com/denizsafak/AutoSubSync/actions)
<a href="https://github.com/psf/black"><img alt="Code style: black" src="https://img.shields.io/badge/code%20style-black-000000.svg"></a>
[![PyPI version](https://img.shields.io/pypi/v/assy)](https://pypi.org/project/assy/)
[![GitHub Release](https://img.shields.io/github/v/release/denizsafak/AutoSubSync)](https://github.com/denizsafak/AutoSubSync/releases/latest)
[![Operating Systems](https://img.shields.io/badge/os-windows%20%7C%20linux%20%7C%20macos%20-blue)](https://github.com/denizsafak/AutoSubSync/releases/latest)
![Pepy Total Downloads](https://img.shields.io/pepy/dt/assy?label=downloads%20(pypi)&color=blue)
[![GitHub Downloads (all assets, all releases)](https://img.shields.io/github/downloads/denizsafak/AutoSubSync/total?color=blue&label=downloads%20(github))](https://github.com/denizsafak/AutoSubSync/releases/latest)


AutoSubSync is a user-friendly tool that automatically synchronizes your subtitles with your videos or audio files using powerful tools such as [ffsubsync](https://github.com/smacke/ffsubsync), [autosubsync](https://github.com/oseiskar/autosubsync), [alass](https://github.com/kaegi/alass) and [lapse](https://github.com/Schwponaco-org/lapse). It also lets you manually adjust the subtitle timings. Just drag and drop your files, and let AutoSubSync do the rest, making subtitle alignment both simple and efficient.

<img title="AutoSubSync Automatic Tab" src='https://raw.githubusercontent.com/denizsafak/AutoSubSync/main/images/AutoSubSync1.png'> <img title="AutoSubSync Manual Tab" src='https://raw.githubusercontent.com/denizsafak/AutoSubSync/main/images/AutoSubSync2.png'> <img title="AutoSubSync Batch Mode" src='https://raw.githubusercontent.com/denizsafak/AutoSubSync/main/images/AutoSubSync3.png'> <img title="AutoSubSync Processing" src='https://raw.githubusercontent.com/denizsafak/AutoSubSync/main/images/AutoSubSync4.png'>


## `How to install?`

### Windows
1. Download the latest [AutoSubSync-windows-amd64.zip](https://github.com/denizsafak/AutoSubSync/releases/latest/download/AutoSubSync-windows-amd64.zip).
2. Extract the ZIP file.
3. Double-click `AutoSubSync.exe` to run.

#### Scoop (Windows x64)

If you use [Scoop](https://scoop.sh), add this repository as a bucket once and install the [AutoSubSync manifest](bucket/autosubsync.json):

```powershell
scoop bucket add autosubsync https://github.com/denizsafak/AutoSubSync.git
scoop install autosubsync/autosubsync
```

Launch AutoSubSync from the Start menu or run `autosubsync`. Use `scoop update autosubsync` after the bucket publishes a newer manifest.
Leave **Portable mode** off for this installation. Scoop replaces the application directory on update, while the default user settings live outside it.

### Linux
1. Download the latest [AutoSubSync-linux-amd64.AppImage](https://github.com/denizsafak/AutoSubSync/releases/latest/download/AutoSubSync-linux-amd64.AppImage).
2. Double-click `AutoSubSync-linux-amd64.AppImage` to run.

> If you see any permission issues, you may need to make the AppImage executable:
> ```
> chmod +x AutoSubSync-linux-amd64.AppImage
> ```

#### Debian, Ubuntu, and Linux Mint
Download the latest [AutoSubSync-linux-amd64.deb](https://github.com/denizsafak/AutoSubSync/releases/latest/download/AutoSubSync-linux-amd64.deb) and double-click it to install it with your software installer.
The package installs the application under `/opt/autosubsync`, adds the `autosubsync` command, and creates a desktop launcher.

#### Arch Linux
You can also download AutoSubSync from AUR in **Arch Linux** using the following command:
``` 
yay -S autosubsync-bin
```
> Thanks to [@Rainoutt](https://github.com/Rainoutt) for the [AUR](https://aur.archlinux.org/packages/autosubsync-bin) package.

### macOS
1. Download the appropriate ZIP for your Mac:
   - Apple Silicon (M1/M2/M3): [AutoSubSync-macos-arm64.zip](https://github.com/denizsafak/AutoSubSync/releases/latest/download/AutoSubSync-macos-arm64.zip)
   - Intel: [AutoSubSync-macos-amd64.zip](https://github.com/denizsafak/AutoSubSync/releases/latest/download/AutoSubSync-macos-amd64.zip)
2. Extract the ZIP file.
3. Double-click `AutoSubSync` to run.

> [!NOTE]
> If you see **"cannot be opened because the developer cannot be verified"** warning:
>  - Go to **System Settings > Privacy & Security**.
>  - Scroll down and click **Open Anyway**.
>  - If it does not work, download the [source code](https://github.com/denizsafak/AutoSubSync/archive/refs/heads/main.zip) and build it on your computer using build.py.

> [!IMPORTANT]
> You need to run this command in your terminal to make **alass** work in macOS:
> ```
> brew install alass
> ```

### PyPI (All Platforms)
[![PyPi Python Versions](https://img.shields.io/pypi/pyversions/assy)](https://pypi.org/project/assy/)

You can install AutoSubSync using either pip or uv (a fast Python package manager) on any platform with Python 3.10 - 3.14:


```bash
pip install assy
```

<details>
<summary><strong>With uv (click to expand)</strong></summary>

```bash
uv tool install assy
```

</details>

#### Then run:
```bash
assy
```


#### If your system Python is not compatible (e.g., macOS with older Python):

If your system Python version is below 3.10 or above 3.14, the recommended solution is to use [`uv`](https://docs.astral.sh/uv/getting-started/installation/) to install and run AutoSubSync with a compatible Python version automatically.

**First, install `uv` by following the instructions at [astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/).**

Then, simply run:

```bash
uv tool install assy
# Then run with:
assy
```

This will ensure you have a compatible Python version and the latest AutoSubSync installed, regardless of your system Python.

> You can install uv from [astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/).


### Docker Guide
Thanks to [@IlmariKu](https://github.com/IlmariKu) in PR [#61](https://github.com/denizsafak/AutoSubSync/pull/61), you can run AutoSubSync in a Docker container. This makes it easier to deploy and run AutoSubSync in different environments without worrying about dependencies.

```bash
# Navigate to the AutoSubSync directory
cd AutoSubSync

# Create input and output directories
mkdir -p input output desktop

# Build and run the container
docker-compose up --build -d
```
To access the GUI, open your web browser and go to: [http://localhost:6080](http://localhost:6080)

> [!TIP]
> For detailed instructions, go the Docker guide:
> ### **[Go to Docker Guide](DOCKER.md)**

## `How to use?`

### Automatic Synchronization

1. Drag a video, audio file, or reference subtitle into the `Video/Reference Subtitle` field
2. Drag a subtitle file into the `Subtitle` field
3. Select a sync tool (ffsubsync, autosubsync, alass, or lapse)
4. Click `Start`

To display two languages together, select **Settings → Also save a dual ASS with the reference subtitle**. Use an already timed subtitle as the reference and the second language as the input. In addition to the normal output, AutoSubSync saves a UTF-8 `.dual.ass` file beside it. The reference appears at the top and the synced text at the bottom. Each track keeps its own cue timings and line breaks. The combined file uses plain text with two fixed styles.

This option applies to local text subtitle references (SRT, ASS, SSA or WebVTT) in individual and batch syncs. Existing dual files are kept and new exports are numbered. If export fails, the synced file is still available and the log explains the export error.

### Batch Mode

1. Enable Batch Mode
2. Drag files or folders into the batch area
3. Use Auto-Pairing if needed
4. Click `Start`

### Manual Adjustment

1. Go to the Manual tab
2. Load a subtitle file
3. Enter the time shift in milliseconds
4. Select output location
5. Click `Start`

### Command-line interface (`assy-cli`)

For autonomous pipelines, CI/CD, scheduled jobs, and Docker, AutoSubSync ships a
fully-featured CLI that never starts a Qt event loop or requires a display.

```bash
# Auto-sync one subtitle (machine-readable output)
assy-cli sync video.mkv subs.srt -o synced.srt --json
# {"ok": true, "input": "subs.srt", "output": "synced.srt", "tool": "ffsubsync", ...}

# Use an audio file as the sync reference
assy-cli sync audio.mp3 subs.srt -o synced.srt

# Also write synced.dual.ass. JSON includes dual_output on export or dual_error on failure.
assy-cli sync english.srt spanish.srt -o synced.srt --dual-ass --json

# Prefer a matching embedded subtitle stream as the sync reference
assy-cli sync video.mkv subs.srt --embedded-subtitles

# Shift a subtitle by 1.5 seconds
assy-cli shift subs.srt 1500 -o shifted.srt

# Batch sync a folder of pairs and continue past failures
assy-cli batch --folder ./episodes --continue-on-error --json

# Two-folder pairing with explicit output dir
assy-cli batch --video-dir ./videos --subtitle-dir ./subs -o ./out --json

# Enable embedded-subtitle references for every video in a batch
assy-cli batch --folder ./episodes --embedded-subtitles

# Pick a sync engine per call
assy-cli sync video.mkv subs.srt -t alass

# Add a custom suffix to the output filename
assy-cli sync video.mkv subs.srt --suffix "_custom"

# Inspect or persist user config
assy-cli config path
assy-cli config get sync_tool
assy-cli config set sync_tool alass
```

| Subcommand | Purpose |
|---|---|
| `sync` | Auto-sync one subtitle to a video, audio file, or reference subtitle |
| `shift` | Shift subtitle timing by milliseconds |
| `batch` | Process many pairs from `--folder`, `--video-dir`+`--subtitle-dir`, or repeated `--pair` |
| `config` | `get` / `set` / `unset` / `list` / `path` for the user config JSON |
| `version` | Print version |

The `sync` and `batch` commands accept `--embedded-subtitles` and
`--no-embedded-subtitles`. These flags override the selected tool's saved
setting for that invocation. Without either flag, the saved setting and tool
default are used.

**Exit codes:** `0` success · `1` at least one sync failed · `2` usage or config error · `130` SIGINT.

**Needs review:** LAPSE results marked as unsure or nothing, and autosubsync results with a low-quality warning, are reported with `needs_review: true` in JSON output and as warnings in human-readable logs.

**JSON mode** (`--json`) writes structured results to stdout (one object per sync; for `batch`, NDJSON plus a final `{"summary": ...}` line) while human-readable logs go to stderr. Pipe straight into `jq`:

```bash
assy-cli sync video.mkv subs.srt --json | jq -r '.output'
```

**Run from Docker** with no display:

```bash
docker build -f Dockerfile.cli -t autosubsync-cli .
docker run --rm -v "$PWD:/data" autosubsync-cli sync /data/video.mkv /data/subs.srt -o /data/out.srt
```

Or via compose: `docker compose --profile cli run --rm assy-cli sync /data/video.mkv /data/subs.srt`.

## `Features`

### Automatic Synchronization

Synchronize subtitles with video or audio files using one of four available synchronization tools. Each tool uses a different approach, so if one doesn't produce satisfactory results, you can try another.

- **[ffsubsync](https://github.com/smacke/ffsubsync)** – Analyzes the audio track of the video and aligns subtitles to match the speech. Works well for most content.
- **[autosubsync](https://github.com/oseiskar/autosubsync)** – Uses machine learning to detect speech patterns and synchronize subtitles accordingly.
- **[alass](https://github.com/kaegi/alass)** – Can align subtitles using either audio analysis or a reference subtitle file. Generally faster than other tools, and most of the time produces accurate results.
- **[lapse](https://github.com/Schwponaco-org/lapse)** – Language-Agnostic Playback Synchronization Engine. A fast C++ engine built on FFmpeg, libfvad/Silero VAD, and FFTW3. Supports video, audio, and subtitle references, linear drift correction, and split mode for cuts. AutoSubSync keeps LAPSE updated automatically and stores downloaded updates in your user data folder (or `AutoSubSync_data` when Portable mode is enabled).

In addition to video files, you can use an audio file or a correctly-timed reference subtitle file as the source. Audio references are converted to a temporary MP4 automatically; enable `Keep converted audio files` in Settings to keep the converted file. Supported audio references include MP3, M4A, AAC, FLAC, OGG/OGA, OPUS, WAV, WMA, AIFF/AIF, APE, and MKA. Reference subtitles are useful when you have subtitles in one language that are already synchronized and want to sync subtitles in another language to match.

Results that a tool is unsure about, or low-quality matches from autosubsync, are marked **Needs review** in orange instead of being reported as successful.

### Extract & Sync Embedded Subtitles

Extract embedded subtitle tracks directly from a video file and sync them:

- **Normal Mode:** Load a video into `Video/Reference Subtitle` while the `Subtitle` field is empty, then click `Use embedded subtitle` to scan and pick a track to extract and load automatically.
- **Batch Mode:** Right-click any top-level video item in the batch list and select `Use embedded subtitles` to pick and extract multiple tracks at once under that video.
- Extracted subtitles are saved next to the video as `extracted_track<n>_<lang>.<ext>` (or `extracted_track<n>_subtitle.<ext>` when the language is unknown) without overwriting existing files (`_2`, `_3`, etc.). Keep the `extracted_track` filename prefix so AutoSubSync recognizes the file as an extracted track.
- When syncing an `extracted_track...` subtitle against a video, AutoSubSync automatically syncs against the video's audio (skipping embedded subtitle reference checks and using `--vad webrtc` for `ffsubsync`) so a mistimed embedded track is not synced against itself. You can disable this behavior in `Settings -> Sync "extracted_track..." subtitles against audio`.

### Sync Tool Settings

Each sync tool has its own settings on the Automatic tab. Use `Other options` for advanced tool-specific settings, and `Additional arguments` for custom command-line flags. Additional arguments take priority over the app's settings, so you won't pass the same option twice. Use `Restore to defaults` to reset the selected tool to its defaults while keeping your Additional arguments.

Advanced settings include ffsubsync quality and offset limits, segmented sampling, audio-track selection, strict mode, and maximum duration; ALASS negative timestamps, alignment interval, and subtitle framerate; and LAPSE confidence, snapping, audio-track, and minimum-shift controls.

#### Choosing a Whisper model in LAPSE

In **Automatic → LAPSE**, enable **Use Whisper speech model** and choose a **Whisper model** in **Other options**. The default is still `base`. The size next to each name gives the approximate download size. The `.en` variants are English-only.

The first sync with a media reference downloads whisper-cli and the selected model if needed. Switching back to a cached model reuses its file. A manual `--whisper` argument takes precedence. For a saved configuration, set `lapse_use_whisper` to `true` and `lapse_whisper_model` to the filename, for example `ggml-small.en-tdrz.bin`.

The [whisper.cpp models](https://github.com/ggml-org/whisper.cpp/blob/master/models/README.md) are used here for LAPSE's speech filter. Choosing the [tinydiarize model](https://huggingface.co/akashmjn/tinydiarize-whisper.cpp) does not add speaker labels to subtitles or change whisper-cli's hardware backend.

---

### Manual Synchronization

Shift all subtitle timings by a specified number of milliseconds. Use positive values to delay subtitles (make them appear later) or negative values to advance them (make them appear earlier).

This is useful for fine-tuning results after automatic synchronization, or when you know the exact offset needed. The interface provides increment and decrement buttons for small adjustments, or you can enter a specific value directly.

You can choose to save the adjusted subtitle to your desktop as a new file, or replace the original subtitle file.

---

### Batch Processing

Process many subtitles against their video, audio, or reference subtitle sources in a single operation. Enable batch mode to access the batch list and additional file management options.

**Adding files to the batch list:**

| Option | Description |
|--------|-------------|
| `Add pair` | Manually select a video, audio file, or reference subtitle and a subtitle file to add as a pair. |
| `Add pair (continuously)` | Keep adding reference-subtitle pairs until you cancel. |
| `Add folder` | Select a folder to scan for video, audio, and subtitle files, including all subfolders. (Files with matching filenames will be paired automatically.) |
| `Add multiple files` | Select multiple files at once to add to the list. (Files with matching filenames will be paired automatically.) |
| `Auto-Pairing with Season/Episode` | Automatically match videos with subtitles based on episode patterns (see [Auto-Pairing with Season/Episode](#auto-pairing-with-seasonepisode)). |
| `Pair multiple subtitles with single source` | Pair multiple subtitle files with one video, audio file, or reference subtitle (see [Pair multiple subtitles with single source](#pair-multiple-subtitles-with-single-source)). |

> You can also right-click a subtitle item and choose `Add video/reference to this item` to pair it with a video, audio file, or reference subtitle.

> You can also drag and drop files or folders directly onto the batch list.

---

### Sync Tracking

AutoSubSync maintains a database of reference files (videos or audio files) that have been synchronized previously. When you add references to the batch list, any references that have been previously processed are automatically identified and marked to be skipped. This feature is designed for **reference files only**; subtitle files are not tracked.

References are identified by their content using a hash, not by their filename or location. This means **you can rename, move, or reorganize your references** and AutoSubSync will still recognize them as already processed.

In the batch list, previously processed references appear greyed out with a `Status: Skipped` tooltip.

**Right-click on items in the batch list to access the following options:**

| Option | Description |
|--------|-------------|
| `Force process selected video(s)` | Force-process the selected videos again even though they were previously processed. |
| `Skip processing selected video(s)` | Mark the selected videos to be skipped **without** adding them to the database. |
| `Add selected video(s) to processed items database` | Mark the selected videos as **processed** without actually syncing them. |
| `Remove selected video(s) from processed items database` | **Remove** selected videos from the processed items database so they can be processed again without forcing. |

**Sync tracking menu options:**

| Option | Description |
|--------|-------------|
| `Enable/Disable sync tracking` | Toggle the sync tracking system on or off. When disabled, **no videos will be automatically skipped**, **newly synced videos will not be added to the database**, and **sync-related options will not appear in Batch Mode**. |
| `Clear processed items database` | Remove all entries from the database. All videos will be treated as unprocessed. **Please be careful with this action, as it cannot be undone, if you have not backed up your database.** |
| `Backup processed items database` | Export your database to a file for safekeeping or transfer to another computer. |
| `Import processed items database` | Import entries from a backup file. Duplicate entries are automatically ignored. |
| `Manage library folders` | Open the Library Manager to add or remove saved folders. |
| `Load library` | Load all videos, audio files, and subtitles from your saved library folders into the batch list. |

**Location:** `Settings` → `Sync tracking`, or the `Sync tracking` button in Batch Mode

> You can locate your processed items database file `(processed_items.db)` using `Open config file directory` in the `Settings` menu.

---

### Library Manager

Save folders containing your media files for quick access. The Library Manager stores your folder list in a database that persists between sessions.

Add folders that contain video or audio files and their corresponding subtitle files. When you click `Load library`, all video, audio, and subtitle files from your saved folders are loaded into the batch list. This is useful if you regularly work with the same media collection and want to quickly check for new content to process.

You can add new folders, remove individual folders, or clear the entire list.

**Location:** `Settings` → `Sync tracking` → `Manage library folders`, or `Batch Mode` → `Sync tracking` → `Manage library folders`

> You can locate your library database file `(library_folders.db)` from `Open config file directory` in the `Settings` menu.

<img title="Library Manager" src='https://raw.githubusercontent.com/denizsafak/AutoSubSync/main/images/Library-Manager.png'>

---

### Auto-Pairing with Season/Episode

When working with TV series or other episodic content, AutoSubSync can automatically match video or audio files with their corresponding subtitle files based on season and episode information in the filenames.

Supported naming patterns include:
- `S01E01`, `s01e01`, `S01E156` – Standard season/episode format, including longer episode numbers
- `E01`, `EP01`, `Episode 1`, `Episode.1`, `Ep 01`, `bölüm 3` – Episode-only formats (assume season 1)
- `1x01`, `01x01` – Alternative format with 'x' separator
- `Part 2`, `Pt2` – Part-based numbering (assumes season 1)
- `E001` and other longer episode numbers

Years, video resolutions, and codec names are not treated as episode numbers.

This feature is particularly useful when you have a folder of video or audio files and a separate folder of subtitle files that need to be paired up.

Location: Enable **Batch Mode**, then click input box to open the batch add menu, and select `Auto-Pairing with Season/Episode`.

<img title="Auto-Pairing" src='https://raw.githubusercontent.com/denizsafak/AutoSubSync/main/images/Auto-Pairing.png'>

---

### Pair Multiple Subtitles with Single Source

In Batch Mode, you can pair multiple subtitle files with a single video, audio file, or reference subtitle. This allows you to synchronize subtitles in several languages against the same source in one batch operation.

For example, if you have a video or audio file and subtitle files in English, Spanish, and French, you can sync all three subtitle files against the same source simultaneously.

Location: Enable **Batch Mode**, then click input box to open the batch add menu, and select `Pair multiple subtitles with single source`.

<img title="Multiple Subtitles Pairing" src='https://raw.githubusercontent.com/denizsafak/AutoSubSync/main/images/Multiple-Subtitles.png'>

---

### Supported Input Subtitle Formats

AutoSubSync supports the following subtitle formats:

| Format | Extension |
|--------|-----------|
| SubRip | `.srt` |
| WebVTT | `.vtt` |
| SubViewer | `.sbv` |
| MicroDVD | `.sub` |
| Advanced SubStation Alpha | `.ass` |
| SubStation Alpha | `.ssa` |
| Distribution Format Exchange Profile | `.dfxp` |
| Timed Text Markup Language | `.ttml` |
| iTunes Timed Text | `.itt` |
| SAMI | `.smi` |
| Spruce STL | `.stl` |

Subtitles can be converted between formats during the synchronization process if needed.

> LAPSE also reads VobSub `.idx` files together with their matching `.sub` file. AutoSubSync copies the `.sub` file alongside the synced `.idx` output.

---

### Drag and Drop

The interface supports drag and drop for all file inputs. You can drag:
- Individual video, audio, or subtitle files onto their respective input fields
- Multiple files onto the batch list
- Entire folders onto the batch list (AutoSubSync will scan for video, audio, and subtitle files)
- A mix of files and folders

This eliminates the need to navigate through file browser dialogs for most operations.

---

### Interface Languages

The application interface is available in 23 languages:

`English`, `Español`, `Deutsch`, `Français`, `Italiano`, `Polski`, `Português`, `Türkçe`, `Tiếng Việt`, `Bahasa Indonesia`, `Bahasa Melayu`, `ไทย`, `Українська`, `Русский`, `中文`, `繁體中文`, `日本語`, `한국어`, `हिन्दी`, `বাংলা`, `العربية`, `فارسی`, `اردو`

Change the language from `Settings` → `Language`. The interface will update after restarting the application.

> Special thanks to [@bayramhayri](https://github.com/bayramhayri) for translations.

---

### Portable Mode

Run AutoSubSync from a USB drive or any writable folder without leaving files in host OS directories. When enabled (`Settings` → `Portable mode`), AutoSubSync creates an `AutoSubSync_data` folder next to the executable and restarts, storing everything there:

- `config.json`, `processed_items.db`, and `library_folders.db`
- `logs/` (sync logs) and `cache/lapse/` (LAPSE `.spans` cache)
- `bin/lapse/<os>-<arch>/` and `bin/whisper/<os>-<arch>/` (downloaded binaries per platform, safe to share one USB drive across Windows, Linux, and macOS)
- `bin/whisper/ggml-*.bin` (cached Whisper models shared across platforms)

**Supported releases:** Windows ZIP (`.exe` folder), Linux `AppImage` (next to the `.AppImage`) and `tar.gz`, and writable macOS `.app` bundles (next to `AutoSubSync.app`).

**Not available (greyed out):** PyPI (`assy`), running from source (`main.py`), `.deb` or system-wide installs (`/opt/autosubsync`, `/usr`, `/Applications`, `Program Files`), macOS App Translocation, and read-only folders. Clicking the greyed-out item explains why it is unavailable there.

Toggling Portable mode ON or OFF automatically migrates your configuration, databases, logs, and (optionally) downloaded LAPSE / Whisper files, then restarts AutoSubSync.

---

## `Settings`

Access settings via the gear icon in the **top right** corner.

| Setting | Description |
|---------|-------------|
| **Language** | Choose from 23 interface languages. The application will restart to apply the new language. |
| **Theme** | Select the visual theme: `System` (follows OS setting), `Dark`, or `Light`. |
| **Change output subtitle encoding** | Force the output subtitle to use a specific encoding such as `UTF-8`, `UTF-16`, `ISO-8859-1`, or keep the same encoding as the input file. |
| **Sync tracking** | Access sync tracking options: toggle tracking on/off, manage the processed items database, backup/import database, and manage library folders. |
| **Backup subtitles before overwriting** | When enabled, creates a backup copy of the original subtitle file before replacing it with the synchronized version. |
| **Auto-rename files if needed** | When enabled (and `alass` is selected), AutoSubSync will automatically rename any file or folder path components that contain `[` or `]` (replacing them with `(` and `)`) to fix an error where `alass` cannot work with paths containing these characters. When disabled, AutoSubSync will display a 30-second prompt asking whether to rename the affected paths; if the prompt times out, the rename will be skipped. |
| **Keep extracted subtitles** | When synchronizing against embedded video subtitles, keep the extracted subtitle files instead of deleting them after processing. |
| **Sync "extracted_track..." subtitles against audio** | When enabled (default), subtitle files whose filename starts with `extracted_track` paired with a video are synced against the video's audio instead of its embedded subtitles (and `ffsubsync` uses `--vad webrtc`). |
| **Keep converted subtitles** | When subtitle format conversion is required, keep the converted file instead of deleting it after processing. |
| **Keep converted audio files** | When an audio reference is converted to MP4, keep the converted file instead of deleting it after processing. |
| **Add "tool_" prefix to subtitles** | Add the name of the sync tool (e.g., `ffsubsync_`, `alass_`) to the beginning of the output subtitle filename. |
| **Add custom suffix for subtitles** | Add a custom suffix to the end of the output subtitle filename (ignored in "Overwrite input subtitle" mode). |
| **Open config file directory** | Open the folder where configuration files and databases (`processed_items.db`, `library_folders.db`) are stored. |
| **Open logs directory** | Open the folder where application log files are stored for troubleshooting. |
| **Keep log records** | When enabled, saves detailed logs of synchronization operations for debugging purposes. |
| **Clear all logs** | Delete all log files from the logs directory to free up space. |
| **Remember the changes** | When enabled, saves your current settings and restores them when AutoSubSync is reopened. |
| **Check for updates at startup** | Automatically check for new versions of AutoSubSync and LAPSE when AutoSubSync starts. |
| **Reset to default settings** | Restore all application settings to their original default values. |
| **Portable mode** | Store configuration, databases, logs, LAPSE cache, and downloaded LAPSE / Whisper files in `AutoSubSync_data` next to the executable instead of system folders. Unchecked by default; greyed out in unsupported environments (click for details). |
| **Always on top** | Keep the AutoSubSync window above other windows. |
| **About** | Display application version, credits, and links to the project repository. |

---

## `Contributing`
I welcome contributions! If you have ideas for new features, improvements, or bug fixes, please fork the repository and submit a pull request.

### For developers and contributors
If you'd like to modify the code and contribute to development, you can [download the repository](https://github.com/denizsafak/AutoSubSync/archive/refs/heads/main.zip), extract it and run the following commands to install the package:
```bash
# Go to the directory where you extracted the repository and run:
pip install -e .[dev]     # Installs the package in editable mode with dev dependencies
assy                    # Opens the GUI
assy-cli                # Alternative CLI command
python build.py           # Builds standalone executables (AppImage/.deb/Windows/macOS)
python build_pypi.py      # Builds PyPI package to dist/pypi folder
```
Requires Python 3.10 or higher. Feel free to explore the code and make any changes you like.

## `Credits`
Thanks to creators of [ffsubsync](https://github.com/smacke/ffsubsync), [autosubsync](https://github.com/oseiskar/autosubsync), [alass](https://github.com/kaegi/alass), [lapse](https://github.com/Schwponaco-org/lapse), [ffmpeg](https://www.ffmpeg.org/) and others. Automatic subtitle synchronization is possible because of these tools. This is just a GUI application that makes the process a bit easier.

> [!IMPORTANT]
> The automatic sync feature is not always perfect. I recommend you to check the subtitles after syncing.

## `How to uninstall?`

Before uninstalling, you may want to cleanup your settings and logs. Open AutoSubSync and go to:

- `Settings` → `Open config file directory` to locate your configuration files and databases. **(You may want to back up these files if you plan to reinstall AutoSubSync later.)**
- `Settings` → `Open logs directory` to delete log files.
- Select `lapse` as the sync tool, open `Other options` (tune icon), and click `Clear Lapse cache` to delete Lapse's cached `.spans` and `.words` files.

Then, follow the appropriate method below based on how you installed AutoSubSync:

<details>
<summary><strong>If installed with pip</strong></summary>

```bash
pip uninstall assy
```
</details>

<details>
<summary><strong>If installed with uv</strong></summary>

```bash
uv tool uninstall assy
```
</details>

<details>
<summary><strong>If installed from AUR (yay)</strong></summary>

```bash
yay -R autosubsync-bin
```
</details>

<details>
<summary><strong>If installed from a .deb package</strong></summary>

```bash
sudo apt remove autosubsync
```
</details>

<details>
<summary><strong>If using AppImage or standalone binary</strong></summary>

- **Linux:** Delete the `AppImage` file (and `AutoSubSync_data` next to it if Portable mode was used).
- **macOS:** Delete the `.app` file from your Applications or wherever you placed it (and `AutoSubSync_data` next to it if Portable mode was used).
- **Windows:** Delete the folder that contains the extracted files (including the `.exe`, and `AutoSubSync_data` if present).
</details>

<details>
<summary><strong>If you created a virtual environment</strong></summary>

Simply remove the virtual environment directory you created for AutoSubSync.
</details>

---

> Tags: automatic subtitle synchronization, autosubsync, automatic sub sync, subtitle synchronization, resync subtitles, re-sync subtitles, subtitle shifter, subtitle adjuster, subtitle tools, subtitle utilities, synchronize subtitles, adjust subtitle timing, subtitle management, Python subtitle tool, subtitle manipulation, subtitle synchronization script, subtitle sync fixing, subtitle sync fix, fix subtitle sync.
