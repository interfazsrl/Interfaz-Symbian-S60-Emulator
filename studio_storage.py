"""Select persistent Syborg volumes on a stopped phone.

An image's length is the block device capacity. A hard link for each size
keeps inactive volumes intact when the active directory entry changes.
"""
import os
from pathlib import Path
import subprocess as sp
import tempfile


def _format(image, mb):
    with image.open('xb') as f:
        f.truncate(mb * 1048576)
    # FAT16 on small volumes, FAT32 for larger drives. No MBR on Syborg.
    sp.run(['mformat', '-i', image] + (['-F'] if mb >= 512 else []) + ['::'],
           check=True, stdout=sp.DEVNULL, stdin=sp.DEVNULL, timeout=60)
    sp.run(['mdir', '-i', image, '::/'], check=True, stdout=sp.DEVNULL,
           stdin=sp.DEVNULL, timeout=30)


def _select(folder, image, mb, default_mb, *, format_default=False):
    active = folder / image
    library = folder / '.volumes' / image
    default = library / 'default'
    if any(p.is_symlink() for p in (folder, active, library, library.parent, default)):
        raise ValueError('Unexpected linked drive path. The current drive was left untouched.')
    present = active.exists()
    if not mb and not library.exists() and (present or not format_default):
        return False
    library.mkdir(mode=0o700, parents=True, exist_ok=True)
    if present:
        if not active.is_file():
            raise ValueError('Invalid drive file.')
        if not any(item.is_file() and item.samefile(active) for item in library.iterdir()):
            if default.exists():
                raise ValueError('The current drive has changed outside the emulator. Both copies were kept.')
            os.link(active, default)
    effective = default.stat().st_size if default.exists() else default_mb * 1048576
    target = default if not mb or mb * 1048576 == effective else library / f'{mb}MB'
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError('Invalid saved volume.')
    if target != default and target.exists() and target.stat().st_size != mb * 1048576:
        raise ValueError('The saved volume is incomplete. It was not reformatted.')
    if target.exists() and present and target.samefile(active):
        return False
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        swap = Path(temp) / image
        if not target.exists():
            if target == default and not format_default:
                # The user selected custom before a first normal start. Let
                # Qembian initialize the default drive from its own UDA.
                if present:
                    active.rename(swap)
                return False
            _format(swap, default_mb if target == default else mb)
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


def select_volumes(side, model, internal, external, *, external_only=False):
    import device
    import instance
    inst = instance.read(side.name)
    if (instance.device_id(inst) != model or Path(inst['_dir']).resolve() != side.resolve()
            or side.is_symlink() or instance.running(inst)):
        raise ValueError('Stop the selected virtual phone before changing storage.')
    mark = side / 'device'
    if mark.is_symlink() or (mark.exists() and mark.read_text(encoding='utf-8').strip() != model):
        raise ValueError('The saved drives belong to a different phone profile.')
    if any(type(n) is not int or (n != 0 and not 32 <= n <= limit)
           for n, limit in ((internal, 2048), (external, 4096))):
        raise ValueError('Storage capacity is outside the supported range.')
    profile = instance.profile(inst)
    sizes = device.drive_sizes(profile)
    requested = []
    for kind, file, value in (('nvmem', 'nvmemory.img', internal), ('nvmem2', 'nvmemory2.img', external)):
        if kind == 'nvmem' and external_only:
            continue
        if kind not in sizes:
            if value:
                raise ValueError('The firmware has no corresponding storage device.')
            continue
        size = sizes[kind]
        mb = int(size[:-1]) * (1024 if size[-1].upper() == 'G' else 1)
        requested.append((kind, file, value, mb))
    fresh = False
    folder = side / 'drives'
    for kind, file, value, mb in requested:
        # A blank E: can trigger a full-device format on first boot, even on
        # 1 GiB phones. Initialize only new cards without a factory data layer.
        format_card = kind == 'nvmem2' and not device.uda_image(profile, 'E')
        created = _select(folder, file, value, mb, format_default=format_card)
        if kind == 'nvmem':
            fresh = created
    return fresh


def defaults(side, internal, external):
    values = []
    for file, value in [('nvmemory.img', internal), ('nvmemory2.img', external)]:
        path = side / 'drives' / file
        original = path.parent / '.volumes' / file / 'default'
        if original.is_file():
            path = original
        elif value:
            values.append(0)
            continue
        values.append(round(path.stat().st_size / 1048576) if path.is_file() else 0)
    return values
