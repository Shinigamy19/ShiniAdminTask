#!/usr/bin/env python3
"""
Create portable ZIP distribution for ShiniAdminTask.
Creates a portable ZIP with auto-UAC elevation support.
"""

import os
import sys
import zipfile
import shutil
import subprocess
from pathlib import Path

def create_portable_zip():
    """Create portable ZIP distribution."""
    project_root = Path(__file__).parent.parent
    dist_dir = project_root / "dist" / "ShiniAdminTask"
    output_dir = project_root / "dist" / "portable"
    output_dir.mkdir(parents=True, exist_ok=True)

    version = os.environ.get("SHINI_VERSION", "1.0.0").lstrip("v")
    zip_name = f"ShiniAdminTask_v{version}_portable.zip"
    zip_path = output_dir / zip_name

    print(f"Creating portable ZIP: {zip_path}")

    # Files to include in portable distribution
    include_patterns = [
        "ShiniAdminTask.exe",
        "shini.ico",
        "assets/*",
    ]

    exclude_patterns = [
        "__pycache__",
        "*.pyc",
        "*.pyo",
        "*.pyd",
        "*.dist-info",
        "*.egg-info",
        "*.pdb",
        "*.ilk",
        "*.exp",
        "*.lib",
    ]

    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zipf:
        # Add entire dist/ShiniAdminTask folder (EXE + _internal with all dependencies)
        if dist_dir.exists():
            for file_path in dist_dir.rglob("*"):
                if file_path.is_file():
                    # Check exclude patterns
                    should_exclude = False
                    for pattern in exclude_patterns:
                        if file_path.match(pattern):
                            should_exclude = True
                            break
                    if not should_exclude:
                        arcname = file_path.relative_to(project_root / "dist")
                        zipf.write(file_path, arcname)
                        print(f"  Added: {arcname}")

        # License and attribution travel with every distribution
        for doc in ("LICENSE", "NOTICE"):
            doc_path = project_root / doc
            if doc_path.exists():
                zipf.write(doc_path, doc)
                print(f"  Added: {doc}")

        # Add portable launcher with UAC elevation
        launcher_content = '''@echo off
:: ShiniAdminTask Portable Launcher with Auto-UAC Elevation
:: This script automatically requests administrator privileges if needed

@echo off
setlocal enabledelayedexpansion

:: Check if running as administrator
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Requesting administrator privileges...
    powershell -Command "Start-Process '%~dp0ShiniAdminTask.exe' -Verb RunAs"
    exit /b
)

:: Already running as admin, launch directly
start "" "%~dp0ShiniAdminTask.exe"
'''
        zipf.writestr("launch_admin.bat", launcher_content)
        print("  Added: launch_admin.bat")

        # Add PowerShell launcher alternative
        ps_launcher = '''# ShiniAdminTask Portable Launcher (PowerShell)
# Auto-elevates if not running as administrator

$myPath = Split-Path -Parent $MyInvocation.MyCommand.Definition
$exePath = Join-Path $myPath "ShiniAdminTask.exe"

# Check if running as administrator
$currentPrincipal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
$isAdmin = $currentPrincipal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if (-not $isAdmin) {
    Write-Host "Requesting administrator privileges..."
    Start-Process -FilePath $exePath -Verb RunAs
} else {
    Start-Process -FilePath $exePath
}
'''
        zipf.writestr("launch_admin.ps1", ps_launcher)
        print("  Added: launch_admin.ps1")

    print(f"\nPortable ZIP created: {zip_path}")
    print(f"Size: {zip_path.stat().st_size / 1024 / 1024:.1f} MB")

if __name__ == "__main__":
    create_portable_zip()