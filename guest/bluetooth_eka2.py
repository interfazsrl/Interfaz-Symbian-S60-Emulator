"""BC02 channel transport for S60 3rd and 5th Edition HCI v1 clients."""

import ctypes
import errno
import hashlib
import mmap
import os
import queue
import stat
import struct
import tempfile
import threading
import time
import zlib
from pathlib import Path

BOARDS = frozenset(
    (
        "nokia-3250-rm38",
        "nokia-n73-rm132",
        "nokia-n93-rm55",
        "nokia-n95-rm159",
        "nokia-n95-8gb-rm320",
        "nokia-e71-rm346",
        "nokia-e72-rm530",
        "nokia-5800-rm356",
    )
)
_ORD = (120, 487, 488, 489, 490, 491, 492, 494, 624, 630)
_TAG = b"IFZ.NOKIA.BT.001"
_FRAME = 1984
_U32 = struct.Struct("<I")


def _imports(imageHeader, image):
    base = imageHeader["importoff"]
    position = base + 4
    for _ in range(imageHeader["dllrefcount"]):
        name, count = struct.unpack_from("<II", image, position)
        module = image[base + name : image.index(0, base + name)].split(b"{")[0]
        if count > (len(image) - position - 8) // 4:
            raise ValueError("Invalid BC02 import count.")
        offsets = struct.unpack_from(f"<{count}I", image, position + 8)
        yield position, module.decode("ascii").lower() + ".dll", offsets
        position = position + (8 + count * 4)


def _link(kernel, dll):
    import e32load
    import romimg

    rom = romimg.Rom(kernel)
    if rom.size != len(kernel) or len(kernel) % 4096 or rom.comptype:
        raise ValueError("Unexpected Bluetooth image layout.")
    modules = {
        item["path"].split("/")[-1].lower(): rom.image(item["addr"])
        for item in rom.walk()
        if romimg.is_image(rom, item)
    }
    imageHeader, data = e32load.parse_bytes(dll)
    base, start, size = imageHeader["codebase"], imageHeader["codeoff"], imageHeader["codesize"]
    dest = rom.base + len(kernel)
    if (
        imageHeader["uid3"] != 0xE01FCA10
        or imageHeader["datasize"]
        or imageHeader["bss"]
        or imageHeader["expdircount"] != len(_ORD)
        or start + size > len(data)
        or dest + size >= 2**32
    ):
        raise ValueError("Invalid BC02 transport.")
    code = bytearray(data[start : start + size])

    def relocate(memoryAddress):
        if not base <= memoryAddress < base + size:
            raise ValueError("Invalid transport target.")
        return dest + memoryAddress - base

    for byteOffset, kind in e32load.relocs(data, imageHeader["codereloff"]):
        if kind not in (0x1000, 0x3000):
            raise ValueError("Unsupported BC02 relocation.")
        _U32.pack_into(code, byteOffset, relocate(_U32.unpack_from(code, byteOffset)[0]))
    for _, module, offsets in _imports(imageHeader, data):
        lib = modules.get(module)
        for byteOffset in offsets:
            ordinal, addend = struct.unpack_from("<HH", code, byteOffset)
            if not lib or not 1 <= ordinal <= lib["expcount"]:
                raise ValueError(f"Missing Bluetooth dependency {module} {ordinal}.")
            memoryAddress = rom.u32(lib["expdir"] + 4 * (ordinal - 1)) + addend
            if not rom.inrom(memoryAddress):
                raise ValueError("Unresolved Bluetooth dependency.")
            _U32.pack_into(code, byteOffset, memoryAddress)
    entries = {
        exportOrdinal: relocate(_U32.unpack_from(data, imageHeader["expdiroff"] + 4 * index)[0])
        for index, exportOrdinal in enumerate(_ORD)
    }
    out = bytearray(kernel)
    hci = modules.get("hci.dll")
    if hci:
        if hci["uid3"] != 0x10008B99:
            raise ValueError("Unrecognized HCI driver.")
        first = hci["code"] - rom.base
        last = first + hci["codesize"]
        if not 0 <= first < last <= len(kernel):
            raise ValueError("Invalid HCI range.")
        for exportOrdinal, memoryAddress in entries.items():
            previous = rom.u32(modules["euser.dll"]["expdir"] + 4 * (exportOrdinal - 1))
            veneer = struct.pack("<II", 0xE51FF004, previous)
            position = kernel.find(veneer, first, last)
            if position < 0 and exportOrdinal == 492:
                continue
            if position < 0 or kernel.find(veneer, position + 8, last) >= 0:
                raise ValueError("Incompatible BC02 interface.")
            _U32.pack_into(out, position + 4, memoryAddress)
    out.extend(code)
    out.extend(bytes(-len(out) % 4096))
    for offset in (144, 240, 244):
        _U32.pack_into(out, offset, len(out))
    if hci:
        return out, None
    else:
        return out, entries


def _client(raw, entries):
    """Move Hci.dll UART imports to the already resident BC02 provider."""
    import e32load

    imageHeader, data = e32load.parse_bytes(raw)
    if imageHeader["uid3"] != 0x10008B99 or imageHeader["flags"] >> 28 & 7 != 1:
        raise ValueError("Unexpected Bluetooth client.")
    header = imageHeader["codeoff"]
    out = bytearray(data)
    # Rebuild the list of ordinary EUSER imports so the loader resolves
    # everything except the BC02 veneers. Name offsets stay unchanged.
    position = imageHeader["importoff"] + 4
    found = set()
    for block, name, offsets in _imports(imageHeader, data):
        keep = []
        for byteOffset in offsets:
            ordinal, addend = struct.unpack_from("<HH", data, header + byteOffset)
            if name == "euser.dll" and ordinal in entries and not addend:
                if (
                    not 4 <= byteOffset <= imageHeader["codesize"] - 4
                    or _U32.unpack_from(data, header + byteOffset - 4)[0] != 0xE51FF004
                ):
                    raise ValueError("Unknown HCI binding.")
                _U32.pack_into(out, header + byteOffset, entries[ordinal])
                found.add(ordinal)
            else:
                keep.append(byteOffset)
        struct.pack_into(
            f"<{2 + len(keep)}I", out, position, _U32.unpack_from(data, block)[0], len(keep), *keep
        )
        position = position + (8 + len(keep) * 4)
    if set(entries) - found - {492}:
        raise ValueError("Unsupported HCI interface.")
    if imageHeader["comp"]:
        _U32.pack_into(out, 0x1C, 0)
        _U32.pack_into(out, 0x14, 0xC90FDAA2)
        _U32.pack_into(out, 0x14, ~zlib.crc32(out[:header], 0xFFFFFFFF) & 0xFFFFFFFF)
    return out


def _flash(flash, entries):
    import rofs

    head = bytearray(flash[:4096])
    data = bytearray(memoryview(flash)[4096:])
    if head[:8] != b"SYBROFS\0" or data[:4] != b"ROFS" or _U32.unpack_from(head, 8)[0] != len(data):
        raise ValueError("Invalid Bluetooth partition.")
    limit = _U32.unpack_from(data, 44)[0]
    if limit < len(data):
        ext = limit
    else:
        ext = 0
    original = data[:48]
    if ext:
        if ext + 48 > len(data) or data[ext : ext + 4] != b"ROFx":
            raise ValueError("Invalid Bluetooth extension.")
        data[4:48] = data[ext + 4 : ext + 48]
        limit = ext + _U32.unpack_from(data, 44)[0]
    root = node = rofs.parse_tree(data)
    for part in ("sys", "bin"):
        node = next(
            (child for child in node["dirs"] if child["entry"]["name"].lower() == part), None
        )
        if node is None:
            raise ValueError("No system directory for Bluetooth.")
    hci = next(
        (fileEntry for fileEntry in node["files"] if fileEntry["name"].lower() == "hci.dll"), None
    )
    if not hci:
        raise ValueError("No Bluetooth transport.")
    image = _client(bytes(data[hci["addr"] : hci["addr"] + hci["size"]]), entries)
    data.extend(b"\xff" * (-len(data) % 4))
    hci.update(addr=len(data), size=len(image))
    data.extend(image)
    data.extend(b"\xff" * (-len(data) % 4))
    directory = len(data)
    region, treeSize, filesSize = rofs.serialize_tree(root, directory)
    if directory + len(region) > limit:
        raise ValueError("Not enough flash space for Bluetooth.")
    data.extend(region)
    data[:48] = original
    struct.pack_into("<IIII", data, ext + 8, directory, treeSize, directory + treeSize, filesSize)
    _U32.pack_into(data, ext + 36, len(data) - ext)
    _U32.pack_into(head, 8, len(data))
    return head, data


def bluetoothRom(name, model, baseRom, run):
    """Assemble a private boot image after display, modem and camera overlays."""
    if model.partition("@")[0] not in BOARDS:
        return baseRom
    import device
    import instance

    inst = instance.read(instance.valid_name(name))
    if inst["name"] != name or instance.device_id(inst) != model or instance.running(inst):
        raise ValueError("Select a stopped Bluetooth profile.")
    sourceDirectory = Path("studio-guest")
    digest = hashlib.sha256(Path(__file__).read_bytes())
    for ext in (".sh", ".def", ".cpp"):
        digest.update((sourceDirectory / ("bluetooth_eka2" + ext)).read_bytes())
    if baseRom:
        base = Path(baseRom)
    else:
        base = Path(device.build_dir(device.load(model))) / "hybrid.img"
    source = Path(str(base) + ".rofs")
    for cachePath in (base, source):
        if cachePath.is_file():
            digest.update(
                f"{cachePath}:{cachePath.stat().st_size}:{cachePath.stat().st_mtime_ns}".encode()
            )
    cache = Path(inst["_dir"]) / "bluetooth" / digest.hexdigest()[:20]
    target = cache / "boot.img"
    targetfs = cache / "boot.img.rofs"
    if any(cachePath.is_symlink() for cachePath in (cache.parent, cache, target, targetfs)):
        raise ValueError("Invalid Bluetooth image directory.")
    if target.is_file() and (not source.exists() or targetfs.is_file()):
        return target
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as temporaryPath:
        stage = Path(temporaryPath)
        run("bash", sourceDirectory / "bluetooth_eka2.sh", stage)
        kernel, entries = _link(base.read_bytes(), (stage / "bt.dll").read_bytes())
        if entries:
            with (stage / "fs").open("wb") as out:
                for part in _flash(source.read_bytes(), entries):
                    out.write(part)
            (stage / "fs").replace(targetfs)
        elif source.exists():
            os.link(source, stage / "fs")
            (stage / "fs").replace(targetfs)
        (stage / "rom").write_bytes(kernel)
        (stage / "rom").replace(target)
    return target


def _slots(ram, fileDescriptor):
    offset = 0
    while offset < len(ram):
        try:
            begin = os.lseek(fileDescriptor, offset, os.SEEK_DATA)
            offset = os.lseek(fileDescriptor, begin, os.SEEK_HOLE)
        except OSError as errorDetails:
            if errorDetails.errno == errno.ENXIO:
                break
            raise
        marks = ram[begin:offset:4096]
        index = marks.find(_TAG[:1])
        while index >= 0:
            memoryAddress = begin + 4096 * index
            if ram[memoryAddress : memoryAddress + 16] == _TAG:
                tok, owner, armed = struct.unpack_from("<III", ram, memoryAddress + 16)
                if tok and armed == tok:
                    yield memoryAddress, tok
            index = marks.find(_TAG[:1], index + 1)


class BluetoothTransport:
    """Duplex mailbox with one producer per direction and one H4 packet per slot."""

    def __init__(self, ram, send):
        self.send = send
        self.done = threading.Event()
        self.pending = queue.Queue(maxsize=256)
        self.nextPacket = None
        self.aclDue = 0.0
        self.cas = getattr(ctypes.CDLL("libatomic.so.1"), "__atomic_compare_exchange_8")
        self.cas.argtypes = (
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint64,
            ctypes.c_bool,
            ctypes.c_int,
            ctypes.c_int,
        )
        self.cas.restype = ctypes.c_bool
        self.fileDescriptor = os.open(ram, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(self.fileDescriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_size % 4096 or info.st_size < 4096:
                raise ValueError("Invalid Bluetooth RAM backing.")
            self.ram = mmap.mmap(self.fileDescriptor, 0, access=mmap.ACCESS_WRITE)
        except BaseException:
            os.close(self.fileDescriptor)
            raise
        self.thread = threading.Thread(target=self._worker, daemon=True)
        self.thread.start()

    def receive(self, packet):
        if not self.done.is_set() and 0 < len(packet) <= _FRAME:
            try:
                self.pending.put_nowait(bytes(packet))
            except queue.Full:
                pass

    def _uart(self, frame):
        if frame[0] == 6 and len(frame) >= 3:
            # H4+ transport rate negotiation, TI-style controller bytes.
            self.receive(b"\x06\x0c\x20" + frame[3:12].ljust(9, b"\0") + b"\x30\x00")
        elif frame[0] == 7:
            self.receive(b"\x07\x01\xcc")
        elif frame[0] == 1 and len(frame) >= 4 and frame[2] & 0xFC == 0xFC:
            # Vendor-specific firmware setup belongs to the original UART chip.
            self.receive(b"\x04\x0e\x04\x01" + frame[1:3] + b"\x00")
        elif frame[0] in (1, 2, 3):
            # H4+ may append a single transport pad to odd-length packets.
            if frame[0] == 2 and len(frame) >= 5:
                size = 5 + struct.unpack_from("<H", frame, 3)[0]
                if size & 1 and len(frame) == size + 1:
                    frame = frame[:size]
            self.send(frame)

    def _next(self):
        # Preserve event order, allowing ESock time to create the new link
        # and release the old SDP channel before the first RFCOMM request.
        if self.nextPacket is None:
            try:
                self.nextPacket = self.pending.get_nowait()
            except queue.Empty:
                return None
        part = self.nextPacket
        now = time.monotonic()
        if part[0] == 2:
            if now < self.aclDue:
                return None
            signalling = len(part) >= 10 and part[7:9] == b"\x01\x00" and part[2] & 0x30 != 0x10
            if signalling:
                packetDelay = 0.06
            else:
                packetDelay = 0.006
            self.aclDue = now + packetDelay
        elif part[:4] == b"\x04\x03\x0b\x00":
            self.aclDue = now + 0.4
        self.nextPacket = None
        return part

    def _step(self, memoryAddress, token):
        ram = self.ram
        if (
            ram[memoryAddress : memoryAddress + 16] != _TAG
            or _U32.unpack_from(ram, memoryAddress + 16)[0] != token
        ):
            return False
        flag = ctypes.c_uint64.from_buffer(ram, memoryAddress + 24)
        if not self.cas(
            ctypes.byref(flag), ctypes.byref(ctypes.c_uint64(token)), token + (1 << 32), False, 5, 5
        ):
            return False
        frame = None
        try:
            size, receiveAddress = struct.unpack_from("<II", ram, memoryAddress + 32)
            if size:
                if size <= _FRAME:
                    frame = ram[memoryAddress + 40 : memoryAddress + 40 + size]
                _U32.pack_into(ram, memoryAddress + 32, 0)
            if not receiveAddress:
                part = self._next()
            else:
                part = None
            if part:
                start = memoryAddress + 40 + _FRAME
                ram[start : start + len(part)] = part
                _U32.pack_into(ram, memoryAddress + 36, len(part))
        finally:
            _U32.pack_into(ram, memoryAddress + 28, 0)
        if frame:
            self._uart(frame)
        return True

    def _worker(self):
        slot = None
        while not self.done.is_set():
            if slot is None:
                slot = next(_slots(self.ram, self.fileDescriptor), None)
            if slot and not self._step(*slot):
                slot = None
                self.nextPacket = None
                self.aclDue = 0.0
                while not self.pending.empty():
                    self.pending.get_nowait()
            if slot:
                self.done.wait(0.002)
            else:
                self.done.wait(0.12)

    def cleanup(self):
        self.done.set()
        self.thread.join()
        self.ram.close()
        os.close(self.fileDescriptor)
