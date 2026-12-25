"""Opt-in RM-807 H4 transport. Only the private boot image and its daemon change."""

import os
import selectors
import socket
import struct
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

BOARD = "nokia-808-rm807"
DLL = "h4plushciv2_hctl.dll"
_HEADER = 4096
_BT_PORT = "INTERFAZ_808_HCI_PORT"
_BT_ADDR = "INTERFAZ_808_HCI_ADDRESS"


def _build(run, staging):
    script = Path("studio-guest/bluetooth_808_build.sh")
    work = staging / "build"
    work.mkdir()
    run("bash", script, work)
    return (work / DLL).read_bytes()


def _driverDigest():
    sourceDirectory = Path("src/adaptation/hbbt")
    digest = sha256(Path(__file__).read_bytes())
    for item in (
        Path("studio-guest/bluetooth_808_build.sh"),
        sourceDirectory / "src/hbhctl.cpp",
        sourceDirectory / "inc/hbbtmap.h",
        sourceDirectory / "imports/hctl_base.def",
        sourceDirectory / "hbbt.def",
        Path("src/standins/hostbridge/hostbridge_inline.h"),
        Path("src/recovered/_shared/inc/bt/hctl.h"),
    ):
        digest.update(item.read_bytes())
    return digest


def _bootImage(data):
    """Undo just H-bt-ondemand in the selected kernel, preserving all offsets."""
    import romimg

    try:
        rom = romimg.Rom(data)
        if rom.comptype or rom.size != len(data):
            raise ValueError("Unsupported Bluetooth kernel layout.")
        paths = {romFile["path"].lower(): romFile for romFile in rom.walk()}
    except (romimg.RomError, struct.error) as error:
        raise ValueError("Invalid Bluetooth kernel image.") from error
    entry = paths.get("private/101f7988/esock_bt.cmi")
    if not entry or "sys/bin/hostbridge.ldd" not in paths or "sys/bin/hctl_base.dll" not in paths:
        raise ValueError("This firmware does not contain the 808 Bluetooth stack.")
    start = entry["addr"] - rom.base
    end = start + entry["size"]
    if not 0 <= start < end <= len(data):
        raise ValueError("Unexpected Bluetooth configuration location.")
    config = data[start:end]
    if b"OnDemand=1" not in config:
        return data
    lines = config.splitlines(keepends=True)
    if sum(line.strip() == b"OnDemand=1" for line in lines) != 1:
        raise ValueError("Unexpected Bluetooth startup policy.")
    result = bytearray(data)
    configuredLines = []
    for line in lines:
        if line.strip() == b"OnDemand=1":
            configuredLines.append(line.replace(b"OnDemand=1", b"OnDemand=0"))
        else:
            configuredLines.append(line)
    result[start:end] = b"".join(configuredLines)
    return result


def _flash(source, dest, plugin):
    """Add the Qembian HCTL to the highest-priority ROFS, retaining earlier layers."""
    import rofs

    if (
        len(plugin) < 156
        or plugin[16:20] != b"EPOC"
        or struct.unpack_from("<III", plugin) != (0x10000079, 0x10009D8D, 0x2001CB65)
    ):
        raise ValueError("Invalid Bluetooth transport DLL.")
    with source.open("rb") as sourceDirectory:
        head = bytearray(sourceDirectory.read(_HEADER))
        if len(head) != _HEADER or head[:8] != b"SYBROFS\0":
            raise ValueError("Unsupported Bluetooth flash layout.")
        size, version, count = struct.unpack_from("<III", head, 8)
        if version != 2 or not 1 <= count <= 16 or size != source.stat().st_size - _HEADER:
            raise ValueError("Invalid ROFS partition table.")
        end = 0
        for entryIndex in range(count):
            entry = 20 + 12 * entryIndex
            _, offset, length = struct.unpack_from("<III", head, entry)
            if offset < end or length < 48 or offset + length > size:
                raise ValueError("Invalid Bluetooth ROFS partition.")
            end = offset + length
        if size - end >= _HEADER:
            raise ValueError("Unexpected data after Bluetooth ROFS partition.")
        sourceDirectory.seek(_HEADER + offset)
        partition = sourceDirectory.read(length)
        if partition[:4] != b"ROFS":
            raise ValueError("Missing Bluetooth plug-in partition.")
        partition = rofs.add_files(partition, {"sys/bin/" + DLL: plugin})
        pad = -len(partition) % _HEADER
        struct.pack_into("<I", head, 8, offset + len(partition) + pad)
        struct.pack_into("<I", head, entry + 8, len(partition))
        sourceDirectory.seek(_HEADER)
        with dest.open("xb") as out:
            out.write(head)
            remaining = offset
            while remaining:
                chunk = sourceDirectory.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ValueError("Incomplete phone flash image.")
                out.write(chunk)
                remaining = remaining - len(chunk)
            out.write(partition)
            out.write(b"\0" * pad)


def bluetoothRom(name, model, run, baseRom=None):
    """Layer H-bt-hostbridge over the chosen camera, network and graphics overlays."""
    if model.partition("@")[0] != BOARD:
        return baseRom
    import device
    import instance

    inst = instance.read(instance.valid_name(name))
    if inst.get("name") != name or instance.device_id(inst) != model or instance.running(inst):
        raise ValueError("Stop the selected 808 before preparing Bluetooth.")
    if baseRom:
        base = Path(baseRom)
    else:
        base = Path(device.build_dir(device.load(model))) / "hybrid.img"
    source = Path(str(base) + ".rofs")
    digest = _driverDigest()
    for path in (base, source):
        with path.open("rb") as stream:
            checksum = sha256()

            def readRomChunk():
                return stream.read(1024 * 1024)

            for chunk in iter(readRomChunk, b""):
                checksum.update(chunk)
            digest.update(checksum.digest())
    root = Path(inst["_dir"]) / "bluetooth-808"
    cache = root / digest.hexdigest()[:24]
    rom = cache / "boot.img"
    flash = cache / "boot.img.rofs"
    if any(candidatePath.is_symlink() for candidatePath in (root, cache, rom, flash)):
        raise ValueError("Invalid Bluetooth image cache.")
    if rom.is_file() and flash.is_file() and rom.stat().st_size and flash.stat().st_size:
        return str(rom)
    root.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=root) as folder:
        stage = Path(folder)
        plugin = _build(run, stage)
        (stage / rom.name).write_bytes(_bootImage(base.read_bytes()))
        _flash(source, stage / flash.name, plugin)
        cache.mkdir(exist_ok=True)
        (stage / flash.name).replace(flash)
        (stage / rom.name).replace(rom)
    return str(rom)


def startArgs(debugCommand, port, address):
    """Run only this phone's start command through the local host bridge launcher."""
    if not (
        type(port) is int
        and 0 < port < 65536
        and isinstance(address, bytes)
        and len(address) == 6
        and len(debugCommand) >= 2
        and Path(debugCommand[1]).name == "sydb.py"
    ):
        raise ValueError("Invalid Bluetooth controller configuration.")
    return [
        debugCommand[0],
        str(Path(__file__).resolve()),
        "--hci",
        str(port),
        address.hex(),
        *debugCommand[2:],
    ]


def _frames(buffer):
    """Parse coalesced or fragmented controller-to-host H4 messages."""
    while buffer:
        kind = buffer[0]
        if kind == 4:
            if len(buffer) < 3:
                return
            size = 3 + buffer[2]
        elif kind == 2:
            if len(buffer) < 5:
                return
            size = 5 + struct.unpack_from("<H", buffer, 3)[0]
        elif kind == 3:
            if len(buffer) < 4:
                return
            size = 4 + buffer[3]
        else:
            raise ValueError("Unsupported H4 packet type.")
        if size > 8192 - 4:
            raise ValueError("Oversized Bluetooth controller packet.")
        if len(buffer) < size:
            return
        yield bytes(buffer[:size])
        del buffer[:size]


def _service(bluetoothController, ctx, channel, port, address):
    """Keep Qembian's HCTL protocol and TI init replies, proxy HCI to loopback."""

    class Loopback(bluetoothController.Handler):
        def _open(self):
            self._stop()
            self.addr = address
            self.receiveBuffer = bytearray()
            self.sendBuffer = bytearray()
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=1)
                self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.sock.setblocking(False)
                self.ctx.sel.register(self.sock, selectors.EVENT_READ, self._ready)
            except OSError:
                self._close_dev()
                return bluetoothController.KErrNotReady
            return bluetoothController.KErrNone

        def _close_dev(self):
            if getattr(self, "sock", None) is not None:
                try:
                    self.ctx.sel.unregister(self.sock)
                except (KeyError, ValueError):
                    pass
                self.sock.close()
                self.sock = None

        def from_guest(self, packet):
            if bluetoothController.is_vendor(packet):
                return super().from_guest(packet)
            self.stats["tx"] = self.stats["tx"] + 1
            if packet[0] == bluetoothController.H4_CMD:
                self.stats["cmd"] = self.stats["cmd"] + 1
            if len(self.sendBuffer) + len(packet) > 1024 * 1024:
                self._close_dev()
                self.link_down()
                return
            self.sendBuffer.extend(packet)
            self._ready(self.sock)

        def _ready(self, sock):
            if not self.up or self.sock is not sock:
                return
            try:
                if self.sendBuffer:
                    try:
                        sent = sock.send(self.sendBuffer)
                        if not sent:
                            raise ConnectionError
                        del self.sendBuffer[:sent]
                    except BlockingIOError:
                        pass
                if self.sendBuffer:
                    writeEvents = selectors.EVENT_WRITE
                else:
                    writeEvents = 0
                flags = selectors.EVENT_READ | writeEvents
                self.ctx.sel.modify(sock, flags, self._ready)
                try:
                    data = sock.recv(16384)
                except BlockingIOError:
                    return
                if not data:
                    raise ConnectionError
                self.receiveBuffer.extend(data)
                for packet in _frames(self.receiveBuffer):
                    self.to_guest(packet)
                self.flush()
            except (OSError, ValueError):
                self._close_dev()
                self.link_down()

    return Loopback(ctx, channel)


def create(ctx, channel):
    """Qembian hostbridged --service entry point."""
    from services import bt

    return _service(
        bt, ctx, channel, int(os.environ[_BT_PORT]), bytes.fromhex(os.environ[_BT_ADDR])
    )


def _launch():
    # sydb starts two Python children. Route its daemon back through this file
    # to register the bt service without editing the shared engine or affecting
    # any other service (notably WLAN, the clock and the modem).
    launcher = str(Path(__file__).resolve())
    if sys.argv[1:2] == ["--socket"]:
        sys.path.insert(0, str(Path("tools/hostbridge").resolve()))
        import hostbridged

        sys.argv.extend(["--service", "bt=" + launcher])
        hostbridged.main()
        return
    if sys.argv[1:2] == ["--hci"]:
        os.environ[_BT_PORT], os.environ[_BT_ADDR] = sys.argv[2:4]
        del sys.argv[1:4]
    elif "_daemon" not in sys.argv:
        raise SystemExit("Expected an 808 Bluetooth launch.")
    sys.path.insert(0, str(Path("tools/sydb").resolve()))
    import sydb

    if sydb.DEVICE_ID.partition("@")[0] != BOARD:
        raise SystemExit("This Bluetooth transport requires RM-807.")
    if "_daemon" in sys.argv:
        import daemon

        daemon.HOSTBRIDGED = launcher
    else:
        sydb.__file__ = launcher  # cmd_start re-executes this path with _daemon
    sydb.main()


if __name__ == "__main__":
    _launch()
