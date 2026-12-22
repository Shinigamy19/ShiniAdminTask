# Linux compatibility port

Feature: make ShiniAdminTask build and run on Linux while keeping Windows behavior unchanged.
Branch: work-in-progress (no branch created yet)
Delivery: ask-on-risk (default)
Test runner: `python -m pytest tests/` (Windows) and the same inside WSL Ubuntu for Linux.

## Specs

S1. The Rust core (`rust_core`) must compile for Linux (`x86_64-unknown-linux-gnu`) and for Windows.
    - Windows-only crates (`windows`, `ntapi`, `ferrisetw`) must be target-scoped in `Cargo.toml`.
    - Windows-only API code must be behind `#[cfg(windows)]` with a Linux fallback based on `sysinfo`/`/proc`.
    - Process scanning, thread counts, username/executable path and CPU/memory rates must work on Linux.

S2. The Python layer must import and start on Linux.
    - `core/processes.py`, `core/etw.py`, `ui/main_window.py` and `main.py` must guard Windows-only imports and calls with a platform check.
    - A failed platform feature must degrade gracefully (disabled control or empty data), never crash the app.
    - The UI must stay PyQt6 and keep the existing Spanish strings.

S3. Packaging for Linux.
    - `shini_core` builds as `.so` (PyInstaller spec must accept both `.pyd` and `.so`).
    - Provide a Linux build/run path documented in `README` or the feature doc (PyInstaller one-dir plus AppImage/.deb as later tasks).

S4. No Windows regressions.
    - `cargo build --release` in `rust_core` still succeeds on Windows and `shini_core.pyd` keeps loading.
    - `python -m pytest tests/` still passes on Windows.
    - The Windows EXE still builds and starts.

S5. Verification evidence per task is recorded in `## Tasks` and the `## Log`.

## Tasks

| ID | Specs | Task | Route | Status |
|----|-------|------|-------|--------|
| T1 | S1 | Target-scope Windows crates in `Cargo.toml`; cfg-gate Windows API code in `rust_core/src`; Linux fallbacks | inline | done |
| T2 | S1 | Verify Rust core builds in WSL Ubuntu (temporary toolchain under `/tmp`) and on Windows | inline | done |
| T3 | S2 | Platform layer: guard Windows imports/calls in `core/processes.py` and `core/etw.py` | inline | done |
| T4 | S2 | Guard Windows-specific UI wiring in `ui/main_window.py` and `main.py` | inline | done |
| T5 | S2 | Verify app starts on Linux (offscreen PyQt6) and on Windows | inline | done |
| T6 | S3 | Packaging: spec `.so` support, Linux build path documented | inline | done |
| T7 | S2 | Linux services via systemd (list + start/stop/restart) | inline | done |
| T8 | S2 | Linux startup apps via autostart | inline | done |
| T9 | S1 | Linux CPU affinity (`sched_setaffinity`) | inline | done |
| T10 | S1 | Linux Efficiency Mode analogue (`SCHED_IDLE`) | inline | done (off needs privileges) |
| T11 | S3 | AppImage packaging | inline | done |

## Log

L1. User request (verbatim): "Si hacelo" (accepting the offer to plan/start the Linux port: "fase 1: build Linux + scan + UI + historial; fase 2: servicios/startup; fase 3: paridad avanzada" o empezar por la capa de plataforma).

L2. Mirror pending: Engram is unavailable in this session (runtime session not resolvable), so the feature document lives only in `odd/tasks/linux-port.md`.

L3. Environment: WSL Ubuntu (resolute, Python 3.14.4, GCC 15) with network. No rustc and no sudo in WSL; installed a temporary Rust toolchain under `/tmp/rustup` + `/tmp/cargo`, extracted Python headers from downloaded `.deb`s into `/tmp/pyroot` and configured pyo3 cross mode (`PYO3_CROSS=1`, `PYO3_CROSS_LIB_DIR=/tmp/pysysroot`, `PYO3_CROSS_PYTHON_VERSION=3.14`). Nothing was installed into the user's WSL environment.

L4. T1: `Cargo.toml` now target-scopes `windows`, `ntapi` and `ferrisetw` to `cfg(windows)` and adds `libc` for `cfg(unix)`. `error.rs` gates its Windows variant; `lib.rs` gates the ETW module/class; `process.rs` gained Unix implementations: thread counts via sysinfo `tasks()` with `/proc/<pid>/task` fallback, usernames via `/proc/<pid>/status` + `/etc/passwd` cache, `kill` and `set_priority` via libc, `set_affinity`/`set_efficiency_mode` return `false` (later phases).

L5. T2 evidence: Windows `cargo build --release` succeeds and `shini_core.pyd` loads; Linux `cargo build --release` in WSL produced `libshini_core.so` (2.9 MB) and a smoke run scanned 82 processes, resolved 82 usernames, counted threads for the calling process (21), set priority and killed a child (`sleep 30` exited with -9).

L6. T5 evidence: full app ran on Linux offscreen (PyQt6 6.12 and psutil 7.2 extracted as wheels into `/tmp/shini-deps`): `MainWindow` in 0.29s, all 11 tabs built and a refresh scanned 105 processes. Services tab now reports "Servicios de Windows no disponibles en esta plataforma" instead of a warning dialog.

L7. T6: `ShiniAdminTask.spec` selects `shini_core.pyd` on Windows and `shini_core.so` on Linux (and drops the Windows icon on other platforms).

L8. T6 done: Linux one-dir bundle built in WSL with PyInstaller 6.22 (wheels extracted into `/tmp/shini-deps`, no pip/sudo) and runs 10s offscreen. A `.deb` was built with `dpkg-deb --root-owner-group` (49 MB, `/opt/shiniadmintask` + `shiniadmintask.desktop` + icon + `usr/bin` symlink), extracted and smoke-run successfully; the artifact is at `dist/linux/shiniadmintask_1.0.0_amd64.deb`.

L9. T7 done: on Linux the services tab now lists systemd units (`systemctl list-units` + `list-unit-files` for enabled state) and start/stop/restart runs `systemctl <verb> <unit>`, reporting permission errors. Verified in WSL: 127 real units listed with descriptions/states, and with a fake `systemctl` in `PATH` the parsed rows matched exactly. Fixed a pre-existing bug found on the way: sorting was enabled while inserting rows into the services table, so Qt reordered rows mid-write and mixed columns; it is now disabled during population (Windows path included).

L10. T8 done: on Linux the startup tab lists `~/.config/autostart` and `/etc/xdg/autostart` entries (Name, Exec, path, Enabled/Disabled honoring `Hidden` and `X-GNOME-Autostart-enabled`, User/System). Enable/disable rewrite the desktop entry; system entries are handled through a user override copy; delete only removes user files. Verified in WSL with a fake HOME: 5 entries listed (test + real system ones), disable wrote `Hidden=true`, enable wrote `Hidden=false`, delete removed the file. The same sorting-during-populate fix was applied to this table.

L11. T9/T10: affinity now uses `sched_setaffinity` with a `cpu_set_t`-compatible 16x u64 bitmap built by hand (libc does not export the CPU_SET macros), and Efficiency Mode maps to `SCHED_IDLE` on / `SCHED_OTHER` off. Verified in WSL against a child process: mask `0b1` gave `Cpus_allowed_list: 0`, `0b11` gave `0-1`, efficiency ON switched the policy to `SCHED_IDLE`, kill and below-normal priority worked. Known Linux limitation: switching a process back from `SCHED_IDLE` to `SCHED_OTHER` and negative nice values require CAP_SYS_NICE, so those return a permission error unprivileged (the UI reports it).

L12. Fixed a latent QThread lifetime bug found while smoke-running the Linux package: `ScanWorker`/`PluginsLoader` declare their own `finished` signal emitted inside `run()`, and the slot dropped the last reference to the thread, so Qt aborted with "QThread: Destroyed while thread is still running" (deterministic on Linux, racy on Windows). The slots now `wait(2000)` for the thread before releasing it. Verified: the extracted `.deb` app runs again, Windows 25 tests pass, EXE and portable rebuilt.

L13. T11 done: AppImage built with appimagetool (extracted-and-run, no FUSE needed) from an AppDir containing the one-dir bundle, `AppRun`, desktop entry and icon. Output `ShiniAdminTask-1.0.0-x86_64.AppImage` (60 MB) verified by running its content offscreen for 8s; copied to `dist/linux/` next to the `.deb`. README gained a short "Linux (experimental)" build section.




 Remaining: build the Linux bundle (PyInstaller in WSL) and add AppImage/.deb.

