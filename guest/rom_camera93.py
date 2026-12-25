"""Connect native phone camera engines to an opt-in sensor on a private boot image."""

import hashlib
import struct
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

_HEADER = 4096
_LIBRARY = "IFZC.dll"
_CLIENT = "CAEENGINE.DLL"
_ECAM_UID = 0x101FB4C3
_ROFS = frozenset(("nokia-n93-rm55", "nokia-e71-rm346", "nokia-n73-rm132"))
_MODERN = frozenset(("nokia-5800-rm356", "nokia-808-rm807", "nokia-e72-rm530"))
_N95 = frozenset(("nokia-n95-8gb-rm320", "nokia-n95-rm159"))
_XIP = _MODERN | _N95 | {"nokia-3250-rm38"}
CAMERA_BOARDS = _ROFS | _XIP


def buildProvider(sdk, run, model=None):
    """Prefer the engine's PDK. Older installations can use a separate FP1 SDK."""
    source = Path("studio-guest")
    pdk = Path("build/epocroot/epoc32")
    archive = Path("cache/pdk4.0a/binaries_armv5_lib.7z.zip")
    if (pdk / "include/ecam.h").is_file() and archive.is_file():
        sdk = pdk
    version = hashlib.sha256((sdk / "include/ecam.h").read_bytes())
    gce = sdk == pdk and (model or "").partition("@")[0] == "nokia-808-rm807"
    rm55 = (model or "").partition("@")[0] == "nokia-n93-rm55"
    if rm55:
        version.update(b"camera-rm55")
        for item in ("video93.def", "video93.h", "video93_clip.h"):
            version.update((source / item).read_bytes())
    if gce:
        version.update(b"camera-gce")
    if sdk == pdk:
        version.update(archive.read_bytes())
    for item in (
        "build_camera93.sh",
        "camera93.def",
        "camera93.cpp",
        "camera93_sensor.h",
        "camera93_base.h",
    ):
        version.update((source / item).read_bytes())
    dest = Path("build/studio-camera93") / version.hexdigest()[:24]
    dll = dest / "ecam.dll"
    if not dll.is_file():
        if gce:
            flags = ["gce"]
        elif rm55:
            flags = ["rm55"]
        else:
            flags = []
        run("bash", source / "build_camera93.sh", dest, sdk.resolve(), *flags)
    return dll


_RECORDER = (35, 36, 37, 38, 40, 44, 45, 49, 50, 51, 52, 53, 54, 58, 79, 80, 84, 91)


def _client(raw, exports, mojave=False, video=False):
    """Rebind the camera engine in its private boot copy."""
    import e32load

    try:
        imageHeader, data = e32load.parse_bytes(raw)
    except SystemExit as errorDetails:
        raise ValueError("Unsupported camera engine compression.") from errorDetails
    header = imageHeader["codeoff"]
    if (
        imageHeader["uid3"] != 0x101F8569
        or imageHeader["flags"] >> 28 & 7 != 1
        or not 0x9C <= header < len(data)
    ):
        raise ValueError("Unrecognized camera engine.")
    out = bytearray(data)
    start = imageHeader["importoff"]
    position = start + 4
    found = False
    for _ in range(imageHeader["dllrefcount"]):
        offset, count = struct.unpack_from("<II", out, position)
        name = start + offset
        position = position + 8
        if count > (len(out) - position) // 4:
            raise ValueError("Invalid camera engine imports.")
        lib = out[name : out.index(0, name)].lower()
        if video and lib == b"mediaclientvideo{000a0000}[101f4569].dll":
            # Only RM-55's CAE engine gets the local recorder. Keep unknown
            # media interfaces intact, including all system video players.
            entries = struct.unpack_from(f"<{count}I", out, position)
            numbers = [struct.unpack_from("<H", out, header + entry)[0] for entry in entries]
            if exports == 14 + len(_RECORDER) and set(numbers) == set(_RECORDER):
                for entry, ordinal in zip(entries, numbers):
                    struct.pack_into("<H", out, header + entry, 15 + _RECORDER.index(ordinal))
                module = b"ifzc{000a0000}[101fb4c3].dll\0"
                out[name : name + len(module)] = module
        elif lib == b"ecam{000a0000}[101fb4c3].dll":
            for entry in struct.unpack_from(f"<{count}I", out, position):
                (ordinal,) = struct.unpack_from("<H", out, header + entry)
                if mojave and ordinal == 3:
                    # The E71 and N73 use the older CamMojave factory
                    # and require the Nokia rear lens extensions.
                    ordinal = 14
                    struct.pack_into("<H", out, header + entry, ordinal)
                if not 1 <= ordinal <= exports:
                    raise ValueError("Missing ECAM ordinal in the camera provider.")
            # Keep the UID, module version and all table offsets intact.
            out[name : name + 4] = b"ifzc"
            found = True
        position = position + 4 * count
    if not found:
        raise ValueError("The selected camera engine has no compatible ECAM import.")
    if imageHeader["comp"]:
        # e32load has expanded the E32 body. Update its header for the native loader.
        struct.pack_into("<I", out, 0x1C, 0)
        struct.pack_into("<I", out, 0x14, 0xC90FDAA2)
        struct.pack_into("<I", out, 0x14, ~zlib.crc32(out[:header], 0xFFFFFFFF) & 0xFFFFFFFF)
    return out


def _overlay(flash, provider, mojave=False, video=False):
    """Return a SYBROFS header and a flash copy with the two camera files."""
    import rofs

    if (
        len(provider) < 0x9C
        or provider[16:20] != b"EPOC"
        or struct.unpack_from("<III", provider) != (0x10000079, 0x1000008D, _ECAM_UID)
    ):
        raise ValueError("Invalid camera provider.")
    (exports,) = struct.unpack_from("<I", provider, 0x5C)
    if (
        flash[:8] != b"SYBROFS\0"
        or len(flash) < _HEADER + 48
        or struct.unpack_from("<II", flash, 8) != (len(flash) - _HEADER, 0)
    ):
        raise ValueError("Unexpected flash layout.")
    head = bytearray(flash[:_HEADER])
    data = bytearray(memoryview(flash)[_HEADER:])
    (limit,) = struct.unpack_from("<I", data, 44)
    if data[:4] != b"ROFS" or limit < 48:
        raise ValueError("Invalid ROFS image.")

    # ROFx holds a merged directory with absolute offsets in the combined
    # partition. Supply that directory to Qembian's parser at offset zero.
    if limit < len(data):
        ext = limit
    else:
        ext = 0
    original = data[:48]
    if ext:
        if ext + 48 > len(data) or data[ext : ext + 4] != b"ROFx":
            raise ValueError("Unrecognized ROFS extension.")
        data[4:48] = data[ext + 4 : ext + 48]
        limit = ext + struct.unpack_from("<I", data, 44)[0]
    root = rofs.parse_tree(data)
    node = root
    for part in ("sys", "bin"):
        node = next(
            (child for child in node["dirs"] if child["entry"]["name"].lower() == part), None
        )
        if node is None:
            raise ValueError("Camera system directory missing.")
    files = node["files"]
    client = next((item for item in files if item["name"].upper() == _CLIENT), None)
    if client is None or any(item["name"].lower() == _LIBRARY.lower() for item in files):
        raise ValueError("Unsupported camera layout.")

    def append(blob):
        data.extend(b"\xff" * (-len(data) % 4))
        address = len(data)
        data.extend(blob)
        return address

    program = _client(
        bytes(data[client["addr"] : client["addr"] + client["size"]]), exports, mojave, video
    )
    client.update(addr=append(program), size=len(program))
    files.append(
        dict(client, name=_LIBRARY, addr=append(provider), size=len(provider), uids=provider[:16])
    )
    directory = append(b"")
    region, treeSize, filesSize = rofs.serialize_tree(root, directory)
    if directory + len(region) > limit:
        raise ValueError("The flash has no room for the camera provider.")
    data.extend(region)
    data[:48] = original
    struct.pack_into("<IIII", data, ext + 8, directory, treeSize, directory + treeSize, filesSize)
    struct.pack_into("<I", data, ext + 36, len(data) - ext)
    struct.pack_into("<I", head, 8, len(data))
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
        raise ValueError("Unsupported emulator image layout.")
    modules = {
        item["path"].split("/")[-1].lower(): rom.image(item["addr"])
        for item in rom.walk()
        if romimg.is_image(rom, item)
    }
    camera = modules.get("ecam.dll", {})
    engine = modules.get(_CLIENT.lower(), {})
    if camera.get("uid3") != _ECAM_UID or engine.get("uid3") != 0x101F8569:
        raise ValueError("Missing XIP camera engine.")
    header, image = e32load.parse_bytes(provider)
    start, size, base = header["codeoff"], header["codesize"], header["codebase"]
    target = rom.base + len(kernel)
    if (
        header["uid3"] != _ECAM_UID
        or header["datasize"]
        or header["bss"]
        or header["expdircount"] != 14
        or start + size > len(image)
        or target + size >= 2**32
    ):
        raise ValueError("Expected a stateless camera provider.")
    code = bytearray(image[start : start + size])
    for offset, kind in e32load.relocs(image, header["codereloff"]):
        (word,) = struct.unpack_from("<I", code, offset)
        if kind not in (0x1000, 0x3000) or not base <= word < base + size:
            raise ValueError("Unsupported camera relocation.")
        struct.pack_into("<I", code, offset, target + word - base)

    # Resolve each ordinal against a real library in this composition.
    position = header["importoff"] + 4
    for _ in range(header["dllrefcount"]):
        name, count = struct.unpack_from("<II", image, position)
        position = position + 8
        dll = image[header["importoff"] + name :].split(b"\0", 1)[0].split(b"{")[0]
        lib = modules.get(dll.decode("ascii").lower() + ".dll")
        if not lib:
            raise ValueError("Missing XIP camera dependency.")
        for byteOffset in struct.unpack_from(f"<{count}I", image, position):
            ordinal, addend = struct.unpack_from("<HH", code, byteOffset)
            if not 1 <= ordinal <= lib["expcount"]:
                raise ValueError("Unsupported XIP camera dependency.")
            memoryAddress = rom.u32(lib["expdir"] + (ordinal - 1) * 4) + addend
            if not rom.inrom(memoryAddress):
                raise ValueError("Unresolved XIP camera dependency.")
            struct.pack_into("<I", code, byteOffset, memoryAddress)
        position = position + count * 4

    result = bytearray(kernel)

    def entryPoint(index):
        (word,) = struct.unpack_from("<I", image, header["expdiroff"] + (index - 1) * 4)
        if not base <= word < base + size:
            raise ValueError("Invalid camera entry point.")
        return target + word - base

    def bind(client, library, ordinal, index):
        first = client["code"] - rom.base
        end = first + client["codesize"]
        if not 0 < first < end <= len(kernel) or library["expcount"] < ordinal:
            raise ValueError("Invalid XIP camera layout.")
        old = rom.u32(library["expdir"] + (ordinal - 1) * 4)
        match = struct.pack("<II", 0xE51FF004, old)
        position = kernel.find(match, first, end)
        if position < 0 or kernel.find(match, position + 8, end) >= 0:
            raise ValueError("Unknown camera import layout.")
        struct.pack_into("<I", result, position + 4, entryPoint(index))

    # The N95 mode handler runs inside SysAp. The stock RR server needs
    # physical hardware and panics on enumeration when auto-rotate is on.
    # Keep these bindings local to the two known clients of the virtual sensor.
    sensor = modules.get("rrsensorapi.dll", {})
    mode = modules.get("devicemodehandlerplugin.dll", {})
    if n95 and mode.get("uid3") == 0x10207133 and sensor.get("uid3") == 0x10273022:
        bind(mode, sensor, 1, 10)
        bind(mode, sensor, 2, 11)
        # This plugin consumes three signed bytes on key zero. Use the
        # virtual publisher's own category, leaving Nokia's namespace alone.
        first = mode["code"] - rom.base
        end = first + mode["codesize"]
        category = struct.pack("<I", 0x20000581)
        if kernel.count(category, first, end) == 1:
            struct.pack_into("<I", result, kernel.index(category, first, end), 0xE0A70224)
    mojave = modules.get("cammojave.exe")
    if mojave:
        if mojave["uid3"] != 0x101FFA86 or sensor.get("uid3") != 0x10273022:
            raise ValueError("Unsupported CamMojave sensor interface.")
        for ordinal in range(1, 5):
            bind(mojave, sensor, ordinal, 9 + ordinal)
    bind(engine, camera, 2, 2)
    if mojave:
        cameraOrdinal = 14
    else:
        cameraOrdinal = 3
    bind(engine, camera, 3, cameraOrdinal)
    if camera["expcount"] >= 17:
        bind(engine, camera, 17, 9)
    if modern:
        # cameraapp.exe also constructs a camera directly. It must see the
        # same sensor as CAE when it enumerates, opens or duplicates a lens.
        first = camera["expdir"] - rom.base
        if camera["expcount"] < 17 or not 0 < first <= len(kernel) - 17 * 4:
            raise ValueError("Unsupported ECAM factory table.")
        for ordinal, index in ((2, 2), (3, 3), (15, 8), (17, 9)):
            struct.pack_into("<I", result, first + (ordinal - 1) * 4, entryPoint(index))
    result.extend(code)
    result.extend(bytes(-len(result) % 4096))
    for offset in (144, 240, 244):
        struct.pack_into("<I", result, offset, len(result))
    return result


def cameraRom(name, model, dll="build/studio-camera93/ecam.dll", baseRom=None):
    """Return a cached --rom path for this instance. Never write the source images."""
    board = model.partition("@")[0]
    if board not in CAMERA_BOARDS:
        return baseRom
    import device
    import instance

    inst = instance.read(instance.valid_name(name))
    if inst.get("name") != name or instance.device_id(inst) != model:
        raise ValueError("The selected phone does not match the camera ROM.")
    if baseRom:
        base = Path(baseRom)
    else:
        base = Path(device.build_dir(device.load(model))) / "hybrid.img"
    provider = Path(dll).read_bytes()
    kernel = base.read_bytes()
    sourceFs = Path(str(base) + ".rofs")
    if board in _ROFS or sourceFs.is_file():
        flash = sourceFs.read_bytes()
    else:
        flash = b""
    digest = hashlib.sha256(Path(__file__).read_bytes())
    for payload in (kernel, flash, provider):
        digest.update(hashlib.sha256(payload).digest())
    cache = Path(inst["_dir"]) / "camera93" / digest.hexdigest()[:24]
    if cache.parent.is_symlink() or cache.is_symlink():
        raise ValueError("Invalid camera image cache.")
    rom = cache / "boot.img"
    romFileSystem = cache / "boot.img.rofs"
    if flash:
        files = (rom, romFileSystem)
    else:
        files = (rom,)
    if all(
        cachePath.is_file() and not cachePath.is_symlink() and cachePath.stat().st_size
        for cachePath in files
    ):
        return str(rom)
    if instance.running(inst):
        raise ValueError("Stop the virtual phone before preparing its camera.")
    if board in _XIP:
        import romimg

        try:
            kernel = _xip(kernel, provider, board in _MODERN, n95=board in _N95)
        except (romimg.RomError, SystemExit) as errorDetails:
            raise ValueError("Unsupported native camera image.") from errorDetails
        head, partition = b"", flash
    else:
        head, partition = _overlay(
            flash,
            provider,
            board in ("nokia-e71-rm346", "nokia-n73-rm132"),
            video=board == "nokia-n93-rm55",
        )
    cache.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cache.parent) as temporaryPath:
        stage = Path(temporaryPath)
        (stage / rom.name).write_bytes(kernel)
        cache.mkdir(exist_ok=True)
        if flash:
            with (stage / romFileSystem.name).open("wb") as out:
                out.write(head)
                out.write(partition)
            (stage / romFileSystem.name).replace(romFileSystem)
        (stage / rom.name).replace(rom)
    return str(rom)
