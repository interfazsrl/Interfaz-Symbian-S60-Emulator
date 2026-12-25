"""Recover a known RM-320 menu crash while the caller has the phone stopped."""

import os
import re
import struct
import subprocess
import tempfile
import tomllib
from pathlib import Path

_MODEL = "nokia-n95-8gb-rm320"
_REPOSITORY = "::/private/10202be9/persists/101f8847.cre"
_HEADER = bytes.fromhex("3700001000000000e92b2010856977cc140000000147881f10d24c1f10")
# Last record is integer key 13 followed by the empty deleted-key list.
_ANIMATION_ON = struct.pack("<IIbII", 13, 0x01000000, 0, 1, 0)
_FAULT = re.compile(
    rb"\bFAR=00000040\b.{0,1024}?\bR15=80012b44\b.{0,1024}?\bmenu2\.exe::menu2\b",
    re.IGNORECASE | re.DOTALL,
)


def _menuFault(log: Path) -> bool:
    # Keep enough overlap for a fault split across two reads of a long log.
    tail = b""
    with log.open("rb") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            window = tail + chunk
            if _FAULT.search(window):
                return True
            tail = window[-4096:]
    return False


def _read(drive: Path, target: Path) -> bytes:
    subprocess.run(
        ["mcopy", "-i", drive, _REPOSITORY, target],
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=30,
    )
    return target.read_bytes()


def _writeVerified(drive: Path, source: Path, check: Path, expected: bytes) -> None:
    subprocess.run(
        ["mcopy", "-o", "-i", drive, source, _REPOSITORY],
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=30,
    )
    if _read(drive, check) != expected:
        raise OSError("Menu settings failed readback verification")


def repairMenu(side: Path, model: str) -> bool:
    """Return True only after a verified repair. Never start a phone with an unverified rollback."""
    drive = side / "drives/nvmemory.img"
    if model != _MODEL or not drive.is_file():
        return False
    try:
        with (side / "instance.toml").open("rb") as config:
            instance = tomllib.load(config)
        if instance.get("firmware") != "35.0.001" or instance.get("model", model) != model:
            return False
        if not _menuFault(side / "serial.log"):
            return False
    except (OSError, ValueError):
        return False

    with tempfile.TemporaryDirectory() as work:
        folder = Path(work)
        try:
            original = _read(drive, folder / "original.cre")
        except (OSError, subprocess.SubprocessError):
            return False
        if (
            len(original) != 540
            or not original.startswith(_HEADER)
            or not original.endswith(_ANIMATION_ON)
        ):
            return False

        updated = original[:532] + b"\x00" + original[533:]
        source = folder / "updated.cre"
        source.write_bytes(updated)
        recovery = side / "recovery"
        recovery.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=recovery, prefix="101f8847-", suffix=".cre", delete=False
        ) as copy:
            backup = Path(copy.name)
            copy.write(original)
            copy.flush()
            os.fsync(copy.fileno())
        if backup.read_bytes() != original:
            raise OSError(f"Could not verify menu settings backup at {backup}")

        try:
            _writeVerified(drive, source, folder / "check.cre", updated)
        except (OSError, subprocess.SubprocessError):
            try:
                _writeVerified(drive, backup, folder / "restored.cre", original)
            except (OSError, subprocess.SubprocessError) as error:
                raise RuntimeError(
                    f"Could not verify restored menu settings. Backup at {backup}"
                ) from error
            return False
        return True
