"""Local Classic Bluetooth radio. One controller per running phone, in the engine VM."""

import asyncio
import re
import secrets
import socket
import struct
import threading
import zlib
from pathlib import Path

try:
    from tools.hostbridge.services import _btfake as hci
except ImportError:  # Tests from the Windows source checkout.
    from vendor.qembian.tools.hostbridge.services import _btfake as hci

HOST_DEVICE = hci.FakeDevice("02:49:46:5a:00:01", "Interfaz PC", 0x10010C, -29)
ACL_SIZE = 339
U16 = struct.Struct("<H")
VERSION = struct.pack("<BHBHH", 1, 0, 1, 1, 0)
FEATURES = bytes.fromhex("37 00 04 00 00 00 00 00")


def addressFor(instance):
    return struct.pack("<I", zlib.crc32(instance.encode("ascii"))) + b"\x49\x02"


def readH4(bufferData):
    """Drain complete commands and data. A TCP read can split any header."""
    while bufferData:
        header = {1: 4, 2: 5, 3: 4}.get(bufferData[0])
        if not header:
            raise ValueError("Invalid H4 type")
        if len(bufferData) < header:
            return
        if bufferData[0] == 2:
            size = U16.unpack_from(bufferData, 3)[0]
        else:
            size = bufferData[3]
        if size > 4096:
            raise ValueError("Oversized Bluetooth packet")
        if len(bufferData) < header + size:
            return
        yield bytes(bufferData[: header + size])
        del bufferData[: header + size]


class Radio(hci.FakeController):
    """Extend the upstream HCI command set with real local ACL links."""

    def __init__(self, address, emit, later, peers, send, service, trace):
        self.peers, self.send, self.service, self.trace = peers, send, service, trace
        self.links, self.pending = {}, set()
        self.deadlines = {}
        self.notice = None
        self.offer = None
        self.aclLimit = ACL_SIZE
        self.token = 0
        super().__init__(emit, later, hci.addr_str(address), devices=[HOST_DEVICE], log=trace)

    def reset(self):
        for peerAddress in list(self.links):
            self.drop(peerAddress)
        self.pending.clear()
        self.deadlines.clear()
        self.offer = None
        self.aclLimit = ACL_SIZE
        self.token = self.token + 1
        super().reset()
        self.inquiry_token = self.token << 32
        self.search = None
        self.physical = {}
        self.windowsPaired = set()
        self.devices = [HOST_DEVICE]
        self.name = b"Interfaz phone".ljust(248, b"\0")

    def inquire(self, operation, params):
        if len(params) < 5:
            self.emit(hci.cmd_status(operation, hci.ST_INVALID_PARAMS))
            return
        self.inquiry_token = self.inquiry_token + 1
        token = self.inquiry_token
        self.emit(hci.cmd_status(operation))
        local = [HOST_DEVICE, *self.peers(True)]
        limit = params[4]
        self.search = (local, limit)
        # A capped search must leave room for nearby devices. Otherwise
        # report the virtual endpoints while the real radio is scanning.
        if not limit:
            self.announce(token, local)
        self.notice("bt-inquiry", token)

        def reportInquiryTimeout():
            return self.windowsResults(token, [], "timeout")

        self.later(15, reportInquiryTimeout)

    def announce(self, token, devices):
        for index, device in enumerate(devices):

            def announceDevice(peerDevice=device):
                return token == self.inquiry_token and self.emit(self.inquiry_result(peerDevice))

            self.later(
                0.08 * (index + 1),
                announceDevice,
            )

    def windowsResults(self, token, rows, reason="ok"):
        if not self.search or token != self.inquiry_token:
            return
        local, limit = self.search
        self.search = None
        physical = {}
        self.windowsPaired.clear()
        reserved = {
            self.addr,
            HOST_DEVICE.addr,
            *(peerDevice.addr for peerDevice in local),
            *self.links,
        }
        if reason == "ok" and isinstance(rows, list):
            for row in rows[:32]:
                if not isinstance(row, (tuple, list)) or len(row) != 4:
                    continue
                address, name, cod, paired = row
                if (
                    type(address) is not int
                    or not 0 < address < 0xFFFFFFFFFFFF
                    or type(cod) is not int
                    or not 0 <= cod <= 0xFFFFFF
                    or not isinstance(name, str)
                    or type(paired) is not bool
                ):
                    continue
                peerAddress = address.to_bytes(6, "little")
                if peerAddress in reserved or peerAddress in physical:
                    continue
                name = "".join(character for character in name if character.isprintable()).strip()
                name = name.encode("utf-8", "ignore")[:230].decode("utf-8", "ignore")
                label = hci.addr_str(peerAddress)
                physical[peerAddress] = hci.FakeDevice(label, name or label, cod)
                if paired:
                    self.windowsPaired.add(peerAddress)
        self.physical = physical
        self.devices = [*local, *physical.values()]
        found = list(physical.values())
        if limit:
            self.announce(token, (found + local)[:limit])
        else:
            self.announce(token, found)
        # Symbian shows the results. Only host errors need a separate message.
        if reason != "ok":
            message = {
                "unavailable": "Check the host Bluetooth adapter.",
                "timeout": "Host Bluetooth search timed out.",
            }
            self.notice("bt-message", message.get(reason, "Host Bluetooth search failed."))

        def finishInquiry():
            return self._inquiry_done(token)

        self.later(0.3 + 0.08 * len(self.devices), finishInquiry)

    def complete(self, peerAddress, status=0):
        self.pending.discard(peerAddress)
        self.deadlines.pop(peerAddress, None)
        handle = 0
        if not status:
            if peerAddress not in self.links:
                self.links[peerAddress] = next(
                    index for index in range(1, 64) if index not in self.links.values()
                )
            handle = self.links[peerAddress]
        self.emit(hci.event(3, struct.pack("<BH", status, handle) + peerAddress + b"\x01\x00"))
        if peerAddress == HOST_DEVICE.addr and self.offer:
            offer, self.offer = self.offer, None
            if status:
                self.service.report("The phone did not accept the Bluetooth connection.")
            else:
                self.service.push(*offer)

    def push(self, name, data):
        if self.offer or self.service.outgoing:
            raise ValueError("A Bluetooth transfer is already in progress.")
        if HOST_DEVICE.addr in self.links:
            self.service.push(name, data)
        elif self.scan & 2:
            self.offer = (name, data)
            self.waitFor(HOST_DEVICE.addr, 15)
            self.emit(
                hci.event(4, HOST_DEVICE.addr + struct.pack("<I", HOST_DEVICE.cod)[:3] + b"\x01")
            )
        else:
            raise ValueError("Turn on Bluetooth in Symbian first.")

    def drop(self, peerAddress, local=True):
        self.pending.discard(peerAddress)
        self.deadlines.pop(peerAddress, None)
        handle = self.links.pop(peerAddress, None)
        if peerAddress == HOST_DEVICE.addr:
            self.service.close()
        elif local:
            self.send(peerAddress, b"D")
        if handle:
            if local:
                disconnectReason = 0x16
            else:
                disconnectReason = 0x13
            self.emit(hci.event(5, struct.pack("<BHB", 0, handle, disconnectReason)))

    def waitFor(self, peerAddress, seconds=12):
        # A previous attempt at this address can expire during a retry.
        ticket = self.deadlines[peerAddress] = object()
        self.pending.add(peerAddress)

        def expire():
            if self.deadlines.get(peerAddress) is ticket and peerAddress in self.pending:
                self.complete(peerAddress, 4)

        self.later(seconds, expire)

    def peer(self, peerAddress, payload):
        if payload == b"C" and self.scan & 2 and len(self.links) < 8:
            if peerAddress in self.links:
                self.send(peerAddress, b"Y")
                return
            self.waitFor(peerAddress)
            dev = next(
                (peerDevice for peerDevice in self.peers(False) if peerDevice.addr == peerAddress),
                None,
            )
            if dev:
                cod = dev.cod
            else:
                cod = 0x020C
            self.emit(hci.event(4, peerAddress + struct.pack("<I", cod)[:3] + b"\x01"))
        elif payload in (b"Y", b"N") and peerAddress in self.pending:
            if payload == b"Y":
                self.complete(peerAddress, 0)
            else:
                self.complete(peerAddress, 0x0F)
        elif payload == b"D":
            self.drop(peerAddress, False)
        elif payload.startswith(b"A") and len(payload) >= 3 and peerAddress in self.links:
            self.data(peerAddress, payload[2:], payload[1] & 3)

    def data(self, peerAddress, payload, packetBoundary=2):
        if peerAddress not in self.links:
            return
        for position in range(0, len(payload), self.aclLimit):
            part = payload[position : position + self.aclLimit]
            if position:
                boundaryFlag = 1
            else:
                boundaryFlag = packetBoundary
            word = self.links[peerAddress] | (boundaryFlag << 12)
            self.emit(b"\x02" + struct.pack("<HH", word, len(part)) + part)

    def packet(self, pkt):
        if not pkt:
            return
        if pkt[0] == 2 and len(pkt) >= 5:
            word, packetLength = struct.unpack_from("<HH", pkt, 1)
            handle, packetBoundary = word & 4095, (word >> 12) & 3
            peerAddress = next(
                (
                    deviceAddress
                    for deviceAddress, linkHandle in self.links.items()
                    if linkHandle == handle
                ),
                None,
            )
            if packetLength != len(pkt) - 5 or peerAddress is None:
                return
            self.emit(hci.event(0x13, struct.pack("<BHH", 1, handle, 1)))
            if peerAddress == HOST_DEVICE.addr:
                self.service.fragment(packetBoundary, bytes(pkt[5:]))
            elif not self.send(peerAddress, bytes([65, packetBoundary]) + pkt[5:]):
                self.drop(peerAddress, False)
        elif pkt[0] == 1 and len(pkt) >= 4 and len(pkt) == pkt[3] + 4:
            super().packet(pkt)

    def command(self, operation, parameters):
        if operation in (0x0401, 0x0405, 0x0406, 0x0409, 0x040A, 0x0C1A, 0x1009):
            self.trace("HCI %04x" % operation)
        if operation == 0x1005:
            self.ok(operation, struct.pack("<HBHH", ACL_SIZE, 64, 4, 0))
        elif operation == 0x1001:
            self.ok(operation, VERSION)
        elif operation == 0x1003:
            self.ok(operation, FEATURES)
        elif operation == 0x1004:
            self.ok(operation, b"\0\0" + FEATURES)
        elif operation == 0x0C33 and len(parameters) >= 7:
            self.aclLimit = max(27, min(ACL_SIZE, U16.unpack_from(parameters)[0] or ACL_SIZE))
            self.ok(operation)
        elif operation == 0x0C35:  # Host Number Of Completed Packets has no response.
            return
        elif operation >> 10 == 0x3F:
            self.ok(operation)
        elif operation == 0x0401 and self.notice:
            self.inquire(operation, parameters)
        elif operation == 0x0402:
            self.search = None
            super().command(operation, parameters)
        elif operation in (0x0401, 0x0419):
            self.devices = [HOST_DEVICE, *self.peers(operation == 0x0401), *self.physical.values()]
            super().command(operation, parameters)
        elif operation == 0x0405 and len(parameters) >= 6:
            peerAddress = parameters[:6]
            self.emit(hci.cmd_status(operation))
            if peerAddress in self.links or peerAddress in self.pending:
                self.complete(peerAddress, 0x0B)
            elif peerAddress == HOST_DEVICE.addr:
                self.complete(peerAddress)
            elif peerAddress in self.physical:
                if peerAddress in self.windowsPaired:
                    hint = "Already paired on the host."
                else:
                    hint = "Pair this device on the host."
                self.notice("bt-message", hint)
                self.complete(peerAddress, hci.ST_PAGE_TIMEOUT)
            elif len(self.links) >= 8 or not self.send(peerAddress, b"C"):
                self.complete(peerAddress, 4)
            else:
                self.waitFor(peerAddress)
        elif operation in (0x0409, 0x040A) and parameters[:6] in self.pending:
            self.emit(hci.cmd_status(operation))
            accepted = parameters[:6] == HOST_DEVICE.addr
            if not accepted:
                if operation == 0x409:
                    connectionResponse = b"Y"
                else:
                    connectionResponse = b"N"
                accepted = self.send(parameters[:6], connectionResponse)
            if accepted and operation == 0x409:
                connectionStatus = 0
            else:
                connectionStatus = 0x0F
            self.complete(parameters[:6], connectionStatus)
        elif operation == 0x0408 and parameters[:6] in self.pending:
            self.ok(operation, parameters[:6])
            self.pending.remove(parameters[:6])
            self.deadlines.pop(parameters[:6], None)
            self.send(parameters[:6], b"D")
        elif (
            operation
            in (
                0x406,
                0x40F,
                0x411,
                0x413,
                0x41B,
                0x41C,
                0x41D,
                0x41F,
                0x807,
                0x809,
                0x80C,
                0x80D,
                0xC36,
                0xC37,
                0x1403,
                0x1405,
            )
            and len(parameters) >= 2
        ):
            handle = U16.unpack_from(parameters)[0] & 4095
            peerAddress = next(
                (
                    deviceAddress
                    for deviceAddress, linkHandle in self.links.items()
                    if linkHandle == handle
                ),
                None,
            )
            self.linkCommand(operation, peerAddress, U16.pack(handle))
        elif operation == 0x080B and len(parameters) == 7:
            self.emit(hci.cmd_status(operation))
            self.emit(hci.event(0x12, b"\0" + parameters))
        else:
            super().command(operation, parameters)

    def linkCommand(self, operation, peerAddress, handle):
        query = {
            0x809: b"\0",
            0x80C: b"\0\0",
            0x80D: b"",
            0xC36: b"\x00\x7d",
            0xC37: b"",
            0x1403: b"\xff",
            0x1405: b"\xd8",
        }
        if operation in query:
            if peerAddress:
                status = b"\0"
            else:
                status = b"\x02"
            self.emit(hci.cmd_complete(operation, status + handle + query[operation]))
            return
        # The local link carries plain ACL data only. Do not claim that it
        # supports authentication, encryption or synchronous voice channels.
        if not peerAddress or operation in (0x411, 0x413):
            if peerAddress:
                commandStatus = 0x11
            else:
                commandStatus = 2
            self.emit(hci.cmd_status(operation, commandStatus))
            return
        self.emit(hci.cmd_status(operation))
        if operation == 0x406:
            self.drop(peerAddress)
            return
        event, data = {
            0x40F: (0x1D, b"\x18\x00"),
            0x41B: (11, FEATURES),
            0x41C: (0x23, b"\0\0" + FEATURES),
            0x41D: (12, VERSION[3:]),
            0x41F: (0x1C, b"\x00\x00"),
            0x807: (0x14, b"\0\0\0"),
        }[operation]
        self.emit(hci.event(event, b"\0" + handle + data))


class Controller:
    """H4 stream on VM loopback, or a direct mailbox callback for EKA2."""

    def __init__(self, instance, service, log, root=Path("build/studio-bt"), notify=None):
        self.address = addressFor(instance)
        self.root = Path(root).resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.log = log
        self.notify = notify
        self.receive = None
        self.writer = None
        self.path = self.root / self.address.hex()
        self.exchange = self.root / (instance + "-files")
        if self.exchange.is_symlink():
            raise ValueError("Invalid Bluetooth folder.")
        self.exchange.mkdir(mode=0o700, exist_ok=True)
        self.bus = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.bus.setblocking(False)
        try:
            self.bus.bind(str(self.path))
        except OSError:
            # Recover a socket left by an interrupted session. Never displace
            # another live phone or a non-socket file.
            try:
                self.bus.sendto(b"?", str(self.path))
            except ConnectionRefusedError:
                if not self.path.is_socket() or self.path.is_symlink():
                    raise
                self.path.unlink()
                self.bus.bind(str(self.path))
            else:
                self.bus.close()
                raise RuntimeError("This Bluetooth profile is already active.")
        self.loop = asyncio.new_event_loop()
        self.radio = Radio(
            self.address,
            self.emit,
            self.loop.call_later,
            self.peers,
            self.send,
            service,
            self.trace,
        )
        self.radio.notice = notify

        def sendToRadio(payloadBytes):
            return self.radio.data(HOST_DEVICE.addr, payloadBytes)

        service.transmit = sendToRadio
        self.service = service
        self.transferDeadline = None
        self.loop.add_reader(self.bus.fileno(), self.incoming)
        self.server = self.loop.run_until_complete(
            asyncio.start_server(self.client, "127.0.0.1", 0)
        )
        self.port = self.server.sockets[0].getsockname()[1]
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()

    def trace(self, messageText):
        print("Bluetooth:", messageText, file=self.log, flush=True)

    def received(self, name, data):
        if len(list(self.exchange.glob("rx-*"))) >= 4:
            raise ValueError("Bluetooth inbox is full.")
        token = "rx-" + secrets.token_hex(12)
        with (self.exchange / token).open("xb") as destinationFile:
            destinationFile.write(data)
        self.notify("bt-file", [token, name[:240], len(data)])

    def stage(self, token, filename):
        if not re.fullmatch("tx-[a-f0-9]{24}", token):
            return
        path = self.exchange / token
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
                raise ValueError("Bluetooth file is missing or too large.")
            data = path.read_bytes()
            self.loop.call_soon_threadsafe(self.push, filename, data)
        except (OSError, ValueError) as errorDetails:
            self.service.report(str(errorDetails))
        finally:
            path.unlink(missing_ok=True)

    def push(self, filename, data):
        try:
            self.radio.push(filename, data)
            self.watchTransfer()
        except ValueError as errorDetails:
            self.service.report(str(errorDetails))

    def watchTransfer(self):
        if self.transferDeadline:
            self.transferDeadline.cancel()
        self.transferDeadline = self.loop.call_later(75, self.timeout)

    def timeout(self):
        self.transferDeadline = None
        if self.service.outgoing:
            if not self.service.finishing:
                self.service.abort("Bluetooth transfer timed out. Check the phone and try again.")
            self.radio.drop(HOST_DEVICE.addr)

    def peers(self, visible):
        for item in self.root.glob("*.info"):
            if item.stem == self.address.hex() or item.is_symlink():
                continue
            try:
                path = item.with_suffix("")
                if not path.is_socket():
                    continue
                peerAddress = bytes.fromhex(item.stem)
                if len(peerAddress) != 6 or not self.send(peerAddress, b"?"):
                    continue
                info = item.read_bytes()
                if info and (not visible or info[0] & 1):
                    yield hci.FakeDevice(
                        hci.addr_str(peerAddress),
                        info[4:].decode("utf-8", "replace") or "Symbian",
                        int.from_bytes(info[1:4], "little") or 0x020C,
                    )
            except (ValueError, OSError):
                continue

    def send(self, peerAddress, payload):
        try:
            return self.bus.sendto(payload, str(self.root / peerAddress.hex())) == len(payload)
        except OSError:
            return False

    def incoming(self):
        try:
            data, origin = self.bus.recvfrom(4100)
            if origin and Path(origin).parent == self.root and len(Path(origin).name) == 12:
                self.radio.peer(bytes.fromhex(Path(origin).name), data)
        except (ValueError, OSError) as errorDetails:
            self.trace(str(errorDetails))

    def emit(self, packet):
        if self.writer:
            self.writer.write(packet)
        elif self.receive:
            self.receive(packet)

    def process(self, pkt):
        try:
            self.radio.packet(pkt)
            if self.transferDeadline and self.service.outgoing and pkt[:1] == b"\x02":
                self.watchTransfer()
            if (
                len(pkt) >= 4
                and pkt[0] == 1
                and U16.unpack_from(pkt, 1)[0] in (0xC03, 0xC13, 0xC1A, 0xC24)
            ):
                info = self.path.with_suffix(".info")
                if self.notify:
                    self.notify("bt-state", self.radio.scan)
                if self.radio.scan:
                    temporaryPath = self.path.with_suffix(".new")
                    temporaryPath.write_bytes(
                        bytes([self.radio.scan])
                        + self.radio.cod.to_bytes(3, "little")
                        + self.radio.name.split(b"\0")[0]
                    )
                    temporaryPath.replace(info)
                else:
                    info.unlink(missing_ok=True)
        except (ValueError, IndexError, OSError, struct.error) as errorDetails:
            self.trace("Invalid packet: " + str(errorDetails))

    def packet(self, pkt):
        if not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.process, bytes(pkt))

    async def client(self, reader, writer):
        if self.writer:
            writer.close()
            return
        self.writer = writer
        self.trace("H4 connected")
        bufferData = bytearray()
        try:
            while True:
                chunk = await reader.read(4096)
                if not chunk:
                    break
                bufferData.extend(chunk)
                for data in readH4(bufferData):
                    self.process(data)
                await writer.drain()
        except (ValueError, OSError) as errorDetails:
            self.trace(str(errorDetails))
        finally:
            self.writer = None
            self.radio.reset()
            if self.notify:
                self.notify("bt-state", 0)
            self.path.with_suffix(".info").unlink(missing_ok=True)
            writer.close()
            self.trace("H4 disconnected")

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join()
        self.server.close()
        # Python 3.13 waits for accepted connections as well. The H4 client
        # belongs to QEMU, which stops only after this controller has closed.
        if self.writer:
            self.writer.close()
        tasks = asyncio.all_tasks(self.loop)
        if tasks:
            for task in tasks:
                task.cancel()
            self.loop.run_until_complete(asyncio.gather(*tasks, return_exceptions=True))
        self.loop.run_until_complete(self.server.wait_closed())
        self.radio.reset()
        self.service.close()
        self.loop.close()
        self.bus.close()
        self.path.unlink(missing_ok=True)
        self.path.with_suffix(".info").unlink(missing_ok=True)
        for path in self.exchange.iterdir():
            if re.fullmatch("[rt]x-[a-f0-9]{24}", path.name):
                path.unlink(missing_ok=True)
        if not any(self.exchange.iterdir()):
            self.exchange.rmdir()


def create(instance, notify, log):
    from bt_object_push import ObjectPush

    def receiveFile(fileName, fileContents):
        return controller.received(fileName, fileContents)

    def reportTransfer(messageText):
        return notify("bt-message", messageText)

    def traceTransfer(message):
        return controller.trace(message)

    def scheduleTransfer(delaySeconds, callback):
        return controller.loop.call_later(delaySeconds, callback)

    service = ObjectPush(
        receiveFile,
        reportTransfer,
        traceTransfer,
        scheduleTransfer,
    )
    controller = Controller(instance, service, log, notify=notify)
    return controller
