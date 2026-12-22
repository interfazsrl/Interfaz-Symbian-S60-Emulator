"""Build the opt-in EKA1 camera variant from the installed Linux engine."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


def _inject(source):
    """Replace only the simulated RGB source, including the JPEG encoder's pixels."""
    pixel = 'static void cam_pixel(unsigned x, unsigned y, unsigned w, unsigned h, uint32_t frame, uint8_t rgb[3])\n{'
    fill = 'uint32_t ngage_cam_fill(NgageCam *c, uint8_t *dst, uint32_t bytes)\n{'
    if source.count(pixel) != 1 or source.count(fill) != 1:
        raise RuntimeError('The installed EKA1 camera core is not supported.')
    source = source.replace(fill, fill + '\n    ifz_live = ifz_read_frame();')
    source = source.replace(pixel, pixel + '''
    if (ifz_live) {
        ifz_sample(x, y, w, h, rgb);
        return;
    }''')
    return '#include "camera_frame.h"\n' + source


def _block(plan, start):
    block = re.search(r'^' + start + r'[^\n]*\n(?:[ \t]+[^\n]*\n)*', plan + '\n', re.MULTILINE)
    if not block:
        raise RuntimeError('Missing EKA1 camera build rule: ' + start)
    # Meson may assign a shared link pool. This private build has a single linker.
    return re.sub(r'^[ \t]+pool = .*\n', '', block.group(), flags=re.MULTILINE)


def _plan(plan, target, scratch):
    """Copy just two Meson edges. No vendor object, generator or helper can run."""
    obj = r'(\S*hw_arm_ngage_cam\.c\.o)'
    match = re.search(r'^build ' + obj + r': c_COMPILER (\S+/ngage_cam\.c)(?:\s|$)', plan, re.MULTILINE)
    if not match:
        raise RuntimeError('Missing EKA1 camera source in the installed engine.')
    camera, source = match.groups()
    compile_edge = _block(plan, 'build ' + re.escape(camera) + ': c_COMPILER ')
    link_edge = _block(plan, 'build ' + re.escape(target) + ': c_LINKER_RSP ')
    if camera not in link_edge or (target == 'qemu-studio-n70' and 'studio-soc.o' not in link_edge):
        raise RuntimeError('Unexpected EKA1 camera link inputs.')
    # The base engine is already built. Only explicit inputs go in the response
    # file. The implicit and order-only prerequisites may be phony Meson targets.
    def stage(edge):
        line, variables = edge.split('\n', 1)
        edge = line.split(' |', 1)[0] + '\n' + variables
        return edge.replace(camera, scratch + '/camera.o').replace(source, scratch + '/camera.c')

    return source, '\n'.join((
        'builddir = ' + scratch,
        _block(plan, r'rule c_COMPILER$'),
        _block(plan, r'rule c_LINKER_RSP$'),
        stage(compile_edge),
        stage(link_edge).replace('build ' + target + ':', 'build ' + scratch + '/engine:'),
    ))


def camera_engine(base_executable):
    """Return a separate executable. Set IFZ_CAMERA_FRAME before starting QEMU."""
    base = Path(base_executable).resolve(strict=True)
    folder = base.parent
    if base.name not in ('qemu-system-arm', 'qemu-studio-n70'):
        raise ValueError('Expected an EKA1 QEMU executable.')
    n70 = base.name == 'qemu-studio-n70'
    target = folder / ('qemu-studio-camera-n70' if n70 else 'qemu-studio-camera')
    stamp = target.with_suffix('.sha256')
    plan = folder / ('studio.ninja' if n70 else 'build.ninja')
    helper = Path(__file__)
    header = helper.with_name('camera_frame.h')
    digest = hashlib.sha256(helper.read_bytes() + header.read_bytes())
    for item in (base, plan):
        info = item.stat()
        digest.update(f'{item.name}:{info.st_size}:{info.st_mtime_ns}'.encode())
    version = digest.hexdigest()
    if target.is_file() and os.access(target, os.X_OK) and stamp.is_file() and stamp.read_text() == version:
        return str(target)

    with TemporaryDirectory(prefix='.ifz-camera-', dir=folder) as temp:
        stage = Path(temp)
        src, rules = _plan(plan.read_text(encoding='utf-8'), base.name, stage.name)
        source = folder / src
        (stage / 'camera.c').write_text(_inject(source.read_text(encoding='utf-8')), encoding='utf-8')
        (stage / 'ngage_cam.h').write_bytes(source.with_suffix('.h').read_bytes())
        (stage / header.name).write_bytes(header.read_bytes())
        (stage / 'camera.ninja').write_text(rules, encoding='utf-8')
        result = subprocess.run(
            ['ninja', '-f', stage.name + '/camera.ninja', stage.name + '/engine'],
            cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors='replace')
        if result.returncode:
            raise RuntimeError('Could not build the EKA1 camera engine.\n' + result.stdout[-2000:])
        (stage / 'stamp').write_text(version)
        (stage / 'engine').replace(target)
        (stage / 'stamp').replace(stamp)
    return str(target)
