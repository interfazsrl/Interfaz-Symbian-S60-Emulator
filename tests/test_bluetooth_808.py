"""Synthetic RM-807 images and local HCI loopback. No firmware or Bluetooth adapter required."""
import hashlib
from pathlib import Path
import selectors
import socket
import struct
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from guest import bluetooth_808 as bridge
from vendor.qembian.tools import rofs, romimg

with patch.object(sys, 'path', sys.path.copy()):
    from vendor.qembian.tools.hostbridge.services import bt


ADDRESS = bytes.fromhex('abcdef000002')
MODEL = bridge.BOARD + '@113.010.1508-test'


class HciTransportTests(TestCase):
    def test_scoped_launcher(self):
        sy = ['python3', 'tools/sydb/sydb.py', '--instance', 'stest']
        cmd = bridge.start_args(sy, 5566, ADDRESS)
        self.assertEqual(cmd, ['python3', str(Path(bridge.__file__).resolve()), '--hci',
                               '5566', ADDRESS.hex(), '--instance', 'stest'])
        self.assertEqual(sy[1], 'tools/sydb/sydb.py')
        for args in [(sy, 65536, ADDRESS), (sy, 10, b''), ([], 1, ADDRESS)]:
            with self.assertRaises(ValueError):
                bridge.start_args(*args)

    def test_fragmented_and_coalesced_frames(self):
        packets = [bytes.fromhex(s) for s in ('040e0401030c00', '020120040003000002', '03010001ff')]
        raw = b''.join(packets)
        for pos in range(len(raw) + 1):
            buf = bytearray(raw[:pos])
            parsed = list(bridge._frames(buf))
            buf.extend(raw[pos:])
            self.assertEqual(parsed + list(bridge._frames(buf)), packets)
            self.assertEqual(buf, b'')
        for malformed in ('01', '020100ffff'):
            with self.assertRaises(ValueError):
                list(bridge._frames(bytearray.fromhex(malformed)))

    def test_vendor_init_stays_local_and_hci_round_trips(self):
        server = self.enterContext(socket.socket())
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        server.settimeout(2)
        sel = self.enterContext(selectors.DefaultSelector())
        ctx, channel = SimpleNamespace(sel=sel, mode='fake'), Mock()
        handler = bridge._service(bt, ctx, channel, server.getsockname()[1], ADDRESS)
        self.addCleanup(handler.close)

        def poll():
            ready = sel.select(2)
            self.assertTrue(ready)
            for key, _ in ready:
                key.data(key.fileobj)

        self.assertEqual(handler.request(1, bt.OP_OPEN, b''), (0, b'\0' + ADDRESS))
        peer = self.enterContext(server.accept()[0])
        peer.settimeout(2)
        vendor = bytes.fromhex('0106fc00')
        self.assertEqual(handler.request(2, bt.OP_TX, vendor), (0, b''))
        self.assertIsNone(handler.request(3, bt.OP_RECV, b''))
        self.assertEqual(bt.unpack_batch(channel.reply.call_args.args[2]), [bt.vendor_reply(vendor)])
        self.assertIsNone(handler.request(4, bt.OP_RECV, b''))
        command = bytes.fromhex('01091000')
        self.assertEqual(handler.request(5, bt.OP_TX, command), (0, b''))
        self.assertEqual(peer.recv(4), command)
        event = bytes.fromhex('040e0a01091000') + ADDRESS
        peer.sendall(event[:1])
        poll()
        self.assertEqual(channel.reply.call_count, 1)
        peer.sendall(event[1:])
        poll()
        channel.reply.assert_called_with(4, 0, bt.pack_batch([event]))
        acl = bytes.fromhex('020120040003000002')
        self.assertEqual(handler.request(9, bt.OP_TX, acl), (0, b''))
        self.assertEqual(peer.recv(len(acl)), acl)
        self.assertIsNone(handler.request(10, bt.OP_RECV, b''))
        peer.sendall(acl)
        poll()
        channel.reply.assert_called_with(10, 0, bt.pack_batch([acl]))
        self.assertIsNone(handler.request(6, bt.OP_RECV, b''))
        peer.close()
        poll()
        channel.reply.assert_called_with(6, bt.KErrDisconnected, b'')
        channel.notify.assert_called_once_with(bt.NOTE_DOWN, 0, struct.pack('<i', bt.KErrDisconnected))
        self.assertFalse(sel.get_map())
        self.assertEqual(handler.request(7, bt.OP_OPEN, b''), (0, b'\0' + ADDRESS))
        self.assertEqual(handler.request(8, bt.OP_CLOSE, b''), (0, b''))
        self.assertFalse(sel.get_map())


def synthetic_flash():
    entries, tree, files = rofs.serialize_tree(dict(entry=None, dirs=[], files=[]), 48)
    image = bytearray(48) + entries
    struct.pack_into('<4sB', image, 0, b'ROFS', 48)
    struct.pack_into('<IIII', image, 8, 48, tree, 48+tree, files)
    struct.pack_into('<I', image, 36, len(image))
    struct.pack_into('<I', image, 44, 1 << 20)
    head = bytearray(4096)
    struct.pack_into('<8sIII', head, 0, b'SYBROFS\0', 8192, 2, 2)
    struct.pack_into('<IIIIII', head, 20, 9, 0, 4096, 11, 4096, len(image))
    return head + b'\x5a' * 4096 + image.ljust(4096, b'\0')


def synthetic_driver():
    data = bytearray(156)
    struct.pack_into('<III', data, 0, 0x10000079, 0x10009D8D, 0x2001CB65)
    data[16:20] = b'EPOC'
    return bytes(data)


class BluetoothOverlayTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.instance = Mock()
        self.instance.running.return_value = False
        self.instance.device_id.return_value = MODEL
        self.instance.read.return_value = {'name': 'stest', '_dir': str(self.root)}
        self.enterContext(patch.dict(sys.modules, {'instance': self.instance, 'device': Mock(),
                                                  'rofs': rofs, 'romimg': romimg}))

    def test_scoped_to_808_stopped_instance(self):
        self.assertEqual(bridge.bluetooth_rom('stest', 'other', Mock(), 'base'), 'base')
        self.instance.read.assert_not_called()
        self.instance.running.return_value = True
        with self.assertRaisesRegex(ValueError, 'Stop'):
            bridge.bluetooth_rom('stest', MODEL, Mock(), 'base')

    def test_private_overlay_preserves_every_other_layer(self):
        kernel = self.root / 'base.img'
        cfg = b'OnDemand=1\r\n'
        kernel.write_bytes(cfg + b'other OnDemand=1')
        source = self.root / 'base.img.rofs'
        source.write_bytes(synthetic_flash())
        rom = SimpleNamespace(base=100, comptype=0, size=kernel.stat().st_size,
                              walk=lambda: [{'path': 'private/101f7988/ESock_Bt.cmi', 'size': len(cfg), 'addr': 100},
                                            {'path': 'sys/bin/hostbridge.ldd'}, {'path': 'sys/bin/hctl_base.dll'}])
        with patch.object(romimg, 'Rom', return_value=rom), \
                patch.object(bridge, '_driver_digest', side_effect=hashlib.sha256), \
                patch.object(bridge, '_build', return_value=synthetic_driver()) as build:
            image = bridge.bluetooth_rom('stest', MODEL, Mock(), kernel)
            self.assertEqual(bridge.bluetooth_rom('stest', MODEL, Mock(), kernel), image)
            build.assert_called_once()
        self.assertEqual(Path(image).read_bytes(), b'OnDemand=0\r\nother OnDemand=1')
        self.assertEqual(kernel.read_bytes(), cfg + b'other OnDemand=1')
        self.assertEqual(source.read_bytes(), synthetic_flash())
        result = Path(image + '.rofs').read_bytes()
        self.assertEqual(result[4096:8192], source.read_bytes()[4096:8192])
        self.assertEqual(struct.unpack_from('<I', result, 8)[0], len(result)-4096)
        self.assertEqual(len(result) % 4096, 0)
        layer = result[8192:]
        size, offset = rofs.lookup(layer, 'sys/bin/' + bridge.DLL)
        self.assertEqual(layer[offset:offset+size], synthetic_driver())

    def test_bad_images_rejected_before_publication(self):
        source, dest = self.root / 'source', self.root / 'dest'
        source.write_bytes(synthetic_flash()[:-1])
        for dll in (b'', synthetic_driver()):
            with self.assertRaises(ValueError):
                bridge._flash(source, dest, dll)
            self.assertFalse(dest.exists())
        with self.assertRaises(ValueError):
            bridge._boot_image(b'')
