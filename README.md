<div align="center">

<img src="assets/logo.png" width="112" height="112" alt="ShiniAdminTask logo">

# ShiniAdminTask

**A fast, modern, information-rich Windows task manager**

[![Latest release](https://img.shields.io/github/v/release/Shinigamy19/ShiniAdminTask?include_prereleases&sort=semver&label=release&color=2f80ed)](https://github.com/Shinigamy19/ShiniAdminTask/releases)
[![Downloads](https://img.shields.io/github/downloads/Shinigamy19/ShiniAdminTask/total?label=downloads&color=2ea44f)](https://github.com/Shinigamy19/ShiniAdminTask/releases)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%20%2F%2011%20%2B%20Linux%20(experimental)-0078D4)](#-system-requirements)
[![License](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-orange?logo=opensourceinitiative&logoColor=white)](LICENSE)

<p align="center">
  <a href="https://github.com/Shinigamy19/ShiniAdminTask/releases/latest"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/download/dark.svg"><img src="docs/images/download/light.svg" alt="Download"></picture></a>
  <a href="https://github.com/Shinigamy19/ShiniAdminTask/releases/latest"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/website/dark.svg"><img src="docs/images/website/light.svg" alt="Website &amp; Live Demo"></picture></a>
</p>

<p align="center">
  <a href="#-features">Features</a> •
  <a href="#-comparison-with-windows-task-manager">Comparison</a> •
  <a href="#-download">Download</a> •
  <a href="#-documentation">Documentation</a> •
  <a href="#-community">Community</a>
</p>
</div>

<br>

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/screenshot-dark.png">
  <img src="docs/images/screenshot-light.png" alt="The ShiniAdminTask Processes page with apps sorted by name. Charts above the list show the last minute of CPU, memory, disk, network and GPU activity.">
</picture>
</div>

<br>

ShiniAdminTask queries Windows native APIs directly in Rust/Python, with an interface built on PyQt6 native components and charts that flow smoothly at the display's refresh rate. The project is named after Argus Panoptes, the hundred-eyed giant of Greek mythology.

## 🆚 Comparison with Windows Task Manager

| Feature | ShiniAdminTask | Windows Task Manager |
|---------|----------------|---------------------|
| Switching pages and sorting | ~15 ms | 100+ ms |
| Cold start | ~800 ms | ~3000 ms |
| Resource usage history | 30 days by default; shows the busiest processes at any past moment | Performance charts show the last 60 seconds |
| Hardware readings | CPU temperature, power, disk health and SMART attributes | No CPU temperature or disk health |
| Troubleshooting | File locks, connections and ports, resource leak alerts | None; connections and file handles need Resource Monitor |
| AI Integration | MCP server with 14+ tools, natural language queries | None |
| Strings Analysis | Extract strings from process memory (malware analysis) | None |
| YARA Scanning | Process memory scanning with YARA rules | None |
| Suspicious Pattern Detection | base64, PowerShell, URLs, IPs, emails, etc. | None |
| NVMe SMART | Temperature, % life, TB written, power cycles | None |
| GPU VRAM Pressure | Dedicated VRAM usage, pressure % | Basic usage only |
| MCP Server | 14+ tools for AI agents | None |
| Task Manager Replacement | Registers as Ctrl+Shift+Esc handler | Native |
| Global Hotkey | Ctrl+Alt+Esc show/hide | None |
| System Tray | CPU tooltip, minimize to tray | None |

Times are medians on an idle PC, from the mouse click (for a cold start, from launching the program) until the window shows the complete target view. On a busy PC the gap widens: sorting in Windows Task Manager takes 2.5 seconds while ShiniAdminTask stays under 100 ms. For the full comparison and test conditions, see [Comparison with Windows Task Manager](docs-en/start/comparison.md).

## 🌟 Features

<table>
<tr>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/features/processes-dark.svg"><img src="docs/images/features/processes-light.svg" width="390" alt="The Processes page switches from the apps view to the process tree; a search for code then leaves Visual Studio Code and its child processes"></picture><br><b>Processes</b>: browse by app, process tree, or list; search, sort, and end a whole tree. Select multiple processes to end them or change their priority together. Programs that appear to leak handles or processes are marked.</td>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/features/performance-dark.svg"><img src="docs/images/features/performance-light.svg" width="390" alt="The Performance page shows CPU utilization, speed, temperature, and power, with a chart for each P-core and E-core"></picture><br><b>Performance</b>: per-core CPU load, speed, temperature, and power, plus memory, disks (including health and SMART attributes), network, and GPU</td>
</tr>
<tr>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/features/history-dark.svg"><img src="docs/images/features/history-light.svg" width="390" alt="On the History page, 3 days is chosen from the time range list, then two periods on the chart are clicked in turn, and the busiest processes in each are listed below"></picture><br><b>History</b>: choose a time range and click any moment on the chart to see the busiest processes at that time</td>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/features/files-dark.svg"><img src="docs/images/features/files-light.svg" width="390" alt="A spreadsheet is dropped onto the window; a dialog lists Excel and Windows Explorer as using it, and one of them is ended"></picture><br><b>File locks</b>: drop a file or folder onto the window to list the processes using it</td>
</tr>
<tr>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/features/rules-dark.svg"><img src="docs/images/features/rules-light.svg" width="390" alt="HandBrake is right-clicked, its priority is set to Low, and then Efficiency mode is turned on"></picture><br><b>Context menu</b>: set priority, turn on Efficiency mode, or add a rule that applies at every start</td>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/features/ports-dark.svg"><img src="docs/images/features/ports-light.svg" width="390" alt="A search for 8080 on the Connections page finds the process listening on the port and the one connected to it, and the connection is closed"></picture><br><b>Connections and ports</b>: find connections and their processes by port, and close them</td>
</tr>
</table>

<table>
<tr>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/features/ai-dark.svg"><img src="docs/images/features/ai-light.svg" width="390" alt="An AI client asks why the PC slowed down yesterday afternoon and answers after calling two Argus tools over MCP; beside it, the Argus History page marks 15:05–15:20 and lists the busiest processes in that span"></picture><br><b>AI access</b>: AI clients on this computer can read processes, performance, history, services and startup items through MCP, read-only and off by default (<a href="docs-en/guide/settings/ai-access.md">guide</a>)</td>
<td width="50%" valign="top"><b>Strings & Malware Analysis</b>: Extract strings from process memory (ASCII/UTF-16/UTF-8), YARA rule scanner, suspicious pattern detection (base64, PowerShell, URLs, IPs, emails, certs, private keys)</td>
</tr>
<tr>
<td width="50%" valign="top"><b>Services and startup apps</b><br>Start, stop and delete services, change their startup type, and enable, disable or delete startup apps. Startup includes non-system scheduled tasks and supports filtering by the Location column.</td>
<td width="50%" valign="top"><b>Tray and monitors</b><br>The tray icon shows live CPU usage, and the desktop and taskbar monitors keep readings on screen; <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Esc</kbd> shows or hides the window at any time</td>
</tr>
<tr>
<td width="50%" valign="top"><b>Task Manager replacement</b><br>Can <a href="docs-en/architecture/task-manager.md">replace Windows Task Manager</a> and open on <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Esc</kbd>; runs new tasks and restarts Windows Explorer. Run new task offers five choices under Run as.</td>
<td width="50%" valign="top"><b>Look and languages</b><br>Mica backdrop, following the system accent color and light or dark theme; 11 interface languages</td>
</tr>
<tr>
<td width="50%" valign="top"><b>In-app updates</b><br>Stable and Beta channels, background downloads, and release notes in the app</td>
<td width="50%" valign="top"><b>Permissions and privacy</b><br>Every process is visible to a standard user; the privileged service and administrator startup are optional. No usage telemetry or automatic crash reporting (<a href="PRIVACY.md#english">privacy policy</a>)</td>
</tr>
</table>

## 💡 Advanced Features

### AI-Powered Process Management
- **Natural Language Queries**: "Why is my PC slow?" → AI analyzes CPU, memory, disk, network, temperature
- **Anomaly Detection**: Statistical 2σ/3σ on CPU/memory history → alerts
- **Auto-Remediation Rules**: "If Chrome > 2GB for 10min → trim"
- **MCP Server**: 14+ tools for AI agents (natural language, anomalies, process tree, snapshot comparison)

### Advanced Process Management
- **Priority**: CPU class (6 levels), I/O priority (3), Memory priority (5), Efficiency Mode
- **CPU Affinity**: 64-core checklist, HT-aware presets (all/none/physical only)
- **Recursive apply** to process tree
- **Memory**: Trim working set, limit via Job Objects
- **Suspend/Resume** processes
- **Kill tree** (process + children)

### Advanced Features
- **Heatmap**: 24h×7d, 6 metrics, matplotlib, colorbar legend
- **Process Detail Dialog**: Handles, DLLs, threads, SDDL security, strings search
- **Handle Search**: Find processes locking a file/folder (drag-drop or dialog)
- **Strings Extraction**: Scan process memory (ASCII/UTF-16/UTF-8, min length)
- **YARA Integration**: Scan process memory with YARA rules
- **Suspicious Pattern Detection**: base64, hex, URL, IP, email, PowerShell, cmd, registry, file path, unicode, cert, private key
- **MCP Server**: HTTP/JSON-RPC on port 9876 (14+ tools for AI)
- **Task Manager Replacement**: Registers as Ctrl+Shift+Esc handler
- **Global Hotkey**: Ctrl+Alt+Esc show/hide
- **System Tray**: CPU tooltip, minimize to tray, minimize on close
- **Auto-Updater**: GitHub releases check + silent install
- **Auto-Saver**: Idle process limiting + optional freeze
- **Alert System**: 7 default rules (CPU, RAM, Disk, Net, Handles), evaluation on each scan, alert history panel with acknowledge
- **Network Advanced**: GeoIP (local MMDB + online fallback), DNS cache viewer + flush, Firewall rules viewer (enable/disable/delete), Bandwidth limit via priority/affinity

### Hardware Sensors (Enhanced)
- **CPU**: temp, load, clock, power per core (via OHM/WMI/nvidia-smi)
- **GPU**: temp, load, VRAM used/total, power, clock (NVIDIA via nvidia-smi + OHM), **VRAM pressure via D3DKMT (structure defined)**
- **Disks**: model, size, SMART, **NVMe SMART** (WMI + nvme-cli), temperature
- **Motherboard**: fans, temperatures
- **Battery**: design vs actual capacity, cycles, voltage, wear
- **Thermal throttling detection** (CPU/GPU)

## 📥 Download

Get the latest release from [GitHub Releases](https://github.com/Shinigamy19/ShiniAdminTask/releases/latest) or the [official download page](https://shiniadmintask.com/download/).

See [Installation and updates](docs-en/start/install.md) for the differences between the installed and portable versions, verifying downloads, and updating.

### Package Managers
```bash
# Winget
winget install ShiniAdminTask

# Chocolatey
choco install shiniadmintask

# Scoop
scoop install shiniadmintask
```

## ⚙️ System requirements

- **Operating system**: Windows 10 version 22H2 (build 19045) or later, including Windows 11 (x64 and ARM64)
- **Graphics**: a graphics device and driver supporting DirectX 11
- **Linux (experimental)**: Ubuntu 24.04+ with Python 3.11+; Windows-only features degrade gracefully (see [Linux build](#linux-experimental))

See [compatibility](docs-en/guide/hardware-data.md#system-compatibility) for tested Windows versions, feature differences, and permission requirements.

## ⌨️ Keyboard shortcuts

| Action | Keys |
|--------|------|
| Switch pages | <kbd>Ctrl</kbd>+<kbd>1</kbd> – <kbd>Ctrl</kbd>+<kbd>9</kbd> |
| Next / previous page | <kbd>Ctrl</kbd>+<kbd>Tab</kbd> / <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Tab</kbd> |
| Search processes | <kbd>Ctrl</kbd>+<kbd>F</kbd> |
| Temporarily pause updates | Hold <kbd>Ctrl</kbd>; release to resume (Processes and Performance) |
| Open details | <kbd>Enter</kbd> |
| End task | <kbd>Alt</kbd>+<kbd>E</kbd> or <kbd>Delete</kbd> (<kbd>Shift</kbd>+<kbd>Delete</kbd> skips the confirmation) |
| Show or hide the window (global) | <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Esc</kbd> |

The full shortcut list is available in Settings → Keyboard shortcuts → View shortcuts, and further usage details are covered in the [user guide](docs-en/guide/README.md).

## 📚 Documentation

Official documentation is available in English (`docs-en/`) and Chinese (`docs/`); [online documentation](https://shiniadmintask.com/en/docs/) (both stable and development editions) is also available.

| Document | Overview |
|----------|----------|
| [Getting started](docs-en/start/quick-start.md) | Quick start, an introduction to ShiniAdminTask, installation and updates, comparison with Windows Task Manager |
| [User guide](docs-en/guide/README.md) | Interface and operations, background tray and shortcuts, settings, hardware data sources and limitations |
| [Development guide](docs-en/development/README.md) | Environment and commands, builds and caches, performance baselines and measurement |
| [Architecture](docs-en/architecture/README.md) | System layers and data flow, tech stack, module responsibilities |
| [Design](docs-en/design/README.md) | Design principles, chart animation, window appearance and materials |
| [Known issues](docs-en/known-issues.md) | Known limitations of the current version |
| [Changelog](changelog/en-US.md) | Detailed changes in each release |

## 🤝 Community

[![GitHub Discussions](https://img.shields.io/badge/GitHub-Discussions-181717?logo=github&logoColor=white)](https://github.com/Shinigamy19/ShiniAdminTask/discussions) [![QQ group](https://img.shields.io/badge/QQ%20group-123456789-12B7F5?logo=qq&logoColor=white)](https://qm.qq.com/q/123456789) [![Telegram channel](https://img.shields.io/badge/Telegram-%40shiniadmintask-26A5E4?logo=telegram&logoColor=white)](https://t.me/shiniadmintask)

Ask usage questions in [GitHub Discussions](https://github.com/Shinigamy19/ShiniAdminTask/discussions/categories/q-a). Join the QQ group to report problems, suggest features, or share experiences with other users. The Telegram channel posts release updates and project news.

## 🏗️ Build from source

Prerequisites:
- Python 3.11+
- Rust `stable-x86_64-pc-windows-msvc` or `stable-aarch64-pc-windows-msvc` toolchain (for future Rust core)
- Node.js 20.x (for potential web components)
- Visual Studio Build Tools ("Desktop development with C++" workload)

Run the following commands in PowerShell from the repository root:

```powershell
.\start.bat           # development mode: Rust and resource changes rebuild and restart automatically; a failed build keeps the running instance
.\start.bat build     # release build: outputs target\release\shiniadmintask.exe
```

For code checks, packaging the installer, and cleaning caches, see the [development guide](docs-en/development/README.md).

### Linux (experimental)

The Rust core, the UI and the data layer build and run on Linux (verified on Ubuntu via WSL). Windows-only capabilities degrade gracefully: services are read from systemd, startup apps from XDG autostart, and Efficiency Mode maps to `SCHED_IDLE`.

```bash
# Rust core (from rust_core/)
cargo build --release
cp target/release/libshini_core.so ../shini_core.so

# Run from the repository root
python3 main.py

# Bundle (PyInstaller picks shini_core.so automatically)
python3 -m PyInstaller ShiniAdminTask.spec --distpath dist-linux
```

Linux deliverables are produced locally: a one-dir bundle, a Debian package and an AppImage (see `odd/tasks/linux-port.md` for the exact commands).

## 🤝 Contributing

Issues and pull requests are welcome; please read the [contributing guide](.github/contributing/CONTRIBUTING.en.md) first. Report security vulnerabilities privately as described in the [security policy](.github/SECURITY.md).

## 📄 License

PolyForm Noncommercial 1.0.0 with attribution: you may use, modify and share this project for noncommercial purposes; commercial use is not permitted, and the copyright/attribution notice must be preserved. See [LICENSE](LICENSE) and [NOTICE](NOTICE) for the full terms.

Commercial licensing: contact the copyright holder through the repository.

---

<div align="center">
<sub>Built with ❤️ by the ShiniAdminTask Team</sub>
</div>
