"""Verify the shipped engine inputs without inspecting personal phone data."""

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from . import __version__

MANIFEST = "studio/release-files.json"


def managedInput(name):
    parts = name.split("/")
    if any(part in ("", ".", "..", ".local", "__pycache__") for part in parts):
        return False
    if "\\" in name or ":" in name or name == MANIFEST or name.endswith(".pyc"):
        return False
    if any(part.endswith((" ", ".")) for part in parts):
        return False
    if name in ("studio/rom_patches.py", "studio_rom_patches.py"):
        return False
    if len(parts) == 1:
        return name.endswith(".py") or name == "requirements-windows.txt"
    return parts[0] in ("studio", "guest", "vendor", "runtime")


@lru_cache(maxsize=2048)
def _checksum(path, identity):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def fileDigest(path):
    info = path.stat()
    return _checksum(path, (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))


def inventory(root):
    """Build the release manifest only in the clean portable staging folder."""
    files = {}
    for folder in ("studio", "guest", "runtime", "vendor"):
        for path in (root / folder).rglob("*"):
            name = path.relative_to(root).as_posix()
            if managedInput(name) and path.is_file():
                files[name] = fileDigest(path)
    for path in root.iterdir():
        if managedInput(path.name) and path.is_file():
            files[path.name] = fileDigest(path)
    return files


def writeManifest(root, versions):
    content = json.dumps(versions, sort_keys=True, indent=2)
    (root / MANIFEST).write_text(content + "\n", encoding="utf-8")


def verifyPackage(root):
    root = Path(root).resolve()
    if (root / "tools/package_windows.py").is_file() and (
        (root / ".git").exists() or not (root / "runtime").exists()
    ):
        return "Source checkout"
    try:
        byVersion = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
        files = byVersion[__version__]
        required = {"runtime/python.exe", "guest/bootstrap.sh", "bridge.py", "studio/runner.py"}
        if not isinstance(files, dict) or not required.issubset(files):
            raise ValueError
        for name, expected in files.items():
            if not managedInput(name) or not re.fullmatch("[0-9a-f]{64}", expected):
                raise ValueError
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise RuntimeError(
            "Missing or invalid package manifest. Extract the full release."
        ) from error
    for name, expected in files.items():
        path = root / name
        try:
            if path.is_symlink() or fileDigest(path) != expected:
                raise ValueError
        except (OSError, ValueError) as error:
            raise RuntimeError(
                f"Missing or changed component: {name}. Restore it from the same release."
            ) from error
    signature = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return f"Package SHA256: {signature}"


def verifyLocal(root, qemuDirectory, *, requireEngine=True):
    from . import qemu_runtime
    from .host_check import verifyHost

    package = verifyPackage(root)
    qemu_runtime.verify(qemuDirectory)
    return [package, verifyHost(root, qemuDirectory, requireEngine=requireEngine)]


def verifyEngine(sshClient, *, legacy, building):
    from .engine_contract import ensureImportTools
    from .guest_check import verifyGuest

    results = []
    if not legacy:
        results.append("Qembian tools: " + ensureImportTools(sshClient))
    results.append(verifyGuest(sshClient, legacy=legacy, building=building))
    return results


def verifyBothEngines(sshClient):
    for legacy in (False, True):
        for result in verifyEngine(sshClient, legacy=legacy, building=True):
            print(result)
