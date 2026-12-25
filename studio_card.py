"""Persistent EKA1 memory cards, called from the Qembian working directory."""

import os
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

_MODELS = {"ngage": "snem4", "ngageqd": "srh29", "nokia6600": "snhl10", "nokia3650": "snhl8"}
_SECTOR = 512
_FOLDERS = ("Music", "Sounds", "Sounds/Digital", "Images", "Install")


def _partition(image, megabytes):
    """Read the actual MBR so a pre-existing card keeps its own layout."""
    if image.is_symlink() or not image.is_file():
        raise ValueError("The memory card must be a regular file.")
    size = image.stat().st_size
    with image.open("rb") as stream:
        mbr = stream.read(_SECTOR)
        if (
            size != megabytes * 1024 * 1024
            or mbr[510:] != b"\x55\xaa"
            or mbr[0x1BE + 4] not in (0x04, 0x06, 0x0E)
        ):
            raise ValueError("Invalid MMC image. The existing card was left untouched.")
        start, count = struct.unpack_from("<II", mbr, 0x1BE + 8)
        if not start or not count or start + count > size // _SECTOR:
            raise ValueError("Incomplete MMC partition. The existing card was left untouched.")
        stream.seek(start * _SECTOR)
        boot = stream.read(_SECTOR)
        if boot[510:] != b"\x55\xaa" or boot[11:13] != b"\x00\x02":
            raise ValueError(
                "Invalid memory card boot sector. The existing card was left untouched."
            )
    return f"{image}@@{start * _SECTOR}"


def _run(*command):
    subprocess.run(
        command,
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=60,
    )


def _card(model, name, megabytes):
    if model not in _MODELS or not re.fullmatch(_MODELS[model] + r"(?:v[0-9a-f]{12})?", name):
        raise ValueError("Unsupported memory card profile.")
    # CSD v1 with 512-byte blocks represents every whole MiB up to 1024.
    if type(megabytes) is not int or (megabytes != 0 and not 16 <= megabytes <= 1024):
        raise ValueError("Choose a memory card size from 16 to 1024 MiB.")
    megabytes = megabytes or 64
    if megabytes == 64:
        suffix = ".mmc.img"
    else:
        suffix = f".{megabytes}.mmc.img"
    image = Path.cwd() / "build/ngage/phones" / (name + suffix)
    if not image.exists() and not image.is_symlink():
        image.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=image.parent) as temporaryPath:
            blank = Path(temporaryPath) / "empty"
            blank.mkdir()
            fresh = Path(temporaryPath) / "new.img"
            _run(sys.executable, "eka1/tools/ngage_card.py", fresh, "--mb", str(megabytes), blank)
            fresh.chmod(0o600)
            spec = _partition(fresh, megabytes)
            if megabytes == 16:
                # With the default cluster size, mtools chooses FAT12 for
                # 16 MiB, but the builder advertises a type 06 FAT16 partition.
                # Only format the unpublished, empty card, never a saved one.
                start = int(spec.rsplit("@@", 1)[1]) // _SECTOR
                _run(
                    "mformat",
                    "-i",
                    spec,
                    "-H",
                    str(start),
                    "-T",
                    str(megabytes * 2048 - start),
                    "-h",
                    "16",
                    "-s",
                    "63",
                    "-c",
                    "1",
                    "-v",
                    "NGAGE",
                    "::",
                )
            for folder in _FOLDERS:
                _run("mmd", "-i", spec, "::/" + folder)
            # Publish atomically without replacing a card created by another caller.
            try:
                os.link(fresh, image)
            except FileExistsError:
                pass
    return image, _partition(image, megabytes)


def cardOptions(model, name, megabytes=0):
    """Arguments for ngage_sess start on boards with an MMC controller."""
    if model not in _MODELS:
        return []
    image, _ = _card(model, name, megabytes)
    return ["--mmc", str(image)]


def cardSpec(model, name, megabytes=0):
    """mtools image specification. Call only while the phone is stopped."""
    return _card(model, name, megabytes)[1]
