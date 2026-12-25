"""BC02 mailbox, H4+ and startup tests without proprietary firmware."""

import ctypes
import queue
import struct
import threading
from unittest import TestCase
from unittest.mock import Mock, patch

from guest import bluetooth_eka2 as bluetooth


class EKA2TransportTests(TestCase):
    def setUp(self):
        radio = self.radio = bluetooth.BluetoothTransport.__new__(bluetooth.BluetoothTransport)
        radio.send = Mock()
        radio.ram = bytearray(4096)
        radio.pending = queue.Queue(maxsize=16)
        radio.nextPacket = None
        radio.aclDue = 0.0
        radio.done = threading.Event()

    def testDriverScope(self):
        self.assertEqual(len(bluetooth.BOARDS), 8)
        self.assertIn("nokia-n93-rm55", bluetooth.BOARDS)
        self.assertNotIn("nokia-808-rm807", bluetooth.BOARDS)
        run = Mock()
        self.assertEqual(bluetooth.bluetoothRom("test", "other@v1", "boot", run), "boot")
        run.assert_not_called()

    def testH4plusHandshakeAndStandardPackets(self):
        radio = self.radio
        radio._uart(bytes.fromhex("060a0102030405060708090a"))
        self.assertEqual(radio._next(), bytes.fromhex("060c2002030405060708090a3000"))
        radio._uart(bytes.fromhex("070100"))
        self.assertEqual(radio._next(), bytes.fromhex("0701cc"))
        radio._uart(bytes.fromhex("0101fc00"))
        self.assertEqual(radio._next(), bytes.fromhex("040e040101fc00"))
        radio.send.assert_not_called()
        for packet in ("01030c00", "020120040000000100", "020120010001"):
            frame = bytes.fromhex(packet)
            radio._uart(frame + bytes(len(frame) % 2))
            radio.send.assert_called_with(frame)
        self.assertIsNone(radio._next())

    def testOrderAndConnectionSettle(self):
        radio = self.radio
        connect = bytes.fromhex("04030b0001000102030405060100")
        signal = bytes.fromhex("0201200c00080001000201040001004600")
        ack = bytes.fromhex("0413050101000100")
        for packet in (connect, signal, signal, ack):
            radio.receive(packet)
        with patch.object(bluetooth.time, "monotonic", return_value=1.0) as clock:
            self.assertEqual(radio._next(), connect)
            self.assertIsNone(radio._next())
            clock.return_value = clock.return_value + 0.42
            self.assertEqual(radio._next(), signal)
            self.assertIsNone(radio._next())
            clock.return_value = clock.return_value + 0.07
            self.assertEqual(radio._next(), signal)
            self.assertEqual(radio._next(), ack)
        self.assertIsNone(radio._next())

    def testBidirectionalMailbox(self):
        radio = self.radio

        def compare(addr, expected, target, *_):
            dest = ctypes.cast(addr, ctypes.POINTER(ctypes.c_uint64))
            if dest[0] != ctypes.cast(expected, ctypes.POINTER(ctypes.c_uint64))[0]:
                return False
            dest[0] = target
            return True

        radio.cas = compare
        radio.receive(bytes.fromhex("040e0401030c00"))
        struct.pack_into(
            "<16s6I4s",
            radio.ram,
            0,
            bluetooth._TAG,
            123,
            1,
            123,
            0,
            4,
            0,
            bytes.fromhex("01030c00"),
        )
        self.assertFalse(radio._step(0, 456))
        self.assertTrue(radio._step(0, 123))
        self.assertEqual(struct.unpack_from("<4I", radio.ram, 24), (123, 0, 0, 7))
        radio.send.assert_called_once_with(bytes.fromhex("01030c00"))
        radio.receive(b"abc")
        self.assertTrue(radio._step(0, 123))
        self.assertEqual(
            radio.ram[40 + bluetooth._FRAME : 47 + bluetooth._FRAME],
            bytes.fromhex("040e0401030c00"),
        )
        struct.pack_into("<I", radio.ram, 36, 0)
        self.assertTrue(radio._step(0, 123))
        self.assertEqual(radio.ram[40 + bluetooth._FRAME : 43 + bluetooth._FRAME], b"abc")
        struct.pack_into("<I", radio.ram, 24, 0)
        self.assertFalse(radio._step(0, 123))

    def testScannerIgnoresStaleAndUnalignedSignatures(self):
        memory = bytearray(4 * 4096)
        struct.pack_into("<16s3I", memory, 0, bluetooth._TAG, 11, 8, 0)
        struct.pack_into("<16s3I", memory, 4100, bluetooth._TAG, 11, 8, 11)
        struct.pack_into("<16s3I", memory, 8192, bluetooth._TAG, 19, 8, 19)
        struct.pack_into("<16s3I", memory, 12288, bluetooth._TAG, 0, 8, 0)
        with patch.object(bluetooth, "os") as system:
            system.lseek.side_effect = (0, 4096, 4096, len(memory))
            self.assertEqual(list(bluetooth._slots(memory, 1)), [(8192, 19)])
