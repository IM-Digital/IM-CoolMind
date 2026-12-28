<img src="docs/icon.png" width="80" height="80" alt="IM-CoolMind cyan snowflake">

# IM-CoolMind 1.2.1

[Download for Windows x64](https://github.com/IM-Digital/IM-CoolMind/releases/latest) | [Security](SECURITY.md) | [Release notes](CHANGELOG.md) | [Русская версия](README.ru.md)

IM-CoolMind runs in the system tray on Windows 10 and 11 x64. It shows which processes keep the CPU busy and how their activity lines up with temperature readings. High CPU use alone does not establish overheating. The application does not control fans, firmware, charging limits, or laptop safety mechanisms, and it does not terminate monitored processes.

The interface is available in English and Russian. New installations default to English. Select "Русский" in the tray menu to switch to Russian and "English" to switch back, or set `language` in the active `config.json` to `"en"` or `"ru"`. Version 1.0 profiles without this field stay in Russian. Reopen the report after switching languages. Windows power plan names and hardware labels retain their original spelling. Source code comments are in Russian.

## Download and verify

1. Open [GitHub Releases](https://github.com/IM-Digital/IM-CoolMind/releases/latest) and download `IM-CoolMind.exe` and `SHA256SUMS.txt` from the same release.
2. Open PowerShell in the download folder. Check the file before running it.

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\IM-CoolMind.exe
Get-Content -LiteralPath .\SHA256SUMS.txt
```

3. Compare all 64 hexadecimal characters of the EXE hash against both the corresponding line in the checksum file and the release notes. Letter case does not matter. If any value differs, do not run the file.

**The 1.2.1 EXE uses the self-signed IM-Digital certificate. Windows may show an untrusted publisher warning.** A matching checksum verifies file integrity against the published value. It cannot establish publisher identity. Keep Windows protections enabled. You can also review the tagged source and build it yourself.

## Getting started

The source tree does not include an executable. To build it yourself, follow [Build from source](#build-from-source). No Python installation is needed to run a built executable.

1. Run `IM-CoolMind.exe` under your normal Windows account. The application does not register itself for startup automatically.
2. Look for a large cyan snowflake on a dark blue background in the notification area. It may be under the hidden icons arrow. CPU rates need two samples, normally about five seconds apart.
3. Left-click the icon to open a local HTML report. Use a browser with JavaScript enabled for charts. Choose from six report periods, from Today to All time. It is a snapshot and does not update automatically.
4. Right-click the icon for monitoring, mode, language, settings, data folder, undo, and exit controls. Starting a second copy in the same profile opens the running copy's report.

Hover over the tray icon for CPU and GPU load, CPU temperature when available, and the current monitoring state. The artwork keeps its original colors even when a warning is active.

## Modes and safeguards

The default mode is `advice`, and process changes are separately disabled. In `auto` mode, the default configuration permits switching to the existing Windows Power saver plan when on battery or when CPU temperature reaches the configured threshold. The previous plan is restored on AC power after the temperature falls more than 5 °C below the threshold. If the plan is unavailable or conflicts with manufacturer software, set `auto_power_plan` to `false`.

Process adjustments require both `"mode": "auto"` and `"allow_process_changes": true`. Eligible sustained CPU-heavy processes may have their priority reduced from Normal to BelowNormal, which can slow background work. On Windows 11 22H2 and later, the application also attempts EcoQoS when it can read the original state. Protected processes, services, elevated processes, visible foreground work, and other excluded targets are skipped. Use `process_allowlist` to narrow the candidates further.

The application attempts to restore recorded settings when conditions end, monitoring pauses, auto mode is disabled, or it exits normally. The "Undo all optimizations" tray command also returns to advice mode. An `undo.json` journal supports recovery after an abnormal exit. Restoration can fail, for example if the original power plan was removed. An incomplete undo blocks Auto for the rest of the session unless you successfully re-enable it from the tray. On restart, pending changes are checked before the saved mode can take effect. If recovery fails, inspect `coolmind.log`, keep `undo.json`, and retry undo. Windows cannot make the check and change atomic, and child processes may inherit a priority that is not covered by the journal.

## Report periods

Choose Today, 7 days, Month, 6 months, 1 year, or All time. Long views combine readings into larger intervals. The date range and retention note show how much history is available. Use Settings to raise the limit or set it to 0 to retain future history indefinitely. The report cannot recover samples that have already been removed.

## Heat episodes

The report shows the latest 30 qualifying CPU heat episodes per selected period, with duration, peak temperature, and up to three processes ranked by their recorded CPU peaks during the episode. It calculates episodes from retained samples using the current temperature and duration thresholds. Missing temperatures, long gaps, and recorded pauses or restarts split episodes. Older samples lack pause markers and use the current polling interval. Process activity during an episode is a clue about what was running.

## Configuration

The active file is `%LOCALAPPDATA%\IM-CoolMind\config.json`. Use **Settings** in the tray to edit polling, thresholds, and optimization permissions. Open the data folder from the tray to edit JSON directly. The repository's [config.json](config.json) supplies defaults for new profiles only. Save the complete JSON object as UTF-8 without comments. Changes take effect at the next poll. Switching languages preserves ongoing measurements. Other configuration changes reset episode tracking and trigger a rollback of applied changes.

| Field | Default | Purpose |
| --- | --- | --- |
| `language` | `"en"` for new installations | Choose `"en"` or `"ru"`. Profiles without the field use Russian. |
| `mode` | `"advice"` | `"advice"` or `"auto"`. The tray menu saves this selection. |
| `allow_process_changes` | `false` | Allow eligible process adjustments in auto mode. |
| `auto_power_plan` | `true` | Allow the power plan change in auto mode. |
| `whitelist` | See [config.json](config.json) | Protected executable names. |
| `process_allowlist` | `[]` | Restrict process candidates to listed names. An empty list does not narrow them. |
| `interval_seconds` | `5` | Polling interval, 1-60 seconds. |
| `retention_days` | `14` | History retention in days (1–365), or 0 to keep all future history. Reducing it removes older history. |
| `heavy_cpu_pct` | `25` | Sustained process CPU threshold as a percentage of total CPU capacity, 0.1-100. The value must be exceeded. |
| `heavy_seconds` | `120` | Continuous heavy-load duration, 1-86400 seconds. |
| `hot_cpu_c` | `90` | CPU temperature threshold, 50-110 °C. The alert threshold does not specify a chip temperature limit. |
| `hot_seconds` | `60` | Duration for a temperature warning, 1-3600 seconds. |
| `low_battery_pct` | `15` | Low battery threshold, 1-100%. |
| `high_load_pct` | `60` | CPU or GPU load threshold for the low-battery warning, 1-100%. |
| `notification_cooldown_seconds` | `600` | Cooldown for each warning type, 600-86400 seconds, including across restarts. |

Use exact executable names from Task Manager in the lists, without paths or wildcards. Names are case-insensitive and the whitelist takes precedence. Invalid JSON or a missing required field disables automatic actions and produces an error. To reset settings, exit the application, rename the active `config.json`, and start it again.

## Measurements and limitations

- CPU, memory, disk and network rates use system counters. The first sample establishes a baseline. Per-process CPU is a percentage of total logical CPU capacity, and process memory is the working set. Shared pages can be counted for multiple processes.
- History keeps the union of the top ten processes by CPU and memory per sample. Gaps, pauses, missing processes, or a fall to the threshold interrupt a sustained episode. Graph points are averaged over five minutes for today and one hour for the seven-day view.
- GPU load uses the busiest Windows GPU Engine counter after summing processes by engine. A compatible driver and available counters are required. On systems with multiple GPUs, load and temperature may refer to different adapters.
- CPU and GPU temperatures and fan speeds require a running compatible WMI sensor provider, such as LibreHardwareMonitor or OpenHardwareMonitor. Availability depends on hardware, provider, driver, and permissions. Missing readings are shown as unavailable. The app never substitutes an ACPI temperature. IM-CoolMind does not install drivers. A compatible sensor provider may require elevation while IM-CoolMind remains under a normal account.
- Battery capacity estimates depend on the battery controller. Notifications can be hidden by Windows notification settings or Do not disturb. No temperature warning is generated without a temperature reading.
- Process categories and startup hints are estimates. Browser renderer processes can serve multiple tabs, frames, or extensions. The application does not read page contents or connect to browser debugging ports.

## Start at sign-in

The optional `Autostart.ps1` script is in the source archive for the release. Review it first. In PowerShell, from the project directory and under the account that will run the application, run the following commands.

```powershell
.\Autostart.ps1 -Action Preview
.\Autostart.ps1 -Action Enable
.\Autostart.ps1 -Action Status
```

`Preview` requires the target file but does not register a task. `Enable` creates or updates a Task Scheduler logon task for the current user, and `Status` reads it back. The task runs interactively with limited privileges, allows battery operation, and ignores a new instance while one is running. The script refuses to overwrite a task with the same name that does not have its expected description. Registration depends on local policy. The script does not bypass it.

By default the target is `dist\IM-CoolMind.exe` relative to the script. For an executable stored elsewhere, provide `-Exe "C:\path\to\IM-CoolMind.exe"` when enabling. Choose a stable local path and register again if the executable moves. For a source installation, specify the path to pythonw.exe.

```powershell
.\Autostart.ps1 -Action Enable -Pythonw .\.venv\Scripts\pythonw.exe
```

Remove the current user's task with `.\Autostart.ps1 -Action Disable`.

## Privacy and local data

IM-CoolMind does not run a server, send telemetry, check for updates, or fetch resources over the network. The report includes its charting resources locally. Network counters measure total traffic. The application does not inspect packets, sites, or remote addresses. Installing build dependencies with pip may use the network.

Files are stored under `%LOCALAPPDATA%\IM-CoolMind`.

| File | Contents |
| --- | --- |
| `config.json` | Active profile settings. |
| `history.sqlite3` and SQLite side files | Samples, process names and identifiers, roles, peaks, episodes, and warning timestamps. |
| `report.html` | Latest report snapshot, overwritten on the next report and removed during active polling once it is a day old. |
| `coolmind.log` and rotated logs | Actions, warnings, and errors. |
| `undo.json` | Pending changes and their original values, removed after successful restoration. |
| `instance.lock` | Single-instance lock. |

For a battery wear estimate, Windows powercfg briefly writes an XML report to `%LOCALAPPDATA%\IM-CoolMind-*\battery.xml`. The app removes that temporary directory after processing. An abnormal shutdown may leave it behind. Never post a raw report, database, or log in a public issue. See [Security](SECURITY.md) for private reporting.

Some browser command lines and startup entries are briefly read in memory for classification. They are not saved in the database, log, or report. Profile files are not encrypted by the application. A report can reveal application names and activity times, so review it before sharing.

## Build from source

Use Windows x64 and CPython 3.11-3.13 x64. Run these commands in PowerShell from the project directory.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\Build.ps1 -Python .\.venv\Scripts\python.exe
```

Pass `-Dist` to write to a different output folder. The script runs the tests, uses the included Windows icon, builds a windowed single-file executable with PyInstaller, and prints its SHA-256 hash. The output is `dist\IM-CoolMind.exe`. An existing output file may be replaced. Close a running copy before building and use a writable project directory. PyInstaller extracts bundled resources to a temporary directory at runtime.

To run from source or run tests separately, use the relevant command below.

```powershell
.\.venv\Scripts\pythonw.exe .\main.py
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

## Third-party components

The [vendor folder](coolmind/vendor/) contains the local Chart.js bundle and notices for Chart.js, psutil, Python, and PyInstaller.

## Uninstall

Use the tray undo command, check the log and resolve any remaining `undo.json`, then exit. If enabled, remove the sign-in task with `.\Autostart.ps1 -Action Disable`. Delete the executable and source files as desired. To remove history and settings too, delete `%LOCALAPPDATA%\IM-CoolMind` after confirming that rollback is complete.
