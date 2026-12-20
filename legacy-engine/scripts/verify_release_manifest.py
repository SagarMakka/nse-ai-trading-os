#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_REQUIREMENTS = ROOT / "requirements-runtime.txt"
LOCK_FILE = ROOT / "requirements-lock.txt"
RELEASE_MANIFEST = ROOT / "docs" / "RELEASE_MANIFEST.json"


def _requirements(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("-r "):
            continue
        if "==" not in line:
            continue
        name, version = line.split("==", 1)
        out[name.strip().lower()] = version.strip()
    return out


def _installed_file_digest(dist_name: str) -> str | None:
    try:
        dist = metadata.distribution(dist_name)
    except metadata.PackageNotFoundError:
        return None
    digest = hashlib.sha256()
    files = list(dist.files or [])
    for file in sorted(files, key=lambda item: str(item)):
        located = dist.locate_file(file)
        if not located.is_file():
            continue
        digest.update(str(file).encode("utf-8") + b"\0")
        try:
            digest.update(hashlib.sha256(located.read_bytes()).hexdigest().encode("ascii"))
        except OSError:
            continue
        digest.update(b"\0")
    return digest.hexdigest()


def build_manifest() -> dict:
    runtime = _requirements(RUNTIME_REQUIREMENTS)
    lock = _requirements(LOCK_FILE)
    interpreter = Path(sys.executable).resolve()
    packages = []
    mismatches = []
    for name, expected in sorted(runtime.items()):
        try:
            installed = metadata.version(name)
        except metadata.PackageNotFoundError:
            installed = None
        lock_version = lock.get(name)
        ok = installed == expected and lock_version == expected
        if not ok:
            mismatches.append({"package": name, "expected": expected, "installed": installed, "lock": lock_version})
        packages.append(
            {
                "name": name,
                "expected_version": expected,
                "installed_version": installed,
                "lock_version": lock_version,
                "installed_files_sha256": _installed_file_digest(name),
                "ok": ok,
            }
        )
    return {
        "manifest_version": "release-manifest.v1",
        "python_version": Path(ROOT / ".python-version").read_text().strip(),
        "python_version_runtime": sys.version,
        "python_executable": str(interpreter),
        "python_executable_sha256": hashlib.sha256(interpreter.read_bytes()).hexdigest(),
        "runtime_requirements": "requirements-runtime.txt",
        "dev_requirements": "requirements-dev.txt",
        "windows_build_requirements": "requirements-windows-build.txt",
        "lock_file": "requirements-lock.txt",
        "packages": packages,
        "status": "OK" if not mismatches else "MISMATCH",
        "mismatches": mismatches,
        "notes": [
            "Runtime startup must not run package-manager installs.",
            "Windows build tooling is pinned separately and must be installed before build.",
            "Installed-file hashes are reproducibility evidence for this environment; distribution hash locks can be generated in connected CI.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify pinned runtime dependency/release manifest.")
    parser.add_argument("--write", action="store_true", help="Write docs/RELEASE_MANIFEST.json")
    args = parser.parse_args(argv)
    manifest = build_manifest()
    if args.write:
        RELEASE_MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        RELEASE_MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True))
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0 if manifest["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
