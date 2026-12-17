#!/usr/bin/env python3
"""
Delta Update Generator for ShiniAdminTask Auto-Updater.
Generates bsdiff patches between versions for smaller updates.
"""

import os
import sys
import subprocess
import hashlib
import json
from pathlib import Path

def generate_delta(old_exe: Path, new_exe: Path, output_patch: Path):
    """Generate bsdiff patch between two executables."""
    try:
        # Check if bsdiff is available
        result = subprocess.run(["bsdiff", "--help"], capture_output=True)
        if result.returncode != 0:
            # Try to install bsdiff
            print("bsdiff not found, attempting to install...")
            subprocess.run(["pip", "install", "bsdiff4"], check=True)
    except Exception:
        # Fallback: copy full executable
        print("bsdiff not available, copying full executable")
        import shutil
        shutil.copy2(new_exe, old_exe.with_suffix('.new.exe'))
        return False

    try:
        result = subprocess.run([
            "bsdiff", str(old_exe), str(new_exe), str(output_patch)
        ], check=True, capture_output=True, text=True, timeout=300)
        return True
    except subprocess.CalledProcessError as e:
        print(f"bsdiff failed: {e.stderr}")
        return False
    except Exception as e:
        print(f"Delta generation failed: {e}")
        return False

def apply_delta(old_exe: Path, patch_file: Path, new_exe: Path):
    """Apply bsdiff patch to generate new executable."""
    try:
        result = subprocess.run([
            "bspatch", str(old_exe), str(new_exe), str(patch_file)
        ], check=True, capture_output=True, text=True, timeout=300)
        return True
    except Exception as e:
        print(f"Patch application failed: {e}")
        return False

def compute_sha256(filepath: Path) -> str:
    """Compute SHA256 hash of file."""
    sha256 = hashlib.sha256()
    with open(filepath, 'rb') as f:
        for chunk in iter(lambda: f.read(8192), b''):
            sha256.update(chunk)
    return sha256.hexdigest()

def create_update_manifest(old_version: str, new_version: str, old_exe: Path, new_exe: Path, output_dir: Path):
    """Create update manifest with delta patch."""
    output_dir.mkdir(parents=True, exist_ok=True)

    patch_file = output_dir / f"shiniadmintask_{old_version}_to_{new_version}.patch"
    manifest_file = output_dir / f"update_{old_version}_to_{new_version}.json"

    print(f"Generating delta patch from {old_version} to {new_version}...")

    success = generate_delta(old_exe, new_exe, patch_file)
    if not success:
        # Fallback: full executable
        print("Delta generation failed, using full executable")
        import shutil
        full_exe = output_dir / f"ShiniAdminTask_{new_version}_full.exe"
        shutil.copy2(new_exe, full_exe)
        patch_file = full_exe
        patch_type = "full"
    else:
        patch_type = "delta"

    old_sha = compute_sha256(old_exe)
    new_sha = compute_sha256(new_exe)
    patch_sha = compute_sha256(patch_file)
    patch_size = os.path.getsize(patch_file)

    manifest = {
        "from_version": old_version,
        "to_version": new_version,
        "patch_type": patch_type,
        "patch_file": patch_file.name,
        "patch_sha256": patch_sha,
        "patch_size": patch_size,
        "old_exe_sha256": old_sha,
        "new_exe_sha256": new_sha,
        "release_date": datetime.now().isoformat(),
        "download_url": f"https://github.com/ShiniAdminTask/ShiniAdminTask/releases/download/v{new_version}/{patch_file.name}",
        "changelog_url": f"https://github.com/ShiniAdminTask/ShiniAdminTask/releases/tag/v{new_version}",
    }

    with open(manifest_file, 'w') as f:
        json.dump(manifest, f, indent=2)

    print(f"Update manifest created: {manifest_file}")
    print(f"Patch type: {patch_type}")
    print(f"Patch size: {patch_size / 1024:.1f} KB")
    print(f"Reduction: {(1 - patch_size / os.path.getsize(new_exe)) * 100:.1f}%")

    return manifest_file

if __name__ == "__main__":
    import argparse
    from datetime import datetime
    import hashlib

    parser = argparse.ArgumentParser(description="Generate delta update for ShiniAdminTask")
    parser.add_argument("old_exe", help="Path to old executable")
    parser.add_argument("new_exe", help="Path to new executable")
    parser.add_argument("old_version", help="Old version string")
    parser.add_argument("new_version", help="New version string")
    parser.add_argument("-o", "--output", default="dist/updates", help="Output directory")

    args = parser.parse_args()

    old_exe = Path(args.old_exe)
    new_exe = Path(args.new_exe)
    output_dir = Path(args.output)

    if not old_exe.exists():
        print(f"Error: Old executable not found: {old_exe}")
        sys.exit(1)
    if not new_exe.exists():
        print(f"Error: New executable not found: {new_exe}")
        sys.exit(1)

    manifest = create_update_manifest(args.old_version, args.new_version, old_exe, new_exe, Path(args.output))
    print(f"Update manifest created: {manifest}")

PY