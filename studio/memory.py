"""Local memory preferences. Zero selects the engine or board default."""
import ctypes
from dataclasses import dataclass, replace
from functools import lru_cache
import json
import re
import tomllib
from . import devices
from studio_memory import DEFAULT_MB, MAX_MB

ENGINE_DEFAULT = 5120
ENGINE_MIN = 4096


def engine_limit():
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
    return value if type(value) is int and lower <= value <= upper else 0


def load():
    try:
        data = json.loads((devices.DATA / 'memory.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def engine_mb(data=None):
    if data is None:
        data = load()
    return valid(data.get('engine'), ENGINE_MIN, engine_limit())


def phone_mb(phone, data=None):
    if phone.legacy or phone.engine not in DEFAULT_MB:
        return 0
    if data is None:
        data = load()
    return valid(data.get(phone.id), DEFAULT_MB[phone.engine], MAX_MB)


@dataclass(frozen=True)
class Volume:
    default: int
    minimum: int = 0
    maximum: int = 0


@lru_cache(maxsize=32)
def _board_storage(phone):
    """C: and E: capacities in MB. Fixed volumes have no editable range."""
    if not phone.engine:
        return None, None
    if phone.legacy:
        if phone.engine == 'nokian70':
            # rm1_nand.py reserves 76 blocks and RM-84 starts SOS-USER at 0x2600000.
            return Volume(round(((4096 - 76) * 16384 - 0x2600000) / 1048576)), None
        if phone.engine == 'nokia6630':
            # RM-1 starts SOS-USER earlier than RM-84 on the same NAND geometry.
            return Volume(round(((4096 - 76) * 16384 - 0x1000000) / 1048576)), None
        if phone.engine == 'nokia7650':
            # ngage.c ngage_nhl2 maps C: to a 4 MiB bank. There is no MMC slot.
            return Volume(4), None
        if phone.engine in ('ngage', 'ngageqd', 'nokia6600', 'nokia3650'):
            # medint.pdd in each firmware defines C: on the emulated flash chips.
            # docs/eka1-ngage-questions.md Q27 verifies 32 sectors of 64 KiB on the QD.
            return Volume(2 if phone.engine == 'ngageqd' else 0), Volume(64, 16, 1024)
        return None, None
    profile = devices.model_folder(phone.engine) / 'model.toml'
    try:
        with profile.open('rb') as src:
            drives = tomllib.load(src)['board']['drives']
    except (OSError, ValueError, KeyError):
        return None, None
    found = {}
    for drive in drives:
        letter = drive.get('letter')
        size = re.fullmatch(r'([1-9]\d*)([MG])', str(drive.get('size', '')), re.I)
        if letter in ('C', 'E') and size:
            mb = int(size[1]) * (1024 if size[2].upper() == 'G' else 1)
            found[letter] = Volume(mb, 32, 2048 if letter == 'C' else 4096)
    return found.get('C'), found.get('E')


def storage_layout(phone):
    """Include actual image sizes from the most recent boot of this profile."""
    drives = _board_storage(phone)
    if phone.legacy or not phone.engine:
        return drives
    try:
        state = json.loads(phone.state.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return drives
    if not isinstance(state, dict) or state.get('model', phone.engine) != phone.engine:
        return drives
    sizes = state.get('storage_defaults')
    if not isinstance(sizes, list) or len(sizes) != 2:
        return drives
    return tuple(replace(drive, default=size) if drive and valid(size, 1, 65536) else drive
                 for drive, size in zip(drives, sizes))


def storage_mb(phone, data=None):
    """Return user overrides for internal and external storage. Zero keeps the default."""
    if data is None:
        data = load()
    result = []
    for suffix, drive in zip(('.internal', '.external'), _board_storage(phone)):
        value = data.get(phone.id + suffix) if isinstance(data, dict) else None
        result.append(valid(value, drive.minimum, drive.maximum) if drive and drive.maximum else 0)
    return tuple(result)


def save(phone, phone_value, engine_value, internal=None, external=None, *, controls=None):
    from .skins import save_json
    data = load()
    updates = {phone.id: phone_value, 'engine': engine_value}
    if controls is not None:
        from .resources import normalize
        clean = normalize(phone, controls)
        updates[phone.id + '.resources'] = clean if clean != normalize(phone, {}) else None
    if phone_mb(phone, updates) != phone_value or engine_mb(updates) != engine_value:
        raise ValueError('Memory size is outside the supported range.')
    for suffix, value, drive in zip(('.internal', '.external'), (internal, external), _board_storage(phone)):
        if value is None:
            continue
        if type(value) is not int or (value and (not drive or not drive.minimum <= value <= drive.maximum)):
            raise ValueError('Storage size is outside the supported range.')
        updates[phone.id + suffix] = value
    for key, value in updates.items():
        if value:
            data[key] = value
        else:
            data.pop(key, None)
    save_json(devices.DATA / 'memory.json', data)
