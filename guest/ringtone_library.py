"""Read the selected first-edition firmware's extracted Z: tones, over stdin SSH.

Run from the engine directory as python3 -B - MODEL INSTANCE [ID]. No installed
guest modules are needed. Never search a phone's writable flash or card.
"""

import json
import os
import re
import stat
import sys
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path

# Older appliances do not have studio_variants_legacy on the import path.
# Keep these stock paths and instance prefixes in sync with its _profile().
_PROFILES = {
    "ngage": ("nem4", "snem4"),
    "ngageqd": ("rh29", "srh29"),
    "nokia3650": ("nhl8", "snhl8"),
    "nokia7650": ("nhl2", "snhl2na"),
}
_EXTENSIONS = {".mid", ".midi", ".kar", ".rmi", ".wav", ".rtx", ".rtttl", ".rng"}
_MIDI_LIMIT = 2 * 1024 * 1024
_WAVE_LIMIT = 8 * 1024 * 1024
_TEXT_LIMIT = 65536
_TRACK_LIMIT = 512
_JSON_LIMIT = 256 * 1024


def _regularFile(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Not a regular firmware file.")
    return info


def _readFile(path, info, count):
    """Reject links, changed files and non-regular input before reading."""
    with ExitStack() as stack:
        if os.name == "posix":
            # Pin every parent directory while opening files in the Linux guest.
            parent = None
            for part in path.parts[:-1]:
                parent = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                stack.callback(os.close, parent)
            descriptor = os.open(
                path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
            )
            stream = stack.enter_context(os.fdopen(descriptor, "rb"))
        else:
            if path.resolve(strict=True) != path.absolute():
                raise ValueError("Linked firmware path.")
            stream = stack.enter_context(path.open("rb"))
        opened = os.fstat(stream.fileno())
        if (
            not os.path.samestat(info, opened)
            or info.st_size != opened.st_size
            or info.st_mtime_ns != opened.st_mtime_ns
            or opened.st_nlink != 1
        ):
            raise ValueError("Firmware file changed.")
        data = stream.read(count)
        if len(data) != min(count, info.st_size):
            raise ValueError("Incomplete firmware file.")
        return data


def _output(model, instance):
    if model not in _PROFILES:
        raise ValueError("Unsupported phone.")
    code, prefix = _PROFILES[model]
    if instance == prefix:
        return Path("eka1", code, "output")
    if not re.fullmatch(prefix + r"v[0-9a-f]{12}", instance):
        raise ValueError("Invalid firmware instance.")
    folder = Path("build", "legacy-variants", instance)
    manifest = folder / "variant.json"
    info = _regularFile(manifest)
    if info.st_size > _TEXT_LIMIT:
        raise ValueError("Invalid variant manifest.")
    profile = json.loads(_readFile(manifest, info, info.st_size))
    if not isinstance(profile, dict) or profile.get("model") != model:
        raise ValueError("Firmware model mismatch.")
    return folder / "output"


def _candidates(output):
    """A PPM file replaces only its case-insensitive path in the base ROM."""
    paths = {}
    for layer in ("rom", "variant"):
        root = output / layer / "files"
        if not root.is_dir() or root.resolve() != root.absolute():
            continue
        for directory, folders, filenames in os.walk(root):
            current = Path(directory)
            # os.walk does not descend into directory symlinks by default.
            if os.name == "nt":
                folders[:] = [name for name in folders if not (current / name).is_junction()]
            folders.sort()
            for name in sorted(filenames):
                path = current / name
                if (
                    path.suffix.lower() not in _EXTENSIONS
                    or not name.isprintable()
                    or "\\" in name
                    or ":" in name
                    or name.startswith(".")
                ):
                    continue
                key = path.relative_to(root).as_posix().casefold()
                paths[key] = path

    def ringtoneSortKey(path):
        return (path.name.casefold(), path.as_posix())

    return sorted(paths.values(), key=ringtoneSortKey)


def _supported(path, info):
    if not 0 < info.st_size <= _WAVE_LIMIT:
        return False
    header = _readFile(path, info, 12)
    if header.startswith(b"RIFF") and header[8:12] == b"WAVE":
        return True
    if header.startswith(b"MThd") or (header.startswith(b"RIFF") and header[8:12] == b"RMID"):
        return info.st_size <= _MIDI_LIMIT
    # Smart Messaging melodies start with the programming and sound commands.
    if path.suffix.lower() == ".rng" and header.startswith((b"\x02\x4a\x3a", b"\x03\x4a\x44\x3a")):
        return 8 <= info.st_size <= 4096
    # Some files named .rng contain plain-text RTTTL.
    if path.suffix.lower() not in (".rtx", ".rtttl", ".rng") or info.st_size > _TEXT_LIMIT:
        return False
    fields = _readFile(path, info, info.st_size).decode("utf-8-sig").lower().split(":", 2)
    if len(fields) != 3 or not fields[0].isprintable():
        return False
    return all(
        not setting.strip() or re.fullmatch(r"\s*[dob]\s*=\s*\d{1,3}\s*", setting)
        for setting in fields[1].split(",")
    ) and all(
        re.fullmatch(r"\d{0,2}[a-ghp]#?\.?[0-8]?\.?", note.strip()) for note in fields[2].split(",")
    )


def _catalog(model, instance):
    entries = {}
    for path in _candidates(_output(model, instance)):
        try:
            info = _regularFile(path)
            if not _supported(path, info):
                continue
        except (OSError, ValueError):
            continue
        # The client only receives an opaque selection key and a display name.
        identity = (path.as_posix(), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
        identifier = sha256(repr(identity).encode("utf-8")).hexdigest()[:32]
        entries[identifier] = (path, info)
        if len(entries) == _TRACK_LIMIT:
            break
    return entries


def response(model, instance, identifier=None):
    if identifier is not None and not re.fullmatch("[0-9a-f]{32}", identifier):
        raise ValueError("Invalid ringtone selection.")
    entries = _catalog(model, instance)
    if identifier is not None:
        if identifier not in entries:
            raise ValueError("Ringtone no longer available.")
        path, info = entries[identifier]
        return _readFile(path, info, info.st_size)
    items = [{"id": key, "name": path.name} for key, (path, _) in entries.items()]
    listing = json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(listing) > _JSON_LIMIT:
        raise ValueError("Ringtone list too large.")
    return listing


if __name__ == "__main__":
    try:
        if len(sys.argv) not in (3, 4):
            raise ValueError("Invalid arguments.")
        sys.stdout.buffer.write(response(*sys.argv[1:]))
    except (OSError, ValueError, RecursionError):
        sys.exit("Unable to read the selected firmware ringtone library.")
