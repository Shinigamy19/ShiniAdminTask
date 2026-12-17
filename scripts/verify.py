"""Grouped verification for ShiniAdminTask, modeled on Argus's `pnpm verify`.

Runs the smallest sufficient checks for the files changed in the workspace
(or the files passed as arguments):

- rust_core/**  -> cargo build --release + core contract tests
- core/ or ui/  -> py_compile + full test suite
- tests/**      -> full test suite
- docs only     -> nothing to run

Usage:
    python scripts/verify.py [files...]      # verify (auto-detects changes)
    python scripts/verify.py --plan          # list what would run
"""

from __future__ import annotations

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()


def changed_files() -> list[str]:
    out = _git("status", "--porcelain")
    files = []
    for line in out.splitlines():
        status, path = line[:2], line[3:].strip().strip('"')
        if status in ("??",):
            files.append(path)
        elif path and not status.startswith("!"):
            files.append(path)
    return [f for f in files if os.path.exists(os.path.join(ROOT, f))]


def build_checks(files: list[str]) -> list[tuple[str, list[str]]]:
    """Map changed files to (label, command) checks."""
    venv = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
    py = venv if os.path.exists(venv) else sys.executable
    checks: list[tuple[str, list[str]]] = []

    paths = " ".join(files)
    rust_touched = "rust_core/" in paths
    python_touched = any(
        f.startswith(("core/", "ui/", "tests/", "main")) and f.endswith(".py")
        for f in files
    )

    if any(f.endswith(".rs") or f == "rust_core/Cargo.toml" for f in files):
        rust_touched = True

    if rust_touched:
        checks.append(
            (
                "cargo build --release",
                [
                    "cargo",
                    "build",
                    "--release",
                ],
            )
        )
    if rust_touched or python_touched:
        checks.append(("pytest tests/", [py, "-m", "pytest", "tests/", "-q"]))

    for f in files:
        if f.endswith(".py") and not f.startswith("rust_core"):
            checks.append((f"py_compile {f}", [py, "-m", "py_compile", f]))

    if not checks:
        checks.append(("no code changed - nothing to run", []))
    return checks


def _rustup_home_candidates() -> list[str]:
    cands = []
    env_home = os.environ.get("RUSTUP_HOME")
    if env_home:
        cands.append(env_home)
    cands.append(os.path.join(os.path.expanduser("~"), ".rustup"))
    # Agent shells may redirect HOME/USERPROFILE to a sandbox dir; the repo
    # checkout usually lives under the real user profile, so probe ancestors.
    probe = os.path.dirname(ROOT)
    for _ in range(6):
        cands.append(os.path.join(probe, ".rustup"))
        probe = os.path.dirname(probe)
    for candidate in list(cands):
        if os.path.isdir(os.path.join(candidate, "toolchains")):
            return [candidate]
    return cands


def _cargo_env() -> dict[str, str]:
    """Session-proof env: rustup proxies may be broken in agent shells."""
    env = dict(os.environ)
    for candidate in _rustup_home_candidates():
        if os.path.isdir(os.path.join(candidate, "toolchains")):
            env["RUSTUP_HOME"] = candidate
            break
    env.setdefault("RUSTUP_HOME", os.path.join(os.path.expanduser("~"), ".rustup"))
    env.setdefault("CARGO_HOME", os.path.join(os.path.expanduser("~"), ".cargo"))
    toolchain_bin = os.path.join(
        env["RUSTUP_HOME"], "toolchains", env.get("TOOLCHAIN", "stable-x86_64-pc-windows-msvc"), "bin"
    )
    if os.path.isdir(toolchain_bin):
        env["PATH"] = toolchain_bin + os.pathsep + env["PATH"]
    return env


def _cargo_exe(env: dict[str, str]) -> str:
    """Full path to cargo: CreateProcess resolves with the parent's PATH, so
    prepending to the child env's PATH is not enough."""
    toolchain_bin = os.path.join(
        env["RUSTUP_HOME"], "toolchains", env.get("TOOLCHAIN", "stable-x86_64-pc-windows-msvc"), "bin"
    )
    exe = os.path.join(toolchain_bin, "cargo.exe")
    if os.path.isfile(exe):
        return exe
    return "cargo"


def main() -> int:
    args = sys.argv[1:]
    plan_only = "--plan" in args
    files = [a for a in args if not a.startswith("--")]
    if not files:
        files = changed_files()
    if not files:
        files = [f for f in _git("diff", "--name-only", "HEAD~5").splitlines() if f]
        print("No uncommitted changes; verifying recent commits' files.")

    checks = build_checks(files)
    print(f"Files: {len(files)}")
    for f in files[:20]:
        print(f"  {f}")
    if plan_only:
        print("\nPlan:")
        for label, cmd in checks:
            print(f"  {label}" + (f"  ({' '.join(cmd)})" if cmd else ""))
        return 0

    failed = 0
    for label, cmd in checks:
        if not cmd:
            print(f"[skip] {label}")
            continue
        print(f"[run ] {label}")
        env = None
        cmd_run = cmd
        cwd_run = ROOT
        if cmd[0] == "cargo":
            env = _cargo_env()
            cmd_run = [_cargo_exe(env), *cmd[1:]]
            cwd_run = os.path.join(ROOT, "rust_core")
        result = subprocess.run(cmd_run, cwd=cwd_run, env=env)
        if result.returncode != 0:
            failed += 1
            print(f"[FAIL] {label}")
    print(f"\n{'FAILED' if failed else 'OK'}: {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
