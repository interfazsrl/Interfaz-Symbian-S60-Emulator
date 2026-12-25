"""Select persistent Syborg volumes on a stopped phone.

An image's length is the block device capacity. A hard link for each size
keeps inactive volumes intact when the active directory entry changes.
"""

import os
import subprocess
import tempfile
from pathlib import Path


def _format(image, megabytes):
    with image.open("xb") as volumeFile:
        volumeFile.truncate(megabytes * 1048576)
    # FAT16 on small volumes, FAT32 for larger drives. No MBR on Syborg.
    if megabytes >= 512:
        formatOptions = ["-F"]
    else:
        formatOptions = []
    subprocess.run(
        ["mformat", "-i", image] + formatOptions + ["::"],
        check=True,
        stdout=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )
    subprocess.run(
        ["mdir", "-i", image, "::/"],
        check=True,
        stdout=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        timeout=30,
    )


def _select(folder, image, megabytes, defaultMb, *, formatDefault=False):
    active = folder / image
    library = folder / ".volumes" / image
    default = library / "default"
    if any(
        volumePath.is_symlink() for volumePath in (folder, active, library, library.parent, default)
    ):
        raise ValueError("Unexpected linked drive path. The current drive was left untouched.")
    present = active.exists()
    if not megabytes and not library.exists() and (present or not formatDefault):
        return False
    library.mkdir(mode=0o700, parents=True, exist_ok=True)
    if present:
        if not active.is_file():
            raise ValueError("Invalid drive file.")
        if not any(item.is_file() and item.samefile(active) for item in library.iterdir()):
            if default.exists():
                raise ValueError(
                    "The current drive has changed outside the emulator. Both copies were kept."
                )
            os.link(active, default)
    if default.exists():
        effective = default.stat().st_size
    else:
        effective = defaultMb * 1048576
    if not megabytes or megabytes * 1048576 == effective:
        target = default
    else:
        target = library / f"{megabytes}MB"
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError("Invalid saved volume.")
    if target != default and target.exists() and target.stat().st_size != megabytes * 1048576:
        raise ValueError("The saved volume is incomplete. It was not reformatted.")
    if target.exists() and present and target.samefile(active):
        return False
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        swap = Path(temp) / image
        if not target.exists():
            if target == default and not formatDefault:
                # The user selected custom before a first normal start. Let
                # Qembian initialize the default drive from its own UDA.
                if present:
                    active.rename(swap)
                return False
            if target == default:
                _format(swap, defaultMb)
            else:
                _format(swap, megabytes)
            os.link(swap, target)
            created = True
        else:
            os.link(target, swap)
            created = False
        if present:
            os.replace(swap, active)
        else:
            # Never replace a first drive published by another process.
            try:
                os.link(swap, active)
            except FileExistsError:
                if created and target.samefile(swap):
                    target.unlink()
                raise
        return created


def selectVolumes(side, model, internal, external, *, externalOnly=False):
    import device
    import instance

    inst = instance.read(side.name)
    if (
        instance.device_id(inst) != model
        or Path(inst["_dir"]).resolve() != side.resolve()
        or side.is_symlink()
        or instance.running(inst)
    ):
        raise ValueError("Stop the selected virtual phone before changing storage.")
    mark = side / "device"
    if mark.is_symlink() or (mark.exists() and mark.read_text(encoding="utf-8").strip() != model):
        raise ValueError("The saved drives belong to a different phone profile.")
    if any(
        type(requestedSize) is not int or (requestedSize != 0 and not 32 <= requestedSize <= limit)
        for requestedSize, limit in ((internal, 2048), (external, 4096))
    ):
        raise ValueError("Storage capacity is outside the supported range.")
    profile = instance.profile(inst)
    sizes = device.drive_sizes(profile)
    requested = []
    for kind, file, value in (
        ("nvmem", "nvmemory.img", internal),
        ("nvmem2", "nvmemory2.img", external),
    ):
        if kind == "nvmem" and externalOnly:
            continue
        if kind not in sizes:
            if value:
                raise ValueError("The firmware has no corresponding storage device.")
            continue
        size = sizes[kind]
        if size[-1].upper() == "G":
            sizeMultiplier = 1024
        else:
            sizeMultiplier = 1
        megabytes = int(size[:-1]) * sizeMultiplier
        requested.append((kind, file, value, megabytes))
    fresh = False
    folder = side / "drives"
    for kind, file, value, megabytes in requested:
        # A blank E: can trigger a full-device format on first boot, even on
        # 1 GiB phones. Initialize only new cards without a factory data layer.
        formatCard = kind == "nvmem2" and not device.uda_image(profile, "E")
        created = _select(folder, file, value, megabytes, formatDefault=formatCard)
        if kind == "nvmem":
            fresh = created
    return fresh


def defaults(side, internal, external):
    values = []
    for file, value in [("nvmemory.img", internal), ("nvmemory2.img", external)]:
        path = side / "drives" / file
        original = path.parent / ".volumes" / file / "default"
        if original.is_file():
            path = original
        elif value:
            values.append(0)
            continue
        if path.is_file():
            values.append(round(path.stat().st_size / 1048576))
        else:
            values.append(0)
    return values
