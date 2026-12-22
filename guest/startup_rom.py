"""Recompose affected phones with an EStart-compatible drive map."""
from contextlib import redirect_stdout
import hashlib
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


_MODELS = {'nokia-e72-rm530', 'nokia-e71-rm346', 'nokia-n95-rm159'}
_MAP = 'ESTARTCOMP.TXT'
_OUTPUTS = ('boot.img.rofs', 'boot.img')


def _complete(folder):
    return all((folder / f).is_file() and not (folder / f).is_symlink()
               and (folder / f).stat().st_size for f in _OUTPUTS)


def _fingerprint(original, model, drive_map):
    digest = hashlib.sha256(Path(__file__).read_bytes())
    digest.update(model.encode())
    digest.update(drive_map)
    for path in (original / 'hybrid.img', original / 'kernel-side.img',
                 original / 'core-flat.img', original / 'core.json', *sorted(original.glob('rofs*.img'))):
        stat = path.stat()
        digest.update(f'{path.name}:{stat.st_size}:{stat.st_mtime_ns}\n'.encode())
    return digest.hexdigest()[:16]


def startup_rom(name, model):
    """Return a private --rom path for sydb, or None for an unaffected image."""
    if model.partition('@')[0] not in _MODELS:
        return None
    import device
    import instance

    inst = instance.read(instance.valid_name(name))
    if inst.get('name') != name or instance.device_id(inst) != model:
        raise ValueError('The selected phone does not match this ROM.')
    profile = device.load(model)
    raw = Path(device.device_file(profile, _MAP)).read_bytes()
    # EStart loops in its tokenizer if lines are separated with LF alone.
    # Keep the drive assignments and all firmware-specific bytes unchanged.
    drive_map = raw.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
    if raw == drive_map:
        return None

    original = Path(device.build_dir(profile))
    cache = Path(inst['_dir']) / 'startup' / _fingerprint(original, model, drive_map)
    if cache.parent.is_symlink() or cache.is_symlink():
        raise ValueError('Invalid startup image cache.')
    if _complete(cache):
        return str(cache / 'boot.img')
    if instance.running(inst):
        raise ValueError('Stop the virtual phone before preparing its startup image.')
    cache.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cache.parent) as tmp:
        stage = Path(tmp)
        (stage / _MAP).write_bytes(drive_map)
        # Override the lookup directory on a copy, including for firmware
        # variants. Reuse the compiled ARM kernel and original ROFS inputs.
        staged = dict(profile, _dirs=[tmp, *profile['_dirs']])
        previous = {key: os.environ.get(key) for key in ('SYBORG_DEVICE', 'SYBORG_BASEPORT')}
        search_path = sys.path.copy()
        try:
            with redirect_stdout(sys.stderr):
                device.build(staged, standins=False, hosted_kernel=str(original / 'kernel-side.img'),
                             out=str(stage / 'boot.img'))
        finally:
            sys.path[:] = search_path
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        if not _complete(stage):
            raise RuntimeError('The startup image is incomplete.')
        cache.mkdir(exist_ok=True)
        for filename in _OUTPUTS:
            (stage / filename).replace(cache / filename)
    return str(cache / 'boot.img')
