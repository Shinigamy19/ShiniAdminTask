#!/usr/bin/env python3
"""
Code Signing Script for ShiniAdminTask.
Signs executables with EV certificate using signtool.
"""

import os
import sys
import subprocess
import argparse
from pathlib import Path

def sign_file(filepath: Path, cert_thumbprint: str, timestamp_url: str = "http://timestamp.digicert.com",
              description: str = "ShiniAdminTask", description_url: str = "https://github.com/ShiniAdminTask"):
    """Sign a file with EV certificate using signtool."""
    cmd = [
        "signtool", "sign",
        "/sha1", cert_thumbprint,
        "/tr", timestamp_url,
        "/td", "sha256",
        "/fd", "sha256",
        "/d", description,
        "/du", description_url,
        "/v",
        str(filepath)
    ]

    try:
        result = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=120)
        print(f"Successfully signed: {filepath}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"Signing failed for {filepath}: {e.stderr}")
        return False

def verify_signature(filepath: Path):
    """Verify signature of a file."""
    cmd = ["signtool", "verify", "/pa", "/v", str(filepath)]
    try:
        result = subprocess.run(cmd, check=True, capture_output=True, text=True)
        print(f"Verification successful: {filepath}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"Verification failed: {e.stderr}")
        return False

def sign_distribution(dist_dir: Path, cert_thumbprint: str):
    """Sign all executables in distribution directory."""
    exes = list(dist_dir.rglob("*.exe"))
    dlls = list(dist_dir.rglob("*.dll"))

    all_files = exes + dlls
    if not all_files:
        print("No files to sign")
        return False

    print(f"Found {len(all_files)} files to sign")
    success_count = 0

    for filepath in all_files:
        print(f"Signing {filepath.name}...")
        if sign_file(filepath, cert_thumbprint):
            success_count += 1
        else:
            print(f"Failed to sign: {filepath}")

    print(f"\nSigned {success_count}/{len(all_files)} files successfully")
    return success_count == len(all_files)

def create_sha256_manifest(dist_dir: Path, output_file: Path):
    """Create SHA256 manifest for all files."""
    import hashlib

    manifest = {}
    for filepath in dist_dir.rglob("*"):
        if filepath.is_file():
            rel_path = filepath.relative_to(dist_dir)
            sha256 = hashlib.sha256()
            with open(filepath, 'rb') as f:
                for chunk in iter(lambda: f.read(8192), b''):
                    sha256.update(chunk)
            manifest[str(rel_path)] = sha256.hexdigest()

    with open(output_file, 'w') as f:
        json.dump(manifest, f, indent=2)

    print(f"SHA256 manifest created: {output_file}")

def main():
    parser = argparse.ArgumentParser(description="Sign ShiniAdminTask distribution with EV certificate")
    parser.add_argument("--cert-thumbprint", required=True, help="SHA1 thumbprint of EV certificate")
    parser.add_argument("--dist-dir", default="dist/ShiniAdminTask", help="Distribution directory")
    parser.add_argument("--verify-only", action="store_true", help="Only verify signatures")
    parser.add_argument("--output-manifest", help="Output SHA256 manifest file")

    args = parser.parse_args()

    dist_dir = Path(args.dist_dir)
    if not dist_dir.exists():
        print(f"Distribution directory not found: {dist_dir}")
        sys.exit(1)

    if args.verify_only:
        print("Verifying signatures...")
        exes = list(dist_dir.rglob("*.exe"))
        dlls = list(dist_dir.rglob("*.dll"))
        all_files = exes + dlls

        all_verified = True
        for filepath in dist_dir.rglob("*.exe") + list(dist_dir.rglob("*.dll")):
            if not verify_signature(filepath):
                all_verified = False

        if all_verified:
            print("All signatures verified successfully!")
        else:
            print("Some signatures failed verification!")
            sys.exit(1)
        return

    # Sign files
    cert_thumbprint = args.cert_thumbprint
    if not cert_thumbprint:
        print("Error: Certificate thumbprint required (--cert-thumbprint)")
        sys.exit(1)

    print(f"Signing files in {dist_dir} with certificate {cert_thumbprint}")

    success = sign_distribution(dist_dir, cert_thumbprint)

    if args.output_manifest:
        create_sha256_manifest(Path(args.dist_dir), Path(args.output_manifest))

    if success:
        print("\nAll files signed successfully!")
        if args.output_manifest:
            print(f"SHA256 manifest created: {args.output_manifest}")
    else:
        print("\nSome files failed to sign!")
        sys.exit(1)

if __name__ == "__main__":
    import json
    main()
PY