# Publishing ShiniAdminTask

Checklist and reference for making this repository public and shipping releases.
Everything here was verified locally on Windows and Linux (WSL) before writing it.

## 1. License

- **Project license**: PolyForm Noncommercial 1.0.0 (`LICENSE`) with the
  `Required Notice` attribution line. Noncommercial use, modification and
  sharing are allowed; commercial use needs a separate agreement.
- **Attribution**: preserved through the `Required Notice` mechanism plus the
  guidelines in `NOTICE`. Every distribution must carry `LICENSE` and
  `NOTICE` (the portable ZIP includes both automatically).
- **PyQt6 caveat**: PyQt6 is GPL-3.0 or commercial (Riverbank). A public binary
  that links it must satisfy the GPL or be covered by a commercial PyQt
  license; this project's noncommercial license does not replace that.
  Resolve it (buy PyQt, publish under GPL, or migrate to PySide6/LGPL) before
  publishing binaries.
- This is engineering documentation, not legal advice: have a lawyer review
  the terms before a public launch.
- If third parties already contributed under another license, their consent is
  needed to relicense their code.

## 2. Repository identity

- URL used across the project: `https://github.com/Shinigamy19/ShiniAdminTask`.
- Update it everywhere if the owner/name changes:
  `rg -n "Shinigamy19/ShiniAdminTask" README.md packaging rust_core docs* .github`.
- Suggested GitHub description: *Windows-first task manager with a Rust core
  and a PyQt6 UI; runs on Linux too.*
- Suggested topics: `task-manager`, `python`, `rust`, `pyqt6`, `windows`,
  `linux`, `process-monitor`, `performance`.

## 3. What must never be committed

`.gitignore` already covers these; keep it that way:

- build output: `dist/`, `build/`, `rust_core/target/`, `*.spec` artifacts
- native core: `shini_core.pyd`, `shini_core.so`
- local data: `shini_history.db*`, `shini_error.log`, `.pytest_cache/`,
  `__pycache__/`, `.venv/`, `.atl/`, `ui_check.png`
- secrets: `.env`, tokens, signing certificates

Check with `git status --short` and `git ls-files | rg -i "dist|\.db|\.log|\.pyd|\.so"`
before the first push.

## 4. Versioning

- Single source of truth today: `version = "1.0.0"` in
  `packaging/create_portable.py`, the README/package manifests, and the release
  tag `vX.Y.Z`. Keep them in sync (a future task is to read one version file).
- Tag format: `vMAJOR.MINOR.PATCH`. Tags trigger the release workflow.

## 5. Build commands (verified)

### Windows

```powershell
# Rust core
cd rust_core
cargo build --release
Copy-Item target\release\shini_core.dll ..\shini_core.pyd -Force
cd ..

# Tests
python -m pytest tests/ -q

# Bundle + portable ZIP
python -m PyInstaller ShiniAdminTask.spec --clean -y
python packaging\create_portable.py
```

### Linux (WSL/Ubuntu)

```bash
# Rust core
cd rust_core
cargo build --release
cp target/release/libshini_core.so ../shini_core.so
cd ..

# App (needs PyQt6 + psutil installed)
python3 -m pytest tests/ -q
python3 main.py

# Bundle, Debian package and AppImage
python3 -m PyInstaller ShiniAdminTask.spec --distpath dist-linux
# then package the one-dir bundle with dpkg-deb / appimagetool
```

The Linux port status and exact packaging scripts are documented in
`odd/tasks/linux-port.md`.

## 6. Release workflow

`.github/workflows/build-and-release.yml` builds on `windows-latest` when a
`v*` tag is pushed (or manually via `workflow_dispatch` with a version) and
attaches the artifacts to a GitHub Release.

Before the first release:

1. Push the repository (`git remote add origin ...` then `git push -u origin main`).
2. Enable Actions under Settings → Actions.
3. Create the tag: `git tag v1.0.0 && git push origin v1.0.0`.
4. Confirm the release job produced `ShiniAdminTask_v1.0.0_x64.exe`,
   `ShiniAdminTask_v1.0.0_portable.zip` and `SHA256SUMS.txt`.

Linux artifacts (`.deb`, AppImage) are built separately; attach them to the
same release manually or extend the workflow.

## 7. Pre-release checklist

- [ ] `python -m pytest tests/ -q` green on Windows
- [ ] `python -m pytest tests/ -q` green on Linux (WSL)
- [ ] `cargo build --release` green on both platforms
- [ ] app starts from source and from the built EXE/bundle
- [ ] `LICENSE` and `NOTICE` included in the portable ZIP and the `.deb`
- [ ] `git status` clean of generated files
- [ ] README badges/screenshots reflect the current UI
- [ ] release notes describe user-visible changes

## 8. GitHub settings worth enabling

- Branch protection on `main` (require PR + passing tests).
- Issues, Discussions and Security advisories.
- Private vulnerability reporting (`SECURITY.md` already points to it).
- Dependabot for `pip`, `cargo` and `github-actions`.
- Release assets retention and a `CHANGELOG.md`.
