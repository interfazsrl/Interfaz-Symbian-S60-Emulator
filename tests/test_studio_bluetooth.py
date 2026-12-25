import socket
import struct
import sys
import tempfile
import threading
import unittest
from collections import deque
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from guest.bt_object_push import LIMIT, ObjectPush, frame, obex, packLittleEndianWords
from guest.studio_bluetooth import HOST_DEVICE, Controller, Radio, addressFor, hci, readH4


def command(operation, data=b""):
    return b"\x01" + packLittleEndianWords(operation) + bytes([len(data)]) + data


def acl(data, packetBoundary=2):
    return b"\x02" + packLittleEndianWords(1 | (packetBoundary << 12), len(data)) + data


class TestObjectPush(unittest.TestCase):
    def exchange(self, body):
        queue = deque()
        received = []
        reports = []
        sender = ObjectPush(self.fail, reports.append)

        def recordReceivedFile(fileName, fileData):
            return received.append((fileName, fileData))

        receiver = ObjectPush(recordReceivedFile, self.fail)

        def queueForReceiver(packet):
            return queue.append((receiver, packet))

        sender.transmit = queueForReceiver

        def queueForSender(packet):
            return queue.append((sender, packet))

        receiver.transmit = queueForSender
        sender.push("Música.txt", body)
        steps = 0
        while queue:
            destination, data = queue.popleft()
            destination.fragment(2, data[:7])
            if len(data) > 7:
                destination.fragment(1, data[7:])
            steps = steps + 1
            self.assertLess(steps, 9000)
        self.assertEqual(received, [("Música.txt", body)])
        self.assertEqual(reports, ["Bluetooth file accepted by the phone."])
        self.assertFalse(sender.channel or receiver.channel)

    def testFragmentationCreditsMultiPutAndClose(self):
        self.exchange(bytes(range(256)) * 900)

    def testDisconnectAcknowledgementsPrecedeL2capTeardown(self):
        requests = []
        reports = []
        service = ObjectPush(self.fail, reports.append)
        service.transmit = requests.append
        service.push("file.txt", b"x")
        service.channel[73] = [3, 65, 7]
        service.open = service.initiator = True
        service.position = 1
        service.dlci = 12
        service.reply(65, obex(0xA0))
        self.assertIn(obex(0x81), requests[-1])
        service.reply(65, obex(0xA0))
        self.assertEqual(requests[-1][4:], frame(12, True, 0x53))
        service.rfcomm(65, frame(12, True, 0x73))
        self.assertEqual(requests[-1][4:], frame(0, True, 0x53))
        self.assertFalse(reports)
        service.rfcomm(65, frame(0, True, 0x73))
        self.assertEqual(reports, ["Bluetooth file accepted by the phone."])
        self.assertFalse(service.channel)

    def testEmptyFile(self):
        self.exchange(b"")

    def testSdpRetryIsLimitedAndScopedToTheCurrentTransfer(self):
        requests, reports, timers = [], [], []

        def captureRetryTimer(delaySeconds, callback):
            return timers.append(callback)

        service = ObjectPush(self.fail, reports.append, later=captureRetryTimer)
        service.transmit = requests.append
        service.push("a", b"abc")
        service.sdpAnswer(64, bytes.fromhex("0002350000"))
        self.assertEqual(len(timers), 1)
        service.close()
        service.push("b", b"b")
        before = len(requests)
        timers.pop()()
        self.assertEqual(len(requests), before)
        for index in range(3):
            service.sdpAnswer(64, bytes.fromhex("0002350000"))
            timers.pop()()
            self.assertEqual(requests[-1][4], 6)
        service.sdpAnswer(64, bytes.fromhex("0002350000"))
        self.assertFalse(timers or service.outgoing)
        self.assertIn("Object Push unavailable", reports[-1])

    def testObexSizeLimitAbortAndIncompleteBody(self):
        service = ObjectPush(self.fail, self.fail)
        self.assertEqual(service.request(obex(0x82))[0], 0xC3)
        service.request(obex(0x80, b"\x10\x00\x02\x00"))
        self.assertEqual(service.request(obex(2, b"\xc3" + struct.pack(">I", LIMIT + 1)))[0], 0xCD)
        service.request(obex(2, b"\x48\x00\x04x"))
        self.assertEqual(service.request(obex(0xFF))[0], 0xA0)
        self.assertFalse(service.body)
        self.assertEqual(service.request(obex(0x82, b"\x01\xff\xff"))[0], 0xC0)
        self.assertEqual(service.request(obex(0x82, b"\x01\x00\x05\x00a\xc3\0\0\0\2"))[0], 0xC0)

    def testOnlyMissingSdpIsRetried(self):
        requests, reports, timers = [], [], []

        def captureServiceTimer(delaySeconds, callback):
            return timers.append(callback)

        service = ObjectPush(self.fail, reports.append, later=captureServiceTimer)
        service.transmit = requests.append
        service.push("file", b"x")
        service.signaling(b"\x03\x01" + packLittleEndianWords(8, 0, 72, 2, 0))
        self.assertEqual(len(timers), 1)
        timers.pop()()
        self.assertEqual(requests[-1][-4:], packLittleEndianWords(1, 72))
        service.signaling(b"\x03\x02" + packLittleEndianWords(8, 0, 72, 3, 0))
        self.assertFalse(service.outgoing or timers)
        self.assertIn("refused", reports[-1])

    def testRfcommChecksum(self):
        self.assertEqual(frame(0, True, 0x3F), b"\x03\x3f\x01\x1c")
        with self.assertRaises(ValueError):
            ObjectPush(self.fail, self.fail).rfcomm(64, b"\x03\x3f\x01\x11")


@unittest.skipUnless(sys.platform == "win32", "Windows app")
class TestStudioBluetooth(unittest.TestCase):
    def testWindowsScanRunsOffThreadAndSupersedesACancelledSearch(self):
        from studio.devices import DEFAULT_PHONE
        from studio.runner import Runner

        phoneRunner = Runner(DEFAULT_PHONE)
        inquiry = b'STUDIO ["bt-inquiry",4294967297]\n'
        entered, release = threading.Event(), threading.Event()

        def scan():
            entered.set()
            release.wait(3)
            return [("Office", 123, 0x10010C, False)]

        with patch("studio.bt_windows.discoverDevices", side_effect=scan) as discover:
            phoneRunner.readNotifications(inquiry)
            phoneRunner.bluetooth = True
            for invalid in (b"true", b"0", b"-1", b"1.5", b"9223372036854775808"):
                phoneRunner.readNotifications(inquiry.replace(b"4294967297", invalid))
            discover.assert_not_called()
            phoneRunner.readNotifications(inquiry[:8])
            phoneRunner.readNotifications(inquiry[8:])
            self.assertTrue(entered.wait(2))
            phoneRunner.readNotifications(inquiry.replace(b"97]", b"99]"))
            self.assertTrue(phoneRunner.pending.empty())
            release.set()
            self.assertEqual(
                phoneRunner.pending.get(timeout=2),
                ("bt-results", 4294967299, [[123, "Office", 0x10010C, False]], "ok"),
            )
            discover.assert_called_once()

    def testWindowsScanFailureHasNoPrivateDiagnosticsOrStaleResponse(self):
        from studio.bt_windows import BluetoothUnavailableError
        from studio.devices import DEFAULT_PHONE
        from studio.runner import Runner

        phoneRunner = Runner(DEFAULT_PHONE)
        phoneRunner.bluetooth = True
        for error, reason in [
            (BluetoothUnavailableError, "unavailable"),
            (TimeoutError, "timeout"),
            (OSError, "error"),
        ]:
            with patch("studio.bt_windows.discoverDevices", side_effect=error("private detail")):
                phoneRunner.readNotifications(b'STUDIO ["bt-inquiry",123]\n')
                self.assertEqual(
                    phoneRunner.pending.get(timeout=2), ("bt-results", 123, [], reason)
                )
        with patch("studio.bt_windows.discoverDevices", return_value=[]):
            phoneRunner._inquiryToken = 7
            phoneRunner.stopping = True
            phoneRunner._discover()
            self.assertTrue(phoneRunner.pending.empty())

    def testDriverForEveryBundledPhone(self):
        from guest.bluetooth_808 import BOARD
        from guest.bluetooth_eka2 import BOARDS
        from guest.legacy_bluetooth import DCT4, OMAP
        from studio.devices import PHONES

        builtins = {
            candidatePhone.engine
            for candidatePhone in PHONES
            if candidatePhone.engine and not candidatePhone.template
        }
        self.assertEqual(builtins, BOARDS | DCT4 | OMAP | {BOARD})
        self.assertEqual(len(builtins), 16)

    def testBluetoothFileNoticesAreScopedToTheSession(self):
        from studio.devices import DEFAULT_PHONE
        from studio.runner import Runner

        phoneRunner = Runner(DEFAULT_PHONE)
        accepted = b'STUDIO ["bt-file",["rx-0123456789abcdef00000000","file.txt",5]]\n'
        phoneRunner.readNotifications(accepted)
        self.assertTrue(phoneRunner.pending.empty())
        phoneRunner.bluetooth = True
        phoneRunner.readNotifications(accepted.replace(b"rx-", b"../"))
        phoneRunner.readNotifications(accepted.replace(b",5]", b",17000000]"))
        self.assertTrue(phoneRunner.pending.empty())
        phoneRunner.readNotifications(accepted[:15])
        phoneRunner.readNotifications(accepted[15:])
        self.assertEqual(phoneRunner.pending.get_nowait()[0], "bt-receive")

    def testWindowsFilenameNeverBecomesAPath(self):
        from studio.bt_dialog import displayName

        self.assertEqual(displayName("note.txt"), "note.txt")
        self.assertEqual(displayName("CON.txt"), "Bluetooth file")
        self.assertNotIn("/", displayName("../temp/hello.txt"))
        self.assertNotIn(":", displayName(r"c:\x.txt:other"))
        self.assertNotIn("\\", displayName(r"c:\x.txt"))


class TestDeviceSearch(unittest.TestCase):
    def setUp(self):
        self.events, self.timers, self.notices = [], [], []
        self.peer = hci.FakeDevice("02:11:22:33:44:55", "Second phone")

        def rememberRadioTimer(delaySeconds, callback):
            return self.timers.append((delaySeconds, callback))

        def listVisiblePeers(visible):
            return [self.peer]

        self.radio = Radio(
            addressFor("test"),
            self.events.append,
            rememberRadioTimer,
            listVisiblePeers,
            Mock(),
            Mock(),
            Mock(),
        )

        def recordRadioNotice(event, value):
            return self.notices.append((event, value))

        self.radio.notice = recordRadioNotice
        self.row = [0x123456789ABC, "Café\x00", 0x020C, False]
        self.addr = self.row[0].to_bytes(6, "little")

    def start(self, limit=0):
        self.radio.packet(command(0x401, b"\x33\x8b\x9e\x08" + bytes([limit])))
        self.assertEqual(self.notices[-1][0], "bt-inquiry")
        return self.notices[-1][1]

    def drain(self):
        while self.timers:

            def timerDelay(pair):
                return pair[0]

            self.timers.sort(key=timerDelay)
            self.timers.pop(0)[1]()

    def results(self, kind=hci.EV_INQUIRY_RESULT):
        return [event[4:10] for event in self.events if event[1] == kind]

    def testNativeInquiryMergesWindowsAndVirtualResultsThenResolvesName(self):
        token = self.start()
        self.radio.windowsResults(
            token,
            [
                self.row,
                self.row,
                [],
                None,
                [0, "Invalid", 0, False],
                [1, "Broken", -1, True],
                [1 << 48, "Overflow", 1, False],
                [int.from_bytes(HOST_DEVICE.addr, "little"), "Duplicate", 0, True],
                [int.from_bytes(self.radio.addr, "little"), "Self", 0, True],
            ],
        )
        self.radio.windowsResults(token, [self.row])
        self.drain()
        self.assertCountEqual(self.results(), [HOST_DEVICE.addr, self.peer.addr, self.addr])
        self.assertEqual(self.notices, [("bt-inquiry", token)])
        self.assertEqual(sum(event[1] == hci.EV_INQUIRY_COMPLETE for event in self.events), 1)
        self.radio.packet(command(0x419, self.addr + bytes(4)))
        self.drain()
        self.assertEqual(self.events[-1][3:].rstrip(b"\0"), b"\0" + self.addr + "Café".encode())
        self.radio.packet(command(0x405, self.addr + bytes(7)))
        self.assertEqual(self.events[-1][3], hci.ST_PAGE_TIMEOUT)
        self.radio.send.assert_not_called()
        self.assertFalse(self.radio.links)
        self.assertIn("on the host", self.notices[-1][1])

    def testLimitedExtendedSearchAndMultibyteName(self):
        self.radio.inquiry_mode = 2
        self.row[1] = "界" * 200
        self.row[3] = True
        self.radio.windowsResults(self.start(limit=1), [self.row])
        self.drain()
        self.assertEqual(self.results(hci.EV_EXT_INQUIRY_RESULT), [self.addr])
        name = self.radio.physical[self.addr].name
        self.assertTrue(name and len(name.encode()) <= 230)
        self.assertIn(name.encode(), self.events[-2])
        self.radio.packet(command(0x405, self.addr + bytes(7)))
        self.assertIn("Already paired on the host", self.notices[-1][1])

    def testStopResetAndRetryDiscardLateResults(self):
        first = self.start()
        self.radio.packet(command(0x402))
        self.assertEqual(self.notices, [("bt-inquiry", first)])
        second = self.start()
        self.radio.reset()
        third = self.start()
        self.radio.windowsResults(first, [self.row])
        self.radio.windowsResults(second, [self.row])
        self.radio.windowsResults(third, [], "unavailable")
        self.drain()
        self.assertEqual(self.results(), [HOST_DEVICE.addr, self.peer.addr])
        self.assertFalse(self.radio.physical)
        self.assertEqual(sum(event[1] == hci.EV_INQUIRY_COMPLETE for event in self.events), 1)
        self.assertIn("adapter", self.notices[-1][1])

    def testTimeoutKeepsLocalDevicesAndNewSearchCanRecover(self):
        first = self.start()
        self.drain()
        self.assertIn("timed out", self.notices[-1][1])
        self.radio.windowsResults(first, [self.row])
        self.assertEqual(self.results(), [HOST_DEVICE.addr, self.peer.addr])
        self.radio.windowsResults(self.start(), [self.row])
        self.drain()
        self.assertIn(self.addr, self.results())

    def testSlowDeviceNameResolutionStillArrivesBeforeControllerTimeout(self):
        token = self.start()

        def reportLateWindowsResults():
            return self.radio.windowsResults(token, [self.row])

        self.timers.append((12, reportLateWindowsResults))
        self.drain()
        self.assertIn(self.addr, self.results())
        self.assertEqual(sum(event[1] == hci.EV_INQUIRY_COMPLETE for event in self.events), 1)


class TestController(unittest.TestCase):
    def testH4Stream(self):
        bufferData = bytearray(b"\x01")
        self.assertEqual(list(readH4(bufferData)), [])
        commands = command(0xC03) + acl(b"abc") + command(0x1009)
        bufferData.extend(commands[1:-1])
        self.assertEqual(list(readH4(bufferData)), [command(0xC03), acl(b"abc")])
        bufferData.extend(commands[-1:])
        self.assertEqual(list(readH4(bufferData)), [command(0x1009)])
        for data in (b"\xff", b"\x02\x00\x00\xff\xff"):
            with self.assertRaises(ValueError):
                list(readH4(bytearray(data)))

    def testNativeScanConnectSendClose(self):
        events, air = [[], []], deque()
        radios = []
        for radioIndex in range(2):

            def send(addr, packet, radioIndex=radioIndex):
                air.append((1 - radioIndex, radios[radioIndex].addr, packet))
                return True

            def listEmptyPeers(visible):
                return []

            radios.append(
                Radio(
                    addressFor(str(radioIndex)),
                    events[radioIndex].append,
                    Mock(),
                    listEmptyPeers,
                    send,
                    Mock(),
                    Mock(),
                )
            )

        def drain():
            while air:
                radioIndex, addr, data = air.popleft()
                radios[radioIndex].peer(addr, data)

        initiatingRadio, receivingRadio = radios
        receivingRadio.packet(command(0xC1A, b"\x03"))
        initiatingRadio.packet(command(0x0405, receivingRadio.addr + bytes(7)))
        drain()
        self.assertEqual(events[1][-1][1], 4)
        receivingRadio.packet(command(0x0409, initiatingRadio.addr + b"\1"))
        drain()
        self.assertEqual(initiatingRadio.links, {receivingRadio.addr: 1})
        self.assertEqual(receivingRadio.links, {initiatingRadio.addr: 1})
        initiatingRadio.packet(acl(b"phone to phone"))
        drain()
        self.assertIn(acl(b"phone to phone"), events[1])
        receivingRadio.packet(command(0x406, packLittleEndianWords(1) + b"\x13"))
        drain()
        self.assertFalse(initiatingRadio.links or receivingRadio.links)

    def testIncomingPhoneMustAcceptBeforeAnyData(self):
        events = []
        timeouts = []
        opp = Mock(outgoing=None)

        def rememberIncomingTimeout(delaySeconds, callback):
            return timeouts.append(callback)

        receivingRadio = Radio(
            addressFor("phone"),
            events.append,
            rememberIncomingTimeout,
            Mock(),
            Mock(),
            opp,
            Mock(),
        )
        with self.assertRaises(ValueError):
            receivingRadio.push("x", b"abc")
        receivingRadio.packet(command(0xC1A, b"\x02"))
        receivingRadio.push("x", b"abc")
        opp.push.assert_not_called()
        receivingRadio.packet(command(0x40A, HOST_DEVICE.addr + b"\x0f"))
        opp.push.assert_not_called()
        self.assertFalse(receivingRadio.links)
        receivingRadio.push("x", b"abc")
        timeouts[0]()
        self.assertIn(HOST_DEVICE.addr, receivingRadio.pending)
        receivingRadio.packet(command(0x409, HOST_DEVICE.addr + b"\0"))
        opp.push.assert_called_once_with("x", b"abc")

    def testSdpStaysOpenUntilRfcommIsConnected(self):
        service = ObjectPush(self.fail, self.fail)
        requests = []
        service.transmit = requests.append
        service.push("file.txt", b"hello")
        service.channel[72] = [1, 64, 7]
        service.sdpAnswer(64, bytes.fromhex("00073505190003080900"))
        self.assertEqual(service.channel[72], [1, 64, 7])
        self.assertEqual(requests[-1][4], 2)
        self.assertEqual(requests[-1][-4:], packLittleEndianWords(3, 73))

    @unittest.skipUnless(
        hasattr(socket, "AF_UNIX") and hasattr(__import__("os"), "getuid"), "Linux VM"
    )
    def testLocalSocketDiscoveryAndCleanup(self):
        with tempfile.TemporaryDirectory() as root:
            firstController = Controller("sone", Mock(), StringIO(), Path(root))
            secondController = Controller("stwo", Mock(), StringIO(), Path(root))
            try:
                self.assertEqual(list(firstController.peers(True)), [])
                secondController.process(command(0xC13, b"Phone"))
                secondController.process(command(0xC1A, b"\3"))
                self.assertEqual([peer.name for peer in firstController.peers(True)], ["Phone"])
                secondController.process(command(0xC1A, b"\2"))
                self.assertEqual(list(firstController.peers(True)), [])
                with socket.create_connection(
                    ("127.0.0.1", firstController.port), timeout=2
                ) as connection:
                    connection.sendall(command(0x1009))
                    self.assertEqual(
                        connection.recv(13, socket.MSG_WAITALL),
                        hci.cmd_complete(0x1009, b"\0" + firstController.address),
                    )
                    # QEMU holds the socket open while the controller stops.
                    firstController.close()
                    self.assertEqual(connection.recv(1), b"")
            finally:
                if not firstController.loop.is_closed():
                    firstController.close()
                secondController.close()
            self.assertEqual(list(Path(root).iterdir()), [])
