"""Local memory preferences. Zero selects the engine or board default."""

import ctypes
import json
import re
import tomllib
from dataclasses import dataclass, replace
from functools import lru_cache

from studio_memory import DEFAULT_MB, maximumPhoneMb

from . import devices

ENGINE_DEFAULT = 5120
ENGINE_MIN = 4096


def engineLimit():
    # Keep at least half the installed memory for Windows. Firmware builds
    # run in the same machine and can use substantially more RAM than a phone.
    kib = ctypes.c_ulonglong()
    try:
        if ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kib)):
            return min(16384, max(ENGINE_DEFAULT, kib.value // (2 * 1024 * 256) * 256))
    except (AttributeError, OSError):
        pass
    return 8192


def valid(value, lower, upper):
    if type(value) is int and lower <= value <= upper:
        return value
    else:
        return 0


def load():
    try:
        data = json.loads((devices.DATA / "memory.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if isinstance(data, dict):
        return data
    else:
        return {}


def engineMb(data=None):
    if data is None:
        data = load()
    return valid(data.get("engine"), ENGINE_MIN, engineLimit())


def phoneMb(phone, data=None):
    if phone.legacy or phone.engine not in DEFAULT_MB:
        return 0
    if data is None:
        data = load()
    # Treat oversized saved settings from older releases as Default on the next boot.
    maximum = maximumPhoneMb(phone.engine)
    return valid(data.get(phone.profileId), DEFAULT_MB[phone.engine], maximum)


@dataclass(frozen=True)
class Volume:
    default: int
    minimum: int = 0
    maximum: int = 0


@lru_cache(maxsize=32)
def _boardStorage(phone):
    """C: and E: capacities in MB. Fixed volumes have no editable range."""
    if not phone.engine:
        return None, None
    if phone.legacy:
        if phone.engine == "nokian70":
            # rm1_nand.py reserves 76 blocks and RM-84 starts SOS-USER at 0x2600000.
            return Volume(round(((4096 - 76) * 16384 - 0x2600000) / 1048576)), None
        if phone.engine == "nokia6630":
            # RM-1 starts SOS-USER earlier than RM-84 on the same NAND geometry.
            return Volume(round(((4096 - 76) * 16384 - 0x1000000) / 1048576)), None
        if phone.engine == "nokia7650":
            # ngage.c ngage_nhl2 maps C: to a 4 MiB bank. There is no MMC slot.
            return Volume(4), None
        if phone.engine in ("ngage", "ngageqd", "nokia6600", "nokia3650"):
            # medint.pdd in each firmware defines C: on the emulated flash chips.
            # docs/eka1-ngage-questions.md Q27 verifies 32 sectors of 64 KiB on the QD.
            if phone.engine == "ngageqd":
                reservedSpace = 2
            else:
                reservedSpace = 0
            return Volume(reservedSpace), Volume(64, 16, 1024)
        return None, None
    profile = devices.modelFolder(phone.engine) / "model.toml"
    try:
        with profile.open("rb") as sourceFile:
            drives = tomllib.load(sourceFile)["board"]["drives"]
    except (OSError, ValueError, KeyError):
        return None, None
    found = {}
    for drive in drives:
        letter = drive.get("letter")
        size = re.fullmatch(r"([1-9]\d*)([MG])", str(drive.get("size", "")), re.I)
        if letter in ("C", "E") and size:
            if size[2].upper() == "G":
                sizeMultiplier = 1024
            else:
                sizeMultiplier = 1
            megabytes = int(size[1]) * sizeMultiplier
            if letter == "C":
                maximumSize = 2048
            else:
                maximumSize = 4096
            found[letter] = Volume(megabytes, 32, maximumSize)
    return found.get("C"), found.get("E")


def storageLayout(phone):
    """Include actual image sizes from the most recent boot of this profile."""
    drives = _boardStorage(phone)
    if phone.legacy or not phone.engine:
        return drives
    try:
        state = json.loads(phone.state.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return drives
    if not isinstance(state, dict) or state.get("model", phone.engine) != phone.engine:
        return drives
    sizes = state.get("storage_defaults")
    if not isinstance(sizes, list) or len(sizes) != 2:
        return drives
    configuredDrives = []
    for drive, size in zip(drives, sizes):
        if drive and valid(size, 1, 65536):
            configuredDrives.append(replace(drive, default=size))
        else:
            configuredDrives.append(drive)
    return tuple(configuredDrives)


def storageMb(phone, data=None):
    """Return user overrides for internal and external storage. Zero keeps the default."""
    if data is None:
        data = load()
    result = []
    for suffix, drive in zip((".internal", ".external"), _boardStorage(phone)):
        if isinstance(data, dict):
            value = data.get(phone.profileId + suffix)
        else:
            value = None
        if drive and drive.maximum:
            result.append(valid(value, drive.minimum, drive.maximum))
        else:
            result.append(0)
    return tuple(result)


def save(phone, phoneValue, engineValue, internal=None, external=None, *, controls=None):
    from .skins import saveJson

    data = load()
    updates = {phone.profileId: phoneValue, "engine": engineValue}
    if controls is not None:
        from .resources import normalize

        clean = normalize(phone, controls)
        if clean != normalize(phone, {}):
            updates[phone.profileId + ".resources"] = clean
        else:
            updates[phone.profileId + ".resources"] = None
    if phoneMb(phone, updates) != phoneValue or engineMb(updates) != engineValue:
        raise ValueError("Memory size is outside the supported range.")
    for suffix, value, drive in zip(
        (".internal", ".external"), (internal, external), _boardStorage(phone)
    ):
        if value is None:
            continue
        if type(value) is not int or (
            value and (not drive or not drive.minimum <= value <= drive.maximum)
        ):
            raise ValueError("Storage size is outside the supported range.")
        updates[phone.profileId + suffix] = value
    for key, value in updates.items():
        if value:
            data[key] = value
        else:
            data.pop(key, None)
    saveJson(devices.DATA / "memory.json", data)
