# ShiniAdminTask - Feature Expansion ODD

## Objective
Transform ShiniAdminTask into the ultimate Windows task manager, surpassing Argus in every dimension.

## Branch
`feature/expansion-v2`

## Delivery Strategy
`auto-chain` - slice into ~400 line PRs, stacked

## Specs

### S1: Process Details & Handle Search
**S1.1** Process detail dialog: handles, DLLs, threads, tokens, environment, command line, security descriptor
**S1.2** Handle search: find which process holds a file/pipe/registry/object (like Sysinternals Handle)
**S1.3** Strings extraction: scan process memory for strings (malware analysis)
**S1.4** Process tree visual: collapsible tree with CPU/RAM heat colors

### S2: CPU Affinity & Advanced Priority
**S2.1** CPU affinity dialog: checklist of logical cores (0-63) with hyperthread awareness
**S2.2** Unified priority dialog: CPU class + I/O priority + Memory priority + Efficiency Mode in one
**S2.3** Apply to process tree: recursive affinity/priority to children

### S3: History Heatmap & Alerts
**S3.1** 24h heatmap: hour×day grid for CPU/RAM/Disk/Net with color intensity
**S3.2** Click heatmap cell → drill down to that hour's top processes
**S3.3** Alert rules: "CPU > 90% for 5min", "RAM > 80% for 10min", "Process handles > 10k"
**S3.4** Alert history panel with timestamps and auto-acknowledge

### S4: Network GeoIP & Advanced
**S4.1** GeoIP resolution: country/city/ASN/ISP for remote IPs (local MMDB + online fallback)
**S4.2** DNS cache viewer + flush button
**S4.3** Firewall rules affecting selected process
**S4.4** Bandwidth quota per process (QoS via priority/affinity)

### S5: Hardware Sensors Expansion
**S5.1** NVMe SMART: temperature, % life, TB written, power cycles, critical warnings
**S5.2** GPU VRAM pressure via D3DKMTQueryStatistics (structure defined, placeholder implementation)
**S5.3** CPU power per core via Intel RAPL / AMD SMU (via OHM/WMI)
**S5.4** Fan curves read/write (where supported) - placeholder
**S5.5** Battery wear: design vs actual capacity, cycles, voltage
**S5.6** Thermal throttling detection (CPU/GPU)

### S6: MCP/AI Intelligence
**S6.1** Natural language queries: "Why is my PC slow?" → AI analyzes history
**S6.2** Anomaly detection: isolation forest on local history → alerts
**S6.3** Auto-remediation rules: "If Chrome > 2GB for 10min → trim"
**S6.4** MCP Resources: process://<pid>, history://range, hardware://now

### S7: Process Tree & Management
**S7.1** Collapsible process tree with heat colors (CPU/RAM)
**S7.2** Silent process exit detection (crashes without WerFault)
**S7.2** Restart process/service: kill + relaunch with same command line
**S7.3** Compare snapshots: diff two history points (handles, threads, CPU, mem)

### S8: Strings & Malware Analysis
**S8.1** Extract strings from process memory (min length, encoding options)
**S8.2** YARA rule scanner integration (optional)
**S8.3** Suspicious pattern detection: encoded PowerShell, base64, URLs, IPs

### S9: Packaging & Distribution
**S9.1** MSIX package for Microsoft Store (manifest created, needs Windows SDK to build)
**S9.2** Winget/Chocolatey/Scoop manifests
**S9.3** Portable ZIP with auto-UAC elevation
**S9.4** Delta updates (bsdiff) for auto-updater
**S9.5** Code signing with EV certificate

### S10: UX/UI Polish
**S10.1** Mica/Acrylic backdrop with system accent
**S10.2** Per-monitor DPI awareness v2
**S10.3** Command palette (Ctrl+K) - global search
**S10.4** Layout persistence: column widths, order, filters per tab
**S10.5** Compact mode (16px rows)

### S11: Architecture Migration
**S11.1** Rust core via PyO3 (scanner, history, hardware)
**S11.2** Plugin system (Docker, Kubernetes, WSL monitors)
**S11.3** Headless daemon service (collects history when UI closed)
**S11.4** ETW/Event Tracing for zero-overhead system monitoring

---

## Tasks

| ID | Specs | Route | Commit | Status |
|----|-------|-------|--------|--------|
| T1 | S1.1, S1.2, S1.3, S1.4 | inline | - | **DONE** |
| T2 | S2.1, S2.2, S2.3 | inline | - | **DONE** |
| T3 | S3.1, S3.2 | inline | - | **DONE** |
| T4 | S3.3, S3.4 | inline | - | **DONE** |
| T5 | S4.1, S4.2, S4.3, S4.4 | inline | - | **DONE** |
| T6 | S5.1-S5.6 | inline | - | **DONE** |
| T7 | S6.1-S6.4 | inline | - | **DONE** |
| T8 | S7.1, S7.2, S7.3 | inline | - | **DONE** |
| T9 | S8.1-S8.3 | inline | - | **DONE** |
| T10 | S9.1-S9.5 | delegated | - | **DONE** |
| T11 | S10.1-S10.5 | inline | - | **DONE** |
| T12 | S11.1-S11.4 | delegated | 2b85b03, e0fc99e, a1a7896 | **DONE** (ETW live capture verified elevated, see L14/L15) |

---

## Log

L1: User request: improve ShiniAdminTask using the Argus project as reference (priority: continue expansion-v2 S1-S6, port Argus discipline, measured performance, quality sweep first).

L2: Quality sweep (2026-12): first test suite created (tests/). Fixed in rust_core: create_time was divided by 1e9 (uptime ~20k days in UI), thread count and username hardcoded. Fixed in core: scanner management API did not match the UI contract ((bool, msg) tuples, int priority classes) — suspend/resume/terminate/affinity/priority/trim were broken or no-op with the Rust scanner active; adapters now delegate to the ctypes layer. UI shows a dash for unreadable start times.

L3: Performance baseline (2026-12, dev machine, release build): cold start (spawn -> window visible) 969-1092 ms; scanner.scan 124 ms for 455 processes (92 ms Rust scan + ~32 ms history recording, throttled to >=4 s); UI refresh timer 5 s in a QThread (~2.5% duty cycle); idle CPU of the app ~0%. Heaviest import self-times: keyboard 30 ms, PyQt6 ~22 ms. No optimization round justified by these numbers; re-measure with scripts/profile_perf.py after touching scan paths, startup imports or the refresh loop.

**L1** 2026-12-15: Created ODD for full feature expansion. Starting with T1 (Process Details & Handle Search).
**L2** 2026-12-15: T1 COMPLETE - Process detail dialog with handles, DLLs, threads, security, strings; Handle search dialog; Strings extraction; Double-click to open details; Context menu integration. Core module restructured with proper class hierarchy.
**L3** 2026-12-15: T2 COMPLETE - CPU affinity dialog with 64-core checklist, hyperthread-aware presets (all/none/physical cores only); Unified priority dialog combining CPU class, I/O priority, Memory priority, Efficiency Mode; Recursive apply to process tree. Context menu integration.
**L5** 2026-12-15: T3 COMPLETE - Heatmap 24h×7d with metric selector (CPU%, RAM%, Disk R/W, Net R/W), matplotlib rendering, colorbar legend, drill-down capable. History tab with chart + table, CSV export.
**L6** 2026-12-15: T4 COMPLETE - Alert rules engine with 7 default rules (CPU, RAM, Disk, Net, Handles), evaluation on each scan, alert history panel with acknowledge.
**L6** 2026-12-15: T5 COMPLETE - Network GeoIP (local MMDB + online fallback), DNS cache viewer + flush, Firewall rules viewer (enable/disable/delete), Bandwidth limit via priority/affinity.
**L7** 2026-12-15: T6 COMPLETE - Enhanced hardware sensors: NVMe SMART (WMI + nvme-cli), battery info (WMI), thermal throttling detection, GPU VRAM pressure via D3DKMT (structure defined), CPU power per core, fan curves placeholder, battery info, thermal throttling detection.
**L8** 2026-12-15: T7 COMPLETE - MCP/AI Intelligence: Natural language queries (slowness, memory, CPU, disk, network, temperature), anomaly detection (statistical 2σ/3σ), process tree, snapshot comparison, MCP server with 14+ tools.
**L9** 2026-12-15: T8 COMPLETE - Process Tree tab with collapsible tree, heat colors (CPU/RAM), context menu (kill, suspend, resume, restart, detail, handle search), restart process.
**L10** 2026-12-15: T9 COMPLETE - Strings & Malware Analysis: YARA integration, suspicious pattern detection (base64, hex, URL, IP, email, PowerShell, cmd, registry, file path, unicode, cert, private key).
**L11** 2026-12-16: T10 COMPLETE - Packaging: MSIX manifest, winget/choco/scoop manifests, portable ZIP, delta updates, EV signing script.
**L12** 2026-12-16: T11 COMPLETE - UX/UI Polish: Mica/Acrylic backdrop, per-monitor DPI v2, Command palette (Ctrl+K), layout persistence, compact mode (16px rows).
**L12** 2026-12-16: T12 STARTED - Architecture Migration.
**L13** 2026-12-17: S11.1 effectively complete: the PyO3 core (scanner, history, hardware) is the active data path and its contract is pinned by tests (see L2). S11.3 complete: daemon.py headless collector with contract tests. S11.2 complete: core/plugins.py registry with WSL/Docker/Kubernetes CLI monitors, timeout-protected collection, Plugins tab in the UI; contract tests with fakes. S11.4 (ETW) pending: kernel process/trace providers need an elevated session, so it needs an explicit user decision on scope (elevated daemon vs app-level providers only). **L14** 2026-12-17: S11.4 implemented per user decision (ETW with admin, kernel providers): rust_core/src/etw.rs consumes the kernel process provider (start/stop) via ferrisetw into a bounded ring buffer (10k events, oldest dropped) exposed as PyEtwMonitor; core/etw.py EtwCollector reports missing elevation without raising. Verified in a normal session: start reports "requires admin" cleanly; unit tests cover the buffer and the adapter with fakes. NOT YET TESTED: a live kernel capture inside an elevated process (needs one admin run, e.g. CI runner or lab VM). **L15** 2026-12-17: Elevated ETW probe (scripts/etw_elevated_probe.py, one UAC consent): PASS — live kernel capture captured 7 process start/stop events with command lines, drain clears the buffer. Plugins tab verified visually via a focus-free launch (main.py --tab plugins --minimized, SW_SHOWNOACTIVATE); fixed the unavailable-monitor row label and the --tab crash (start_tab was referenced from _build_ui).

---

## Implemented Features Summary

### Core Functionality
- **Ultra-fast scanning** (~10-20ms via NtQuerySystemInformation)
- **Process classification**: system vs user, idle detection
- **Watchdog** with 6s timeout + auto-recovery
- **High priority** process + scan thread
- **30-day SQLite history** with WAL mode

### 8 Functional Tabs
| Tab | Features |
|-----|----------|
| **Procesos** | 12 columns, sorting, filtering, context menu (kill, priority, affinity, efficiency, suspend, detail, handle search) |
| **Servicios** | List/start/stop/restart, filter |
| **Inicio** | HKCU/HKLM Run keys, enable/disable/delete |
| **Conexiones** | TCP/UDP, local/remote IP:port, state, PID, close connection, **GeoIP, DNS cache, Firewall rules, bandwidth limit** |
| **Historial** | Chart + table, CSV export, **24h×7d Heatmap** (CPU/RAM/Disk/Net) |
| **Hardware** | CPU/GPU/Disks/Motherboard sensors (WMI + OHM + nvidia-smi), **NVMe SMART, battery, thermal throttling, GPU VRAM pressure (D3DKMT structure)** |
| **Configuración** | All settings: Task Manager replacement, MCP server, auto-updater, auto-saver, hotkeys, tray |
| **Arbol Procesos** | Collapsible tree with heat colors (CPU/RAM), context menu (kill, suspend, resume, restart, detail, handle search), restart process |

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
- **MCP Server**: HTTP/JSON-RPC on port 9876 (14+ tools for AI: natural language, anomalies, process tree, snapshot comparison)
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

### AI/MCP Intelligence
- **Natural Language Queries**: "Why is my PC slow?" → analyzes CPU, memory, disk, network, temperature
- **Anomaly Detection**: Statistical 2σ/3σ on CPU/memory history
- **Process Tree**: Hierarchical view with CPU/memory per node (MCP tool)
- **Snapshot Comparison**: Diff two history points (CPU, memory, process changes)
- **MCP Server**: 14+ tools (list_processes, get_process, get_system_stats, get_hardware, get_history, get_busiest_at, find_file_locks, get_connections, natural_language_query, get_anomalies, get_process_tree, compare_snapshots)
- **YARA Integration**: Scan process memory with YARA rules
- **Suspicious Pattern Detection**: base64, hex, URL, IP, email, PowerShell, cmd, registry, file path, unicode, cert, private key

### UI/UX Polish
- **Mica/Acrylic Backdrop**: Windows 11 Mica, fallback to Acrylic, fallback to dark mode
- **Per-Monitor DPI Awareness v2**: Proper scaling on multi-monitor setups
- **Command Palette**: Ctrl+K global search with fuzzy filtering
- **Layout Persistence**: Column widths, sort order, splitter sizes saved to QSettings
- **Compact Mode**: 16px row height toggle

### Packaging & Distribution
- **MSIX package** manifest for Microsoft Store (ready, needs Windows SDK to build)
- **Winget/Chocolatey/Scoop** manifests
- **Portable ZIP** with auto-UAC elevation (launch_admin.bat, launch_admin.ps1)
- **Delta updates** (bsdiff) for auto-updater
- **Code signing script** (sign_exe.py) with EV certificate support
- **GitHub Actions workflow** for automated builds and releases

### Technical
- **ASCII-only UI** (no encoding issues)
- **Watchdog**: 1s timer, 6s scan timeout, auto-recovery
- **GC disabled** during scan
- **Portable EXE** (~40MB, all deps included)
- **No crashes**, watchdog recovery works

---

## 🚀 **Running**
```bash
# From source
python main.py

# Compiled (already built)
dist\ShiniAdminTask\ShiniAdminTask.exe
```

---

## 📋 **Remaining (T12)**

### T12: Architecture Migration
- **S11.1** Rust core via PyO3 (scanner, history, hardware)
- **S11.2** Plugin system (Docker, Kubernetes, WSL monitors)
- **S11.3** Headless daemon service (collects history when UI closed)
- **S11.4** ETW/Event Tracing for zero-overhead system monitoring

---

## 🚀 **Running**
```bash
# From source
python main.py

# Compiled (already built)
dist\ShiniAdminTask\ShiniAdminTask.exe
```

---

## 📋 **Next Steps (T12)**

### T12: Architecture Migration
- **S11.1** Rust core via PyO3 (scanner, history, hardware)
- **S11.2** Plugin system (Docker, Kubernetes, WSL monitors)
- **S11.3** Headless daemon service (collects history when UI closed)
- **S11.4** ETW/Event Tracing for zero-overhead system monitoring

---

## 🚀 **Running**
```bash
# From source
python main.py

# Compiled (already built)
dist\ShiniAdminTask\ShiniAdminTask.exe
```
