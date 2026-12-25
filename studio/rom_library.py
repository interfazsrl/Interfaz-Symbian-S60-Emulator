"""Store original Phoenix packages and recover sets saved before board support."""

import json
import mmap
import shutil
import struct
import tempfile
from hashlib import file_digest, sha256
from pathlib import Path

from . import early_import
from .skins import saveJson


def folder(phone):
    return phone.state.parent.parent / "firmware" / phone.profileId


def current(phone):
    if not early_import.handles(phone):
        return None
    root = folder(phone)
    try:
        index = json.loads((root / "current.json").read_text(encoding="utf-8"))
        key = index["set"]
        if not isinstance(key, str) or not key.isascii() or not key.isalnum():
            return None
        record = json.loads((root / key / "manifest.json").read_text(encoding="utf-8"))
        if record["model"] == phone.code and record["id"] == key:
            return record
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def savedSelection(phone):
    """Revalidate an earlier import before offering it to the board builder."""
    manifest = current(phone)
    if not manifest:
        return None
    directory = folder(phone) / manifest["id"]
    if directory.is_symlink() or directory.is_junction():
        raise ValueError("The saved ROM folder is a link. Choose the original files instead.")
    chosen = {}
    try:
        version = manifest["version"]
        images = manifest["images"]
        if not isinstance(version, str) or not isinstance(images, dict):
            raise TypeError
        for role, record in images.items():
            name = record["name"]
            if not isinstance(name, str) or not early_import._permitted(name):
                raise ValueError("Invalid saved ROM filename.")
            path = directory / name
            if path.is_symlink():
                raise ValueError("Choose the original ROM files instead of links.")
            chosen[role] = path
        early_import.prepare(phone, chosen, version)
        for role, path in chosen.items():
            with path.open("rb") as sourceFile:
                if file_digest(sourceFile, "sha256").hexdigest() != images[role]["sha256"]:
                    raise ValueError(
                        f"The saved file {path.name} has changed. Choose the original firmware."
                    )
    except (KeyError, TypeError) as errorDetails:
        raise ValueError(
            "The saved ROM manifest is incomplete. Choose the original firmware."
        ) from errorDetails
    return chosen, version


def _inventory(path, role):
    # Keep offsets and sizes in the manifest. Never use partition names as paths.
    from vendor.qembian.tools.fiasco import blocks

    entries = {}
    payload = 0
    with (
        path.open("rb") as sourceFile,
        mmap.mmap(sourceFile.fileno(), 0, access=mmap.ACCESS_READ) as data,
    ):
        if data[0] != 0xB2:
            raise ValueError(f"{path.name} is not a Nokia B2 firmware image.")
        currentName = "data"
        try:
            for _, tag, _, name, size, offset, start in blocks(data):
                if start + size > len(data):
                    raise ValueError("Truncated firmware block.")
                if tag in (0x27, 0x28):
                    currentName = name
                    continue
                key = name or currentName
                entry = entries.setdefault(key, {"first": offset, "end": 0, "size": 0})
                entry["first"] = min(entry["first"], offset)
                entry["end"] = max(entry["end"], offset + size)
                entry["size"] = entry["size"] + size
                payload = payload + size
        except (IndexError, struct.error, ValueError) as errorDetails:
            raise ValueError(f"Cannot read all firmware blocks in {path.name}.") from errorDetails
    if not payload:
        raise ValueError(f"No firmware data in {path.name}.")
    names = [name.replace("*", "+").upper() for name in entries]
    core = any(name.startswith("SOS+CORE") for name in names)
    pack = any(name.startswith(("SOS+EXT", "SOS+ROF")) for name in names)
    if (core and role != "core") or (pack and not core and role != "rofs2"):
        raise ValueError(f"Unexpected partition for {role.upper()} in {path.name}.")
    return entries


def store(phone, version, pairs, report):
    if not early_import.handles(phone) or phone.engine:
        raise ValueError("Use the emulation profile to build this firmware.")
    layout = early_import.roles(phone)
    chosen = {role: path for (role, _), (path, _) in zip(layout, pairs)}
    if list(pairs) != early_import.prepare(phone, chosen, version):
        raise ValueError("The selected firmware files changed. Select them again.")
    root = folder(phone)
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as work:
        stage = Path(work) / "images"
        stage.mkdir()
        images = {}
        for role, sourceFile in chosen.items():
            report("Checking and copying " + sourceFile.name)
            dest = stage / sourceFile.name
            shutil.copyfile(sourceFile, dest)
            record = {"name": sourceFile.name, "partitions": _inventory(dest, role)}
            with dest.open("rb") as stream:
                record["sha256"] = file_digest(stream, "sha256").hexdigest()
            images[role] = record
        manifest = {"model": phone.code, "version": version, "images": images}
        key = sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()[:16]
        manifest["id"] = key
        dest = root / key
        if not dest.exists():
            saveJson(stage / "manifest.json", manifest)
            stage.rename(dest)
        else:
            if json.loads((dest / "manifest.json").read_text(encoding="utf-8")) != manifest:
                raise ValueError("The saved firmware manifest has changed.")
            for record in images.values():
                with (dest / record["name"]).open("rb") as stream:
                    if file_digest(stream, "sha256").hexdigest() != record["sha256"]:
                        raise ValueError("The saved firmware has changed. Check the ROM folder.")
        saveJson(root / "current.json", {"set": key})
        return manifest
