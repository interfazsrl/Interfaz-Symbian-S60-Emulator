"""Windows Bluetooth tests use synthetic device records and a scripted socket only."""

import ctypes
import struct
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import bt_windows as bluetooth

ADDRESS = 0x020000ABCDEF
SUCCESS = b"\xa0\0\3"
CONTINUE = b"\x90\0\3"


class WindowsBluetoothTests(TestCase):
    def testPairedDevicesReadsOnlyAuthenticatedRecordsAndCloses(self):
        api = Mock()
        records = iter([("zeta", ADDRESS, 1), ("ignored", 7, 0), ("Ada", 1, 1), ("Ada", 1, 1)])

        def advance(handle, dest):
            self.assertEqual(handle, 42)
            item = ctypes.cast(dest, ctypes.POINTER(bluetooth._Device)).contents
            self.assertEqual(item.size, 560)
            rec = next(records, None)
            if rec is None:
                return False
            title, item.address, item.authenticated = rec
            raw = title.encode("utf-16-le")
            ctypes.memmove(item.name, raw, len(raw))
            return True

        def first(sourceFile, dest):
            params = ctypes.cast(sourceFile, ctypes.POINTER(bluetooth._Search)).contents
            self.assertEqual(params.size, ctypes.sizeof(bluetooth._Search))
            self.assertTrue(params.authenticated)
            self.assertFalse(params.inquiry or params.unknown or params.remembered or params.radio)
            advance(42, dest)
            return 42

        api.BluetoothFindFirstDevice.side_effect = first
        api.BluetoothFindNextDevice.side_effect = advance
        with (
            patch.object(bluetooth, "_dll", return_value=api),
            patch.object(ctypes, "get_last_error", return_value=259, create=True),
        ):
            self.assertEqual(bluetooth.pairedDevices(), [("Ada", 1), ("zeta", ADDRESS)])
        api.BluetoothFindDeviceClose.assert_called_once_with(42)

    def testUnpairedAndInvalidInputsNeverOpenSocket(self):
        with (
            patch.object(bluetooth, "pairedDevices", return_value=[]),
            patch.object(bluetooth.socket, "socket") as create,
        ):
            for args in [
                (True, "file", b""),
                (1 << 48, "file", b""),
                (1, "a/b", b""),
                (1, "a\\b", b""),
                (1, "a:b", b""),
                (1, "..", b""),
                (1, "\0", b""),
                (1, "x" * 111, b""),
                (1, "name", None),
            ]:
                with self.assertRaises(ValueError):
                    bluetooth.sendFile(*args)
            with self.assertRaisesRegex(OSError, "Pair"):
                bluetooth.sendFile(ADDRESS, "test.bin", b"data")
            create.assert_not_called()

    def testEncryptedRfcommUsesObjectPushGuidAndDynamicChannel(self):
        sock, api = Mock(), Mock()
        sock.fileno.return_value = 5
        api.connect.return_value = -1
        api.WSAGetLastError.return_value = 10035
        sock.getsockopt.return_value = 0
        with (
            patch.object(bluetooth, "_dll", return_value=api),
            patch.object(bluetooth.select, "select", return_value=([], [sock], [])) as wait,
        ):
            bluetooth._connect(sock, ADDRESS)
        wait.assert_called_once_with([], [sock], [sock], 30)
        sock.setsockopt.assert_called_once_with(3, 2, 1)
        handle, addr, length = api.connect.call_args.args
        self.assertEqual((handle, length), (5, 30))
        self.assertEqual(
            struct.unpack("<HQ16sI", addr),
            (32, ADDRESS, bytes.fromhex("0511000000000010800000805f9b34fb"), 0),
        )

    def testRfcommTimeout(self):
        api = Mock()
        api.connect.return_value = -1
        api.WSAGetLastError.return_value = 10035
        with (
            patch.object(bluetooth, "_dll", return_value=api),
            patch.object(bluetooth.select, "select", return_value=([], [], [])),
        ):
            with self.assertRaises(TimeoutError):
                bluetooth._connect(Mock(), ADDRESS)

    def testReceiveOpensSystemWizardOnRequest(self):
        api = Mock()

        def getdir(bufferData, _):
            bufferData.value = "system"
            return len(bufferData.value)

        api.GetSystemDirectoryW.side_effect = getdir
        with (
            patch.object(bluetooth, "_dll", return_value=api),
            patch.object(bluetooth.subprocess, "Popen") as launch,
        ):
            bluetooth.receiveFile()
        launch.assert_called_once_with([str(Path("system") / "fsquirt.exe"), "-receive"])


class ClassicDiscoveryTests(TestCase):
    def setUp(self):
        self.api = Mock()
        self.enterContext(patch.object(bluetooth, "_dll", return_value=self.api))
        self.devices = self.enterContext(patch.object(bluetooth, "_devices"))

        def first(sourceFile, dest):
            self.assertEqual(
                ctypes.cast(sourceFile, ctypes.POINTER(ctypes.c_uint32)).contents.value, 4
            )
            ctypes.cast(dest, ctypes.POINTER(ctypes.c_void_p)).contents.value = 52
            return 51

        self.api.BluetoothFindFirstRadio.side_effect = first

    @staticmethod
    def item(name, address, stamp, paired=False, connected=False, cod=0x5A020C):
        item = bluetooth._Device(
            address=address, authenticated=paired, connected=connected, deviceClass=cod
        )
        item.lastSeen[7] = stamp
        raw = name.encode("utf-16-le")
        ctypes.memmove(item.name, raw, len(raw))
        return item

    def assertClosed(self):
        self.api.BluetoothFindRadioClose.assert_called_once_with(51)
        self.api.CloseHandle.assert_called_once_with(52)

    def testLiveInquirySkipsStaleCacheIncludingBondedDevices(self):
        older = [
            self.item("old", 1, 13, True),
            self.item("seen again", 2, 20, True),
            self.item("connected", 3, 5, True),
            self.item("old unpaired", 4, 3),
        ]
        # Windows returns a temporary, identical stLastSeen for all inquiry rows.
        inquiry = [self.item("query", inquirySettings, 80) for inquirySettings in range(1, 6)]
        fresh = [
            older[0],
            self.item("seen again", 2, 81, True),
            self.item("connected", 3, 5, True, True),
            older[3],
            self.item("new", 5, 82),
            self.item("new", 5, 82),
            self.item("unrelated", 6, 82),
        ]
        self.devices.side_effect = [older, inquiry, fresh]
        self.assertEqual(
            bluetooth.discoverDevices(),
            [
                ("connected", 3, 0x5A020C, True),
                ("new", 5, 0x5A020C, False),
                ("seen again", 2, 0x5A020C, True),
            ],
        )
        params = [call.args[1] for call in self.devices.call_args_list]
        self.assertEqual(
            [
                (inquirySettings.inquiry, inquirySettings.timeout, inquirySettings.radio)
                for inquirySettings in params
            ],
            [(0, 0, 52), (1, 3, 52), (0, 0, 52)],
        )
        self.assertTrue(
            all(
                inquirySettings.authenticated
                and inquirySettings.connected
                and inquirySettings.remembered
                and inquirySettings.unknown
                for inquirySettings in params
            )
        )
        self.assertClosed()

    def testLiveDeviceThatIsNotRetainedInTheCache(self):
        old = self.item("previously known", 1, 3, True)
        new = self.item("nearby", 7, 9)
        self.devices.side_effect = [[old], [old, new], []]
        self.assertEqual(bluetooth.discoverDevices(), [("nearby", 7, 0x5A020C, False)])
        self.assertClosed()

    def testEmptyInquiryIsNotARadioError(self):
        self.devices.return_value = []
        self.assertEqual(bluetooth.discoverDevices(), [])
        self.assertClosed()

    def testMissingRadioDoesNotReadDeviceCache(self):
        self.api.BluetoothFindFirstRadio.side_effect = None
        self.api.BluetoothFindFirstRadio.return_value = None
        with self.assertRaises(bluetooth.BluetoothUnavailableError):
            bluetooth.discoverDevices()
        self.devices.assert_not_called()
        self.api.BluetoothFindRadioClose.assert_not_called()
        self.api.CloseHandle.assert_not_called()

    def testFailedInquiryReleasesHandles(self):
        self.devices.side_effect = [[], OSError("Radio disabled")]
        with self.assertRaises(bluetooth.BluetoothUnavailableError):
            bluetooth.discoverDevices()
        self.assertClosed()

    def testBusyStackRetriesOnlyTheInquiry(self):
        error = OSError()
        error.winerror = 1238
        self.devices.side_effect = [[], error, [], []]
        self.assertEqual(bluetooth.discoverDevices(), [])
        self.assertEqual(
            [call.args[1].inquiry for call in self.devices.call_args_list], [0, 1, 1, 0]
        )
        self.assertClosed()

    def testParallelSearchReusesInProgressJobWithBoundedWait(self):
        job = Mock()
        job.done.return_value = False
        job.result.side_effect = TimeoutError
        with patch.object(bluetooth, "_pendingInquiry", job):
            with self.assertRaises(TimeoutError):
                bluetooth.discoverDevices()
        job.result.assert_called_once_with(timeout=14)
        self.devices.assert_not_called()


class ObjectPushTests(TestCase):
    def testGuestObjectPushRoundTripInMemory(self):
        from guest.bt_object_push import ObjectPush

        received, sock = Mock(), Mock()
        peer = ObjectPush(received, Mock())
        replies = bytearray()

        def recv(size):
            part = bytes(replies[:size])
            del replies[:size]
            return part

        def sendPeerPacket(pkt):
            return replies.extend(peer.request(pkt))

        sock.sendall.side_effect = sendPeerPacket
        sock.recv.side_effect = recv
        data = bytes(range(256)) * 40
        bluetooth._push(sock, "caf\u00e9.jpg\0".encode("utf-16-be"), data)
        received.assert_called_once_with("caf\u00e9.jpg", data)
        self.assertFalse(replies)

    def send(self, data, replies):
        bufferData = bytearray(replies)
        self.sent = []
        with (
            patch.object(bluetooth, "pairedDevices", return_value=[("Paired", ADDRESS)]),
            patch.object(bluetooth.socket, "socket") as create,
            patch.object(bluetooth, "_connect") as connect,
        ):
            sock = create.return_value.__enter__.return_value
            sock.sendall.side_effect = self.sent.append

            def receiveNextByte(requestedBytes):
                if bufferData:
                    return bytes([bufferData.pop(0)])
                else:
                    return b""

            sock.recv.side_effect = receiveNextByte
            bluetooth.sendFile(ADDRESS, "file.jpg", data)
            create.assert_called_once_with(32, bluetooth.socket.SOCK_STREAM, 3)
            connect.assert_called_once_with(sock, ADDRESS)
            create.return_value.__exit__.assert_called_once()

    def testFragmentedResponsesAndMultiPacketPut(self):
        data = bytes(range(250)) * 2
        cid = bytes.fromhex("cb01020304")
        self.send(data, bytes.fromhex("a0000c100000ff") + cid + CONTINUE * 2 + SUCCESS * 2)
        self.assertEqual(self.sent[0], bytes.fromhex("80000710001000"))
        self.assertEqual(self.sent[-1], b"\x81\0\x08" + cid)
        self.assertEqual([sentPacket[0] for sentPacket in self.sent], [0x80, 2, 2, 0x82, 0x81])
        contents = bytearray()
        for packetIndex, packet in enumerate(self.sent[1:-1]):
            self.assertEqual(int.from_bytes(packet[1:3], "big"), len(packet))
            self.assertLessEqual(len(packet), 255)
            self.assertEqual(packet[3:8], cid)
            body = packet[8:]
            if not packetIndex:
                self.assertEqual(body[:3], b"\x01\0\x15")
                self.assertEqual(body[3:21].decode("utf-16-be"), "file.jpg\0")
                self.assertEqual(body[21:26], b"\xc3" + struct.pack(">I", len(data)))
                body = body[26:]
            if packetIndex == 2:
                self.assertEqual(body[0], 0x49)
            else:
                self.assertEqual(body[0], 0x48)
            self.assertEqual(int.from_bytes(body[1:3], "big"), len(body))
            contents.extend(body[3:])
        self.assertEqual(contents, data)

    def testEmptyFileAndPeerClosingAfterSuccess(self):
        self.send(b"", bytes.fromhex("a0000710000100") + SUCCESS)
        self.assertTrue(self.sent[1].endswith(b"\x49\0\x03"))

    def testRefusedOrTruncatedResponsesNeverClaimSuccess(self):
        for response in (
            "",
            "a00002",
            "a0ffff",
            "a0000710000001",
            "a0000810000100cb",
            "a0000710000100c30003",
            "a0000710000100900003",
        ):
            with self.subTest(response=response), self.assertRaises(OSError):
                self.send(b"file", bytes.fromhex(response))
