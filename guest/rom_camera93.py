"""Use a private camera provider for CamMojave on the emulated N93."""
import hashlib
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import zlib


_HEADER = 4096
_LIBRARY = 'IFZC.dll'
_CLIENT = 'CAEENGINE.DLL'
_ECAM_UID = 0x101FB4C3


def build_provider(sdk, run):
    """Prefer the engine's PDK. Older installations can use a separate FP1 SDK."""
    source = Path('studio-guest')
    pdk = Path('build/epocroot/epoc32')
    archive = Path('cache/pdk4.0a/binaries_armv5_lib.7z.zip')
    if (pdk / 'include/ecam.h').is_file() and archive.is_file():
        sdk = pdk
    version = hashlib.sha256((sdk / 'include/ecam.h').read_bytes())
    if sdk == pdk:
        version.update(archive.read_bytes())
    for item in ('build_camera93.sh', 'camera93.def', 'camera93.cpp', 'camera93_sensor.h', 'camera93_base.h'):
        version.update((source / item).read_bytes())
    dest = Path('build/studio-camera93') / version.hexdigest()[:24]
    dll = dest / 'ecam.dll'
    if not dll.is_file():
        run('bash', source / 'build_camera93.sh', dest, sdk.resolve())
    return dll


def _client(raw, exports):
    """Rebind only the camera engine's ECAM import in the emulator copy."""
    import e32load

    try:
        h, data = e32load.parse_bytes(raw)
    except SystemExit as exc:
        raise ValueError('Unsupported N93 camera engine compression.') from exc
    header = h['codeoff']
    if h['uid3'] != 0x101F8569 or h['flags'] >> 28 & 7 != 1 or not 0x9c <= header < len(data):
        raise ValueError('Unrecognized N93 camera engine.')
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
        if out[name:out.index(0, name)].lower() == b'ecam{000a0000}[101fb4c3].dll':
            for entry in struct.unpack_from(f'<{count}I', out, pos):
                ordinal, = struct.unpack_from('<H', out, header + entry)
                if not 1 <= ordinal <= exports:
                    raise ValueError('Missing ECAM ordinal in the N93 camera provider.')
            # Keep the UID, module version and all table offsets intact.
            out[name:name+4] = b'ifzc'
            found = True
        pos += 4 * count
    if not found:
        raise ValueError('The selected N93 camera engine has no compatible ECAM import.')
    if h['comp']:
        # e32load has expanded the E32 body. Update its header for the native loader.
        struct.pack_into('<I', out, 0x1c, 0)
        struct.pack_into('<I', out, 0x14, 0xc90fdaa2)
        struct.pack_into('<I', out, 0x14, ~zlib.crc32(out[:header], 0xffffffff) & 0xffffffff)
    return out


def _overlay(flash, provider):
    """Return a SYBROFS header and a flash copy with the two camera files."""
    import rofs

    if (len(provider) < 0x9c or provider[16:20] != b'EPOC' or
            struct.unpack_from('<III', provider) != (0x10000079, 0x1000008d, _ECAM_UID)):
        raise ValueError('Invalid N93 camera provider.')
    exports, = struct.unpack_from('<I', provider, 0x5c)
    if (flash[:8] != b'SYBROFS\0' or len(flash) < _HEADER + 48 or
            struct.unpack_from('<II', flash, 8) != (len(flash) - _HEADER, 0)):
        raise ValueError('Unexpected N93 flash layout.')
    head = bytearray(flash[:_HEADER])
    data = bytearray(memoryview(flash)[_HEADER:])
    limit, = struct.unpack_from('<I', data, 44)
    if data[:4] != b'ROFS' or limit < 48:
        raise ValueError('Invalid N93 ROFS image.')

    # ROFx holds a merged directory with absolute offsets in the combined
    # partition. Supply that directory to Qembian's parser at offset zero.
    ext = limit if limit < len(data) else 0
    original = data[:48]
    if ext:
        if ext + 48 > len(data) or data[ext:ext+4] != b'ROFx':
            raise ValueError('Unrecognized N93 ROFS extension.')
        data[4:48] = data[ext+4:ext+48]
        limit = ext + struct.unpack_from('<I', data, 44)[0]
    root = rofs.parse_tree(data)
    node = root
    for part in ('sys', 'bin'):
        node = next((child for child in node['dirs'] if child['entry']['name'].lower() == part), None)
        if node is None:
            raise ValueError('N93 system directory missing.')
    files = node['files']
    client = next((item for item in files if item['name'].upper() == _CLIENT), None)
    if client is None or any(item['name'].lower() == _LIBRARY.lower() for item in files):
        raise ValueError('Unsupported N93 camera layout.')

    def append(blob):
        data.extend(b'\xff' * (-len(data) % 4))
        address = len(data)
        data.extend(blob)
        return address

    program = _client(bytes(data[client['addr']:client['addr']+client['size']]), exports)
    client.update(addr=append(program), size=len(program))
    files.append(dict(client, name=_LIBRARY, addr=append(provider), size=len(provider), uids=provider[:16]))
    directory = append(b'')
    region, tree_size, files_size = rofs.serialize_tree(root, directory)
    if directory + len(region) > limit:
        raise ValueError('The N93 flash has no room for the camera provider.')
    data.extend(region)
    data[:48] = original
    struct.pack_into('<IIII', data, ext+8, directory, tree_size, directory+tree_size, files_size)
    struct.pack_into('<I', data, ext+36, len(data)-ext)
    struct.pack_into('<I', head, 8, len(data))
    return head, data


def camera_rom(name, model, dll='build/studio-camera93/ecam.dll', base_rom=None):
    """Return a cached --rom path for this instance. Never write the source images."""
    if model.partition('@')[0] != 'nokia-n93-rm55':
        return base_rom
    import device
    import instance

    inst = instance.read(instance.valid_name(name))
    if inst.get('name') != name or instance.device_id(inst) != model:
        raise ValueError('The selected phone does not match the N93 ROM.')
    base = Path(base_rom) if base_rom else Path(device.build_dir(device.load(model))) / 'hybrid.img'
    provider = Path(dll).read_bytes()
    kernel = base.read_bytes()
    flash = Path(str(base) + '.rofs').read_bytes()
    digest = hashlib.sha256(Path(__file__).read_bytes())
    for payload in (kernel, flash, provider):
        digest.update(hashlib.sha256(payload).digest())
    cache = Path(inst['_dir']) / 'camera93' / digest.hexdigest()[:24]
    if cache.parent.is_symlink() or cache.is_symlink():
        raise ValueError('Invalid N93 camera image cache.')
    rom = cache / 'boot.img'
    fs = cache / 'boot.img.rofs'
    if all(p.is_file() and not p.is_symlink() and p.stat().st_size for p in (rom, fs)):
        return str(rom)
    if instance.running(inst):
        raise ValueError('Stop the virtual phone before preparing its camera.')
    head, partition = _overlay(flash, provider)
    cache.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cache.parent) as tmp:
        stage = Path(tmp)
        (stage / rom.name).write_bytes(kernel)
        with (stage / fs.name).open('wb') as out:
            out.write(head)
            out.write(partition)
        cache.mkdir(exist_ok=True)
        (stage / fs.name).replace(fs)
        (stage / rom.name).replace(rom)
    return str(rom)
