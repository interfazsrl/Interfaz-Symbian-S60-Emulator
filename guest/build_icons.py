"""Build a private N95 8GB ROM with frame-safe Symbian GLES diagnostics.

Run from the Qembian tree inside the offline guest. Only the per-phone cache
is written. Reuse the phone's compiled ARM kernel and firmware inventory.
"""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


MODEL = 'nokia-n95-8gb-rm320'


def fix_frame_logging(source):
    """Callers built without a frame pointer cannot be walked from ARM C."""
    marker = '__builtin_return_address(1)'
    if source.count(marker) != 1:
        raise ValueError('Unexpected GLES logging source. Check this Qembian build.')
    return source.replace(marker, '__builtin_return_address(0)')


def _paths(name, model):
    import device
    import instance

    inst = instance.read(instance.valid_name(name))
    if inst.get('name') != name or instance.device_id(inst) != model:
        raise ValueError('The selected phone does not match this ROM.')
    root = Path(device.ROOT)
    original = Path(device.build_dir(device.load(model)))
    fingerprint = hashlib.sha256(Path(__file__).read_bytes())
    for helper in ('icon_color.py', 'icon_pixmap.py', 'icon_raster.py'):
        fingerprint.update(Path(__file__).with_name(helper).read_bytes())
    fingerprint.update(model.encode())
    for path in (original / 'hybrid.img', original / 'kernel-side.img',
                 root / 'src/sygl/egl.c', root / 'src/sygl/gl.c'):
        stat = path.stat()
        fingerprint.update(f'{stat.st_size}/{stat.st_mtime_ns}\n'.encode())
    cache = Path(inst['_dir']) / 'icons' / fingerprint.hexdigest()[:16]
    return root, original, cache, inst


def _complete(path):
    return all((path / name).is_file() and (path / name).stat().st_size
               for name in ('icons.img', 'icons.img.rofs'))


def icon_rom(name, model, run):
    """Return a separate --rom path for sydb, or None for other boards."""
    if model.partition('@')[0] != MODEL:
        return None
    _, _, cache, _ = _paths(name, model)
    if not _complete(cache):
        run('python3', '-B', Path(__file__).resolve(), name, model)
        if not _complete(cache):
            raise RuntimeError('The N95 graphics image was not generated.')
    return cache / 'icons.img'


def _compose(root, original, stage, model, kernel=None):
    # A minimal, isolated build tree keeps generated GL data, composition
    # manifests, symbols and logs out of the original profile directories.
    for rel in ('tools', 'src/sygl', 'models/' + MODEL):
        shutil.copytree(root / rel, stage / rel, ignore=shutil.ignore_patterns('__pycache__'))
    for rel in ('platform', 'personalities', 'models/registry.toml', 'src/qemu-syborg/hw/arm/syborg_gl_proto.h'):
        (stage / rel).parent.mkdir(parents=True, exist_ok=True)
        (stage / rel).symlink_to(root / rel)
    tool = Path('build/tools/elf2e32/elf2e32_next')
    (stage / tool).parent.mkdir(parents=True)
    (stage / tool).symlink_to(root / tool)
    profile = stage / original.relative_to(root)
    profile.mkdir(parents=True)
    for path in (original / 'core-flat.img', original / 'core.json', *original.glob('rofs*.img')):
        (profile / path.name).symlink_to(path)
    if (original / 'symindex.json').exists():
        shutil.copyfile(original / 'symindex.json', profile / 'symindex.json')
    source = stage / 'src/sygl'
    for name in ('egl.c', 'gl.c'):
        path = source / name
        path.write_text(fix_frame_logging(path.read_text(encoding='utf-8')), encoding='utf-8')
    from icon_color import apply
    apply(source)
    import icon_raster, icon_pixmap
    icon_pixmap.apply(source)
    icon_raster.apply(source)
    env = dict(os.environ, SYBORG_DEVICE=model, SYBORG_INSTANCE='', SYGL='1',
               QEMBIAN_ROMS=os.environ.get('QEMBIAN_ROMS') or str(root / 'roms'))
    subprocess.run(['bash', 'src/sygl/build-clang.sh', '--device', model], cwd=stage, env=env, check=True)
    # The hosted_kernel argument lets device.build reuse a compiled kernel
    # image. Here that is the existing ARM kernel-side.img, not a host ABI.
    command = ('import sys; sys.path.insert(0, "tools"); import device; '
               'device.build(device.load(sys.argv[1]), standins=False, '
               'hosted_kernel=sys.argv[2], out=sys.argv[3])')
    subprocess.run(['python3', '-I', '-c', command, model, kernel or original / 'kernel-side.img',
                    stage / 'result/icons.img'], cwd=stage, env=env, check=True)


def build(name, model):
    if model.partition('@')[0] != MODEL:
        raise ValueError('This graphics build requires an N95 8GB.')
    sys.path.insert(0, str(Path.cwd() / 'tools'))
    import instance

    root, original, cache, inst = _paths(name, model)
    if _complete(cache):
        return
    if instance.running(inst):
        raise ValueError('Stop the virtual phone before building graphics support.')
    cache.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache.parent) as tmp:
        stage = Path(tmp)
        result = stage / 'result'
        result.mkdir()
        _compose(root, original, stage, model)
        if not _complete(result):
            raise RuntimeError('The N95 graphics build is incomplete.')
        result.rename(cache)


if __name__ == '__main__':
    build(*sys.argv[1:])
