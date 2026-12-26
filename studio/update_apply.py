"""Portable updates. Also runs from the staging directory without Qt or app imports."""

import ctypes
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile
from ctypes import wintypes
from pathlib import Path

NAME = "Interfaz Symbian S60 Emulator"
LAUNCHER = NAME + ".exe"
PYTHON = "runtime/pythonw.exe"
STAGE_PREFIX = ".ifz-update-"
REQUIRED = {
    "app.py",
    "machine.py",
    "setup_engine.py",
    "studio/__init__.py",
    LAUNCHER,
    PYTHON,
    "runtime/python.exe",
    "runtime/python313.zip",
    "runtime/python313.dll",
}
EXTRAS = {
    "studio.ico",
    "Setup Engine.cmd",
    "START HERE.txt",
    "THIRD_PARTY.md",
    "requirements-windows.txt",
    "bridge.py",
}
FOLDERS = {"studio", "guest", "assets", "vendor", "docs", "runtime"}


def portable(root):
    if any((requiredFile / ".git").exists() for requiredFile in (root, *root.parents)):
        return False
    return all((root / requiredFile).is_file() for requiredFile in REQUIRED)


def allowed(parts):
    if any(
        not pathSegment
        or pathSegment.startswith(".")
        or pathSegment.endswith((" ", "."))
        or "\\" in pathSegment
        or ":" in pathSegment
        or (os.name == "nt" and os.path.isreserved(pathSegment))
        for pathSegment in parts
    ):
        return False
    if len(parts) == 1:
        return parts[0] in REQUIRED | EXTRAS or bool(re.fullmatch(r"studio_\w+\.py", parts[0]))
    return parts[0] in FOLDERS


def extract(stage, version, cancel):
    """Only unpack files owned by the portable package, never user data."""
    with zipfile.ZipFile(stage / "package.zip") as archive:
        files = archive.infolist()
        size = sum(archiveEntry.file_size for archiveEntry in files)
        if len(files) > 20000 or size > 2 * 1024**3:
            raise ValueError("Package is too large.")
        if shutil.disk_usage(stage).free < size * 2 + 16 * 1024**2:
            raise ValueError("Not enough space to install the update.")
        found = set()
        for entry in files:
            if cancel.is_set():
                raise InterruptedError
            folder, *parts = entry.orig_filename.split("/")
            mode = stat.S_IFMT(entry.external_attr >> 16)
            if (
                folder != NAME
                or not parts
                or not allowed(parts)
                or mode not in (0, stat.S_IFREG)
                or "\0" in entry.orig_filename
            ):
                raise ValueError("Invalid package path.")
            dest = (stage / "new").joinpath(*parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as sourceFile, dest.open("xb") as out:
                shutil.copyfileobj(sourceFile, out, 256 * 1024)
            found.add("/".join(parts))
    if not REQUIRED <= found:
        raise ValueError("Incomplete emulator package.")
    init = (stage / "new/studio/__init__.py").read_text(encoding="utf-8")
    if not re.search(
        r"""^__version__\s*=\s*['"]""" + re.escape(version) + r"""['"]\s*$""", init, re.M
    ):
        raise ValueError("Wrong package version.")
    (stage / "package.zip").unlink()


class RecoveryNeeded(Exception):
    """A backup could not be restored. Keep the staging area for recovery."""


def install(stage, verify):
    root, new = stage.parent, stage / "new"
    if not portable(root) or not portable(new):
        raise ValueError("Portable installs only.")
    changes = []
    temp = stage / "next"
    try:
        for source in new.rglob("*"):
            if source.is_dir():
                continue
            relativePath = source.relative_to(new)
            path = root / relativePath
            if (
                not allowed(relativePath.parts)
                or path.resolve() != path
                or source.resolve() != source
                or (path.exists() and not path.is_file())
            ):
                raise ValueError("Unsafe package destination.")
            path.parent.mkdir(parents=True, exist_ok=True)
            # The installer runs on the staged interpreter, which cannot be moved yet.
            shutil.copyfile(source, temp)
            backup = None
            if path.exists():
                backup = stage / "backup" / relativePath
                backup.parent.mkdir(parents=True, exist_ok=True)
                path.replace(backup)
            changes.append((path, backup))
            temp.replace(path)
        verify(root)
    except Exception:
        failed = False
        for path, backup in reversed(changes):
            try:
                if backup is None:
                    path.unlink(missing_ok=True)
                else:
                    backup.replace(path)
            except OSError:
                failed = True
        if failed:
            raise RecoveryNeeded
        raise


def waitExit(pid):
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.OpenProcess.restype = wintypes.HANDLE
    handle = api.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return ctypes.get_last_error() == 87  # already gone
    try:
        return api.WaitForSingleObject(wintypes.HANDLE(handle), 90000) == 0
    finally:
        api.CloseHandle(wintypes.HANDLE(handle))


def verifyInstall(root):
    python = root / "runtime/python.exe"
    command = [python, "-B", "-X", "utf8"]
    probe = """
import app
import machine
import sys
from studio.installation import verifyLocal
from studio.qemu_runtime import verify

engineReady = machine.ready() and all(
    (machine.QEMU_DIRECTORY / programName).is_file()
    for programName in machine.QEMU_PROGRAMS
)
if engineReady:
    try:
        verify(machine.QEMU_DIRECTORY)
    except (OSError, RuntimeError):
        sys.exit(12)
    verifyLocal(machine.ROOT, machine.QEMU_DIRECTORY)
    sys.exit(0)
sys.exit(12)
"""
    result = subprocess.run(
        command + ["-c", probe], cwd=root, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW
    )
    if result.returncode == 12:
        subprocess.run(
            command + ["setup_engine.py"],
            cwd=root,
            check=True,
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )
    else:
        result.check_returncode()


def main():
    helper = Path(__file__).resolve()
    stage, root = helper.parent, helper.parent.parent
    if (
        helper.name != "apply.py"
        or not stage.name.startswith(STAGE_PREFIX)
        or (root / ".git").exists()
    ):
        return
    action, pid = sys.argv[1:3]
    if action == "finish":
        if waitExit(int(pid)):
            for attempt in range(10):
                try:
                    shutil.rmtree(stage)
                    break
                except OSError:
                    # A scanner may still have the staged interpreter open.
                    time.sleep(0.25)
        if sys.argv[3] == "restart":
            subprocess.Popen([root / LAUNCHER], cwd=root)
    elif action == "apply":
        restart = False
        if sys.stdin.buffer.readline() == b"install\n":
            restart = waitExit(int(pid))
            if restart:
                try:
                    install(stage, verifyInstall)
                except RecoveryNeeded:
                    ctypes.windll.user32.MessageBoxW(
                        None, f"Restore the backup in {stage}", NAME, 16
                    )
                    return
                except Exception:
                    ctypes.windll.user32.MessageBoxW(
                        None, "Update failed. The previous version was restored.", NAME, 16
                    )
            else:
                ctypes.windll.user32.MessageBoxW(
                    None, "The emulator is still open. Update cancelled.", NAME, 16
                )
        # Windows locks the interpreter until this process exits.
        if restart:
            completionAction = "restart"
        else:
            completionAction = "cancel"
        subprocess.Popen(
            [
                root / PYTHON,
                "-I",
                "-B",
                helper,
                "finish",
                str(os.getpid()),
                completionAction,
            ],
            cwd=root,
        )


if __name__ == "__main__":
    main()
