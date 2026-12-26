"""Per-phone board memory for the next Qembian cold boot.

The desktop UI shares the board limits. The bridge calls configure()
in the guest after stopping the phone. Qembian uses the same board.ram_mb
for the QEMU machine, shared memory backend and guest bootstrap.
"""

import os
import shutil
import warnings
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

# Board allocation in MiB. The OS reserves some of this for its own use.
_FIXED_MB = {
    "ngage": 16,
    "ngageqd": 16,
    "nokia3650": 16,
    "nokia7650": 16,
    "nokia6600": 16,
    "nokian70": 128,
    "nokia6630": 64,
}
DEFAULT_MB = {
    **_FIXED_MB,
    "nokia-n95-8gb-rm320": 168,
    "nokia-n73-rm132": 68,
    "nokia-3250-rm38": 128,
    "nokia-n93-rm55": 128,
    "nokia-n95-rm159": 168,
    "nokia-e71-rm346": 146,
    "nokia-e72-rm530": 172,
    "nokia-5800-rm356": 172,
    "nokia-808-rm807": 548,
}
MAX_MB = 1024


def maximumPhoneMb(model):
    boardId = model.partition("@")[0]
    # RM-320 boots at 896 MiB on both 20.0.016 and 35.0.001. At 960 and
    # 1024 MiB, critical startup applications fail before reaching standby.
    if boardId == "nokia-n95-8gb-rm320":
        return 896
    # RM-55 11.0.034 reaches the phone UI at 256 MiB. The font and bitmap
    # server fails at 512, 896 and 1024 MiB, before the startup service runs.
    if boardId == "nokia-n93-rm55":
        return 256
    return MAX_MB


def _checkSpace(megabytes):
    try:
        free = shutil.disk_usage("/dev/shm").free
    except OSError as errorDetails:
        raise ValueError(
            "Unable to check shared memory in the emulator. Choose Default RAM."
        ) from errorDetails
    if free < megabytes * 1024 * 1024:
        raise ValueError(
            f"The emulator needs {megabytes} MiB in /dev/shm. Only {free // (1024 * 1024)} MiB "
            "is free. Choose a smaller size or Default RAM."
        )


def _verify(instance, inst, expected):
    actual = instance.profile(inst)["board"]["ram_mb"]
    if type(actual) is not int or actual != expected:
        raise ValueError("The emulator profile does not match the selected RAM size.")


def configure(name, model, megabytes):
    """Apply board defaults and an optional RAM override for the next boot."""
    # Firmware overlays share a board but own separate instances and drives.
    # Retain the full engine ID for the instance and drive ownership checks.
    boardId, separator, profile = model.partition("@")
    if boardId not in DEFAULT_MB or (separator and (not profile or boardId in _FIXED_MB)):
        raise ValueError("Unknown phone memory profile.")
    default = DEFAULT_MB[boardId]
    maximum = maximumPhoneMb(boardId)
    if type(megabytes) is not int or (megabytes != 0 and not default <= megabytes <= maximum):
        raise ValueError(f"Choose Default RAM or a whole number from {default} to {maximum} MiB.")
    if model in _FIXED_MB:
        if megabytes:
            raise ValueError("This phone has fixed RAM.")
        return default

    import instance  # Qembian tools are available only in the guest.

    original = instance.read(instance.valid_name(name))
    if original.get("name") != name or instance.device_id(original) != model:
        raise ValueError("The selected phone does not match this emulator instance.")
    directory = Path(original["_dir"])
    mark = directory / "device"
    if mark.exists() and mark.read_text(encoding="utf-8").strip() != model:
        raise ValueError("The saved drives belong to a different phone profile.")
    if instance.running(original):
        raise ValueError("Stop the virtual phone before changing RAM.")
    if megabytes:
        _checkSpace(megabytes)

    effective = megabytes or default
    candidate = deepcopy(original)
    overrides = candidate.setdefault("overrides", {})
    if not isinstance(overrides, dict) or not isinstance(overrides.get("board", {}), dict):
        raise ValueError("Invalid board settings in instance.toml.")
    board = overrides.setdefault("board", {})
    previous = board.get("ram_mb", default)
    if boardId == "nokia-n95-rm159":
        # The original N95 uses a portrait panel. Its landscape camera
        # writes full 320-pixel rows instead of the 240-pixel portrait pitch.
        display = board.setdefault("display", {})
        if not isinstance(display, dict):
            raise ValueError("Invalid display settings in instance.toml.")
        display.setdefault("line_pitch_turned", 320 * 4)
    if megabytes:
        board["ram_mb"] = megabytes
    elif "ram_mb" in board:
        del board["ram_mb"]
        if not board:
            del overrides["board"]
        if not overrides:
            del candidate["overrides"]
    elif not board:
        # Do not persist an empty board table created by setdefault.
        candidate = original
    if candidate == original:
        _verify(instance, original, effective)
        return effective

    # The vendor serializer writes a specific set of TOML fields. Check a
    # staged round trip before replacing the config, preserving future fields
    # by refusing a lossy update. Drives and saved sessions stay in place.
    with TemporaryDirectory(prefix=".memory-", dir=directory) as staging:
        candidate["_dir"] = staging
        instance.write(candidate)
        saved = instance.read(staging)
        if saved != candidate:
            raise ValueError(
                "The emulator cannot preserve all existing phone settings. RAM is unchanged."
            )
        _verify(instance, saved, effective)
        if previous != effective and any((directory / "snaps").glob("*/state.bin")):
            warnings.warn(
                "Saved snapshots require their original RAM size. Select it before restoring "
                "a snapshot.",
                RuntimeWarning,
                stacklevel=2,
            )
        if instance.running(original) or instance.read(name) != original:
            raise ValueError(
                "The phone started or its settings changed. Stop the phone and try again."
            )
        os.replace(Path(staging) / "instance.toml", directory / "instance.toml")
    return effective
