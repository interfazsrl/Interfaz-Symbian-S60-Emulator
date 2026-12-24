"""Connect native phone camera engines to an opt-in sensor on a private boot image."""
import hashlib
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import zlib


_HEADER = 4096
_LIBRARY = 'IFZC.dll'
_CLIENT = 'CAEENGINE.DLL'
_ECAM_UID = 0x101FB4C3
_ROFS = frozenset(('nokia-n93-rm55', 'nokia-e71-rm346', 'nokia-n73-rm132'))
_MODERN = frozenset(('nokia-5800-rm356', 'nokia-808-rm807', 'nokia-e72-rm530'))
_N95 = frozenset(('nokia-n95-8gb-rm320', 'nokia-n95-rm159'))
_XIP = _MODERN | _N95 | {'nokia-3250-rm38'}
CAMERA_BOARDS = _ROFS | _XIP


def build_provider(sdk, run, model=None):
    """Prefer the engine's PDK. Older installations can use a separate FP1 SDK."""
    source = Path('studio-guest')
    pdk = Path('build/epocroot/epoc32')
    archive = Path('cache/pdk4.0a/binaries_armv5_lib.7z.zip')
    if (pdk / 'include/ecam.h').is_file() and archive.is_file():
        sdk = pdk
    version = hashlib.sha256((sdk / 'include/ecam.h').read_bytes())
    gce = sdk == pdk and (model or '').partition('@')[0] == 'nokia-808-rm807'
    rm55 = (model or '').partition('@')[0] == 'nokia-n93-rm55'
    if rm55:
        version.update(b'camera-rm55')
        for item in ('video93.def', 'video93.h', 'video93_clip.h'):
            version.update((source / item).read_bytes())
    if gce:
        version.update(b'camera-gce')
    if sdk == pdk:
        version.update(archive.read_bytes())
    for item in ('build_camera93.sh', 'camera93.def', 'camera93.cpp', 'camera93_sensor.h', 'camera93_base.h'):
        version.update((source / item).read_bytes())
    dest = Path('build/studio-camera93') / version.hexdigest()[:24]
    dll = dest / 'ecam.dll'
    if not dll.is_file():
        flags = ['gce'] if gce else ['rm55'] if rm55 else []
        run('bash', source / 'build_camera93.sh', dest, sdk.resolve(), *flags)
    return dll


_RECORDER = (35, 36, 37, 38, 40, 44, 45, 49, 50, 51, 52, 53, 54, 58, 79, 80, 84, 91)


def _client(raw, exports, mojave=False, video=False):
    """Rebind the camera engine in its private boot copy."""
    import e32load

    try:
        h, data = e32load.parse_bytes(raw)
    except SystemExit as exc:
        raise ValueError('Unsupported camera engine compression.') from exc
    header = h['codeoff']
    if h['uid3'] != 0x101F8569 or h['flags'] >> 28 & 7 != 1 or not 0x9c <= header < len(data):
        raise ValueError('Unrecognized camera engine.')
    out = bytearray(data)
    start = h['importoff']
    pos = start + 4
    found = False
    for _ in range(h['dllrefcount']):
        offset, count = struct.unpack_from('<II', out, pos)
        name = start + offset
        pos += 8
        if count > (len(out) - pos) // 4:
            raise ValueError('Invalid camera engine imports.')
        lib = out[name:out.index(0, name)].lower()
        if video and lib == b'mediaclientvideo{000a0000}[101f4569].dll':
            # Only RM-55's CAE engine gets the local recorder. Keep unknown
            # media interfaces intact, including all system video players.
            entries = struct.unpack_from(f'<{count}I', out, pos)
            numbers = [struct.unpack_from('<H', out, header + entry)[0] for entry in entries]
            if exports == 14 + len(_RECORDER) and set(numbers) == set(_RECORDER):
                for entry, ordinal in zip(entries, numbers):
                    struct.pack_into('<H', out, header + entry, 15 + _RECORDER.index(ordinal))
                module = b'ifzc{000a0000}[101fb4c3].dll\0'
                out[name:name+len(module)] = module
        elif lib == b'ecam{000a0000}[101fb4c3].dll':
            for entry in struct.unpack_from(f'<{count}I', out, pos):
                ordinal, = struct.unpack_from('<H', out, header + entry)
                if mojave and ordinal == 3:
                    # The E71 and N73 use the older CamMojave factory
                    # and require the Nokia rear lens extensions.
                    ordinal = 14
                    struct.pack_into('<H', out, header + entry, ordinal)
                if not 1 <= ordinal <= exports:
                    raise ValueError('Missing ECAM ordinal in the camera provider.')
            # Keep the UID, module version and all table offsets intact.
            out[name:name+4] = b'ifzc'
            found = True
        pos += 4 * count
    if not found:
        raise ValueError('The selected camera engine has no compatible ECAM import.')
    if h['comp']:
        # e32load has expanded the E32 body. Update its header for the native loader.
        struct.pack_into('<I', out, 0x1c, 0)
        struct.pack_into('<I', out, 0x14, 0xc90fdaa2)
        struct.pack_into('<I', out, 0x14, ~zlib.crc32(out[:header], 0xffffffff) & 0xffffffff)
    return out


def _overlay(flash, provider, mojave=False, video=False):
    """Return a SYBROFS header and a flash copy with the two camera files."""
    import rofs

    if (len(provider) < 0x9c or provider[16:20] != b'EPOC' or
            struct.unpack_from('<III', provider) != (0x10000079, 0x1000008d, _ECAM_UID)):
        raise ValueError('Invalid camera provider.')
    exports, = struct.unpack_from('<I', provider, 0x5c)
    if (flash[:8] != b'SYBROFS\0' or len(flash) < _HEADER + 48 or
            struct.unpack_from('<II', flash, 8) != (len(flash) - _HEADER, 0)):
        raise ValueError('Unexpected flash layout.')
    head = bytearray(flash[:_HEADER])
    data = bytearray(memoryview(flash)[_HEADER:])
    limit, = struct.unpack_from('<I', data, 44)
    if data[:4] != b'ROFS' or limit < 48:
        raise ValueError('Invalid ROFS image.')

    # ROFx holds a merged directory with absolute offsets in the combined
    # partition. Supply that directory to Qembian's parser at offset zero.
    ext = limit if limit < len(data) else 0
    original = data[:48]
    if ext:
        if ext + 48 > len(data) or data[ext:ext+4] != b'ROFx':
            raise ValueError('Unrecognized ROFS extension.')
        data[4:48] = data[ext+4:ext+48]
        limit = ext + struct.unpack_from('<I', data, 44)[0]
    root = rofs.parse_tree(data)
    node = root
    for part in ('sys', 'bin'):
        node = next((child for child in node['dirs'] if child['entry']['name'].lower() == part), None)
        if node is None:
            raise ValueError('Camera system directory missing.')
    files = node['files']
    client = next((item for item in files if item['name'].upper() == _CLIENT), None)
    if client is None or any(item['name'].lower() == _LIBRARY.lower() for item in files):
        raise ValueError('Unsupported camera layout.')

    def append(blob):
        data.extend(b'\xff' * (-len(data) % 4))
        address = len(data)
        data.extend(blob)
        return address

    program = _client(bytes(data[client['addr']:client['addr']+client['size']]), exports, mojave, video)
    client.update(addr=append(program), size=len(program))
    files.append(dict(client, name=_LIBRARY, addr=append(provider), size=len(provider), uids=provider[:16]))
    directory = append(b'')
    region, tree_size, files_size = rofs.serialize_tree(root, directory)
    if directory + len(region) > limit:
        raise ValueError('The flash has no room for the camera provider.')
    data.extend(region)
    data[:48] = original
    struct.pack_into('<IIII', data, ext+8, directory, tree_size, directory+tree_size, files_size)
    struct.pack_into('<I', data, ext+36, len(data)-ext)
    struct.pack_into('<I', head, 8, len(data))
    return head, data


def _xip(kernel, provider, modern=False, n95=False):
    """Link the adapter alongside an execute-in-place camera engine.

    Qembian maps the composition as one page-aligned ROM. A camera provider
    with no writable globals can share that mapping. Resolve its references
    against this phone's actual SDK ordinals. Bind the native camera engine,
    plus the ECAM factories for clients loaded from ROFS on newer phones.
    """
    import e32load
    import romimg

    rom = romimg.Rom(kernel)
    if rom.size != len(kernel) or len(kernel) % 4096 or rom.comptype:
        raise ValueError('Unsupported emulator image layout.')
    modules = {item['path'].split('/')[-1].lower(): rom.image(item['addr'])
               for item in rom.walk() if romimg.is_image(rom, item)}
    camera = modules.get('ecam.dll', {})
    engine = modules.get(_CLIENT.lower(), {})
    if camera.get('uid3') != _ECAM_UID or engine.get('uid3') != 0x101F8569:
        raise ValueError('Missing XIP camera engine.')
    header, image = e32load.parse_bytes(provider)
    start, size, base = header['codeoff'], header['codesize'], header['codebase']
    target = rom.base + len(kernel)
    if (header['uid3'] != _ECAM_UID or header['datasize'] or header['bss'] or
            header['expdircount'] != 14 or start + size > len(image) or target + size >= 2**32):
        raise ValueError('Expected a stateless camera provider.')
    code = bytearray(image[start:start+size])
    for offset, kind in e32load.relocs(image, header['codereloff']):
        word, = struct.unpack_from('<I', code, offset)
        if kind not in (0x1000, 0x3000) or not base <= word < base + size:
            raise ValueError('Unsupported camera relocation.')
        struct.pack_into('<I', code, offset, target + word - base)

    # Resolve each ordinal against a real library in this composition.
    pos = header['importoff'] + 4
    for _ in range(header['dllrefcount']):
        name, count = struct.unpack_from('<II', image, pos)
        pos += 8
        dll = image[header['importoff']+name:].split(b'\0', 1)[0].split(b'{')[0]
        lib = modules.get(dll.decode('ascii').lower() + '.dll')
        if not lib:
            raise ValueError('Missing XIP camera dependency.')
        for off in struct.unpack_from(f'<{count}I', image, pos):
            ordinal, addend = struct.unpack_from('<HH', code, off)
            if not 1 <= ordinal <= lib['expcount']:
                raise ValueError('Unsupported XIP camera dependency.')
            addr = rom.u32(lib['expdir'] + (ordinal-1)*4) + addend
            if not rom.inrom(addr):
                raise ValueError('Unresolved XIP camera dependency.')
            struct.pack_into('<I', code, off, addr)
        pos += count*4

    result = bytearray(kernel)

    def entry_point(index):
        word, = struct.unpack_from('<I', image, header['expdiroff'] + (index-1)*4)
        if not base <= word < base + size:
            raise ValueError('Invalid camera entry point.')
        return target + word - base

    def bind(client, library, ordinal, index):
        first = client['code'] - rom.base
        end = first + client['codesize']
        if not 0 < first < end <= len(kernel) or library['expcount'] < ordinal:
            raise ValueError('Invalid XIP camera layout.')
        old = rom.u32(library['expdir'] + (ordinal-1)*4)
        match = struct.pack('<II', 0xE51FF004, old)
        pos = kernel.find(match, first, end)
        if pos < 0 or kernel.find(match, pos+8, end) >= 0:
            raise ValueError('Unknown camera import layout.')
        struct.pack_into('<I', result, pos+4, entry_point(index))

    # The N95 mode handler runs inside SysAp. The stock RR server needs
    # physical hardware and panics on enumeration when auto-rotate is on.
    # Keep these bindings local to the two known clients of the virtual sensor.
    sensor = modules.get('rrsensorapi.dll', {})
    mode = modules.get('devicemodehandlerplugin.dll', {})
    if n95 and mode.get('uid3') == 0x10207133 and sensor.get('uid3') == 0x10273022:
        bind(mode, sensor, 1, 10)
        bind(mode, sensor, 2, 11)
        # This plugin consumes three signed bytes on key zero. Use the
        # virtual publisher's own category, leaving Nokia's namespace alone.
        first = mode['code'] - rom.base
        end = first + mode['codesize']
        category = struct.pack('<I', 0x20000581)
        if kernel.count(category, first, end) == 1:
            struct.pack_into('<I', result, kernel.index(category, first, end), 0xe0a70224)
    mojave = modules.get('cammojave.exe')
    if mojave:
        if mojave['uid3'] != 0x101ffa86 or sensor.get('uid3') != 0x10273022:
            raise ValueError('Unsupported CamMojave sensor interface.')
        for ordinal in range(1, 5):
            bind(mojave, sensor, ordinal, 9 + ordinal)
    bind(engine, camera, 2, 2)
    bind(engine, camera, 3, 14 if mojave else 3)
    if camera['expcount'] >= 17:
        bind(engine, camera, 17, 9)
    if modern:
        # cameraapp.exe also constructs a camera directly. It must see the
        # same sensor as CAE when it enumerates, opens or duplicates a lens.
        first = camera['expdir'] - rom.base
        if camera['expcount'] < 17 or not 0 < first <= len(kernel) - 17*4:
            raise ValueError('Unsupported ECAM factory table.')
        for ordinal, index in ((2, 2), (3, 3), (15, 8), (17, 9)):
            struct.pack_into('<I', result, first + (ordinal-1)*4, entry_point(index))
    result.extend(code)
    result.extend(bytes(-len(result) % 4096))
    for offset in (144, 240, 244):
        struct.pack_into('<I', result, offset, len(result))
    return result


def camera_rom(name, model, dll='build/studio-camera93/ecam.dll', base_rom=None):
    """Return a cached --rom path for this instance. Never write the source images."""
    board = model.partition('@')[0]
    if board not in CAMERA_BOARDS:
        return base_rom
    import device
    import instance

    inst = instance.read(instance.valid_name(name))
    if inst.get('name') != name or instance.device_id(inst) != model:
        raise ValueError('The selected phone does not match the camera ROM.')
    base = Path(base_rom) if base_rom else Path(device.build_dir(device.load(model))) / 'hybrid.img'
    provider = Path(dll).read_bytes()
    kernel = base.read_bytes()
    source_fs = Path(str(base) + '.rofs')
    flash = source_fs.read_bytes() if board in _ROFS or source_fs.is_file() else b''
    digest = hashlib.sha256(Path(__file__).read_bytes())
    for payload in (kernel, flash, provider):
        digest.update(hashlib.sha256(payload).digest())
    cache = Path(inst['_dir']) / 'camera93' / digest.hexdigest()[:24]
    if cache.parent.is_symlink() or cache.is_symlink():
        raise ValueError('Invalid camera image cache.')
    rom = cache / 'boot.img'
    fs = cache / 'boot.img.rofs'
    files = (rom, fs) if flash else (rom,)
    if all(p.is_file() and not p.is_symlink() and p.stat().st_size for p in files):
        return str(rom)
    if instance.running(inst):
        raise ValueError('Stop the virtual phone before preparing its camera.')
    if board in _XIP:
        import romimg
        try:
            kernel = _xip(kernel, provider, board in _MODERN, n95=board in _N95)
        except (romimg.RomError, SystemExit) as exc:
            raise ValueError('Unsupported native camera image.') from exc
        head, partition = b'', flash
    else:
        head, partition = _overlay(flash, provider, board in ('nokia-e71-rm346', 'nokia-n73-rm132'),
                                   video=board == 'nokia-n93-rm55')
    cache.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cache.parent) as tmp:
        stage = Path(tmp)
        (stage / rom.name).write_bytes(kernel)
        cache.mkdir(exist_ok=True)
        if flash:
            with (stage / fs.name).open('wb') as out:
                out.write(head)
                out.write(partition)
            (stage / fs.name).replace(fs)
        (stage / rom.name).replace(rom)
    return str(rom)
