"""Windows Bluetooth tests use synthetic device records and a scripted socket only."""
import ctypes as ct
from pathlib import Path
import struct
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import bt_windows as bt


ADDRESS = 0x020000ABCDEF
SUCCESS = b'\xa0\0\3'
CONTINUE = b'\x90\0\3'


class WindowsBluetoothTests(TestCase):
    def test_paired_devices_reads_only_authenticated_records_and_closes(self):
        api = Mock()
        records = iter([('zeta', ADDRESS, 1), ('ignored', 7, 0), ('Ada', 1, 1), ('Ada', 1, 1)])

        def advance(handle, dest):
            self.assertEqual(handle, 42)
            item = ct.cast(dest, ct.POINTER(bt._Device)).contents
            self.assertEqual(item.size, 560)
            rec = next(records, None)
            if rec is None:
                return False
            title, item.address, item.authenticated = rec
            raw = title.encode('utf-16-le')
            ct.memmove(item.name, raw, len(raw))
            return True

        def first(src, dest):
            params = ct.cast(src, ct.POINTER(bt._Search)).contents
            self.assertEqual(params.size, ct.sizeof(bt._Search))
            self.assertTrue(params.authenticated)
            self.assertFalse(params.inquiry or params.unknown or params.remembered or params.radio)
            advance(42, dest)
            return 42

        api.BluetoothFindFirstDevice.side_effect = first
        api.BluetoothFindNextDevice.side_effect = advance
        with patch.object(bt, '_dll', return_value=api), \
                patch.object(ct, 'get_last_error', return_value=259, create=True):
            self.assertEqual(bt.paired_devices(), [('Ada', 1), ('zeta', ADDRESS)])
        api.BluetoothFindDeviceClose.assert_called_once_with(42)

    def test_unpaired_and_invalid_inputs_never_open_socket(self):
        with patch.object(bt, 'paired_devices', return_value=[]), patch.object(bt.socket, 'socket') as create:
            for args in [(True, 'file', b''), (1 << 48, 'file', b''), (1, 'a/b', b''),
                         (1, 'a\\b', b''), (1, 'a:b', b''), (1, '..', b''), (1, '\0', b''),
                         (1, 'x' * 111, b''), (1, 'name', None)]:
                with self.assertRaises(ValueError):
                    bt.send_file(*args)
            with self.assertRaisesRegex(OSError, 'Pair'):
                bt.send_file(ADDRESS, 'test.bin', b'data')
            create.assert_not_called()

    def test_encrypted_rfcomm_uses_object_push_guid_and_dynamic_channel(self):
        sock, api = Mock(), Mock()
        sock.fileno.return_value = 5
        api.connect.return_value = -1
        api.WSAGetLastError.return_value = 10035
        sock.getsockopt.return_value = 0
        with patch.object(bt, '_dll', return_value=api), \
                patch.object(bt.select, 'select', return_value=([], [sock], [])) as wait:
            bt._connect(sock, ADDRESS)
        wait.assert_called_once_with([], [sock], [sock], 30)
        sock.setsockopt.assert_called_once_with(3, 2, 1)
        handle, addr, length = api.connect.call_args.args
        self.assertEqual((handle, length), (5, 30))
        self.assertEqual(struct.unpack('<HQ16sI', addr),
                         (32, ADDRESS, bytes.fromhex('0511000000000010800000805f9b34fb'), 0))

    def test_rfcomm_timeout(self):
        api = Mock()
        api.connect.return_value = -1
        api.WSAGetLastError.return_value = 10035
        with patch.object(bt, '_dll', return_value=api), \
                patch.object(bt.select, 'select', return_value=([], [], [])):
            with self.assertRaises(TimeoutError):
                bt._connect(Mock(), ADDRESS)

    def test_receive_opens_system_wizard_on_request(self):
        api = Mock()

        def getdir(buf, _):
            buf.value = 'system'
            return len(buf.value)

        api.GetSystemDirectoryW.side_effect = getdir
        with patch.object(bt, '_dll', return_value=api), patch.object(bt.subprocess, 'Popen') as launch:
            bt.receive_file()
        launch.assert_called_once_with([str(Path('system') / 'fsquirt.exe'), '-receive'])


class ClassicDiscoveryTests(TestCase):
    def setUp(self):
        self.api = Mock()
        self.enterContext(patch.object(bt, '_dll', return_value=self.api))
        self.devices = self.enterContext(patch.object(bt, '_devices'))

        def first(src, dest):
            self.assertEqual(ct.cast(src, ct.POINTER(ct.c_uint32)).contents.value, 4)
            ct.cast(dest, ct.POINTER(ct.c_void_p)).contents.value = 52
            return 51

        self.api.BluetoothFindFirstRadio.side_effect = first

    @staticmethod
    def item(name, address, stamp, paired=False, connected=False, cod=0x5a020c):
        item = bt._Device(address=address, authenticated=paired, connected=connected, device_class=cod)
        item.last_seen[7] = stamp
        raw = name.encode('utf-16-le')
        ct.memmove(item.name, raw, len(raw))
        return item

    def assert_closed(self):
        self.api.BluetoothFindRadioClose.assert_called_once_with(51)
        self.api.CloseHandle.assert_called_once_with(52)

    def test_live_inquiry_skips_stale_cache_including_bonded_devices(self):
        older = [self.item('old', 1, 13, True), self.item('seen again', 2, 20, True),
                 self.item('connected', 3, 5, True), self.item('old unpaired', 4, 3)]
        # Windows returns a temporary, identical stLastSeen for all inquiry rows.
        inquiry = [self.item('query', i, 80) for i in range(1, 6)]
        fresh = [older[0], self.item('seen again', 2, 81, True),
                 self.item('connected', 3, 5, True, True), older[3],
                 self.item('new', 5, 82), self.item('new', 5, 82),
                 self.item('unrelated', 6, 82)]
        self.devices.side_effect = [older, inquiry, fresh]
        self.assertEqual(bt.discover_devices(), [('connected', 3, 0x5a020c, True),
                                                ('new', 5, 0x5a020c, False),
                                                ('seen again', 2, 0x5a020c, True)])
        params = [call.args[1] for call in self.devices.call_args_list]
        self.assertEqual([(i.inquiry, i.timeout, i.radio) for i in params],
                         [(0, 0, 52), (1, 3, 52), (0, 0, 52)])
        self.assertTrue(all(i.authenticated and i.connected and i.remembered and i.unknown for i in params))
        self.assert_closed()

    def test_live_device_that_is_not_retained_in_the_cache(self):
        old = self.item('previously known', 1, 3, True)
        new = self.item('nearby', 7, 9)
        self.devices.side_effect = [[old], [old, new], []]
        self.assertEqual(bt.discover_devices(), [('nearby', 7, 0x5a020c, False)])
        self.assert_closed()

    def test_empty_inquiry_is_not_a_radio_error(self):
        self.devices.return_value = []
        self.assertEqual(bt.discover_devices(), [])
        self.assert_closed()

    def test_missing_radio_does_not_read_device_cache(self):
        self.api.BluetoothFindFirstRadio.side_effect = None
        self.api.BluetoothFindFirstRadio.return_value = None
        with self.assertRaises(bt.BluetoothUnavailableError):
            bt.discover_devices()
        self.devices.assert_not_called()
        self.api.BluetoothFindRadioClose.assert_not_called()
        self.api.CloseHandle.assert_not_called()

    def test_failed_inquiry_releases_handles(self):
        self.devices.side_effect = [[], OSError('Radio disabled')]
        with self.assertRaises(bt.BluetoothUnavailableError):
            bt.discover_devices()
        self.assert_closed()

    def test_busy_stack_retries_only_the_inquiry(self):
        error = OSError()
        error.winerror = 1238
        self.devices.side_effect = [[], error, [], []]
        self.assertEqual(bt.discover_devices(), [])
        self.assertEqual([call.args[1].inquiry for call in self.devices.call_args_list], [0, 1, 1, 0])
        self.assert_closed()

    def test_parallel_search_reuses_in_progress_job_with_bounded_wait(self):
        job = Mock()
        job.done.return_value = False
        job.result.side_effect = TimeoutError
        with patch.object(bt, '_pending_inquiry', job):
            with self.assertRaises(TimeoutError):
                bt.discover_devices()
        job.result.assert_called_once_with(timeout=14)
        self.devices.assert_not_called()


class ObjectPushTests(TestCase):
    def test_guest_object_push_round_trip_in_memory(self):
        from guest.bt_object_push import ObjectPush

        received, sock = Mock(), Mock()
        peer = ObjectPush(received, Mock())
        replies = bytearray()

        def recv(size):
            part = bytes(replies[:size])
            del replies[:size]
            return part

        sock.sendall.side_effect = lambda pkt: replies.extend(peer.request(pkt))
        sock.recv.side_effect = recv
        data = bytes(range(256)) * 40
        bt._push(sock, 'caf\u00e9.jpg\0'.encode('utf-16-be'), data)
        received.assert_called_once_with('caf\u00e9.jpg', data)
        self.assertFalse(replies)

    def send(self, data, replies):
        buf = bytearray(replies)
        self.sent = []
        with patch.object(bt, 'paired_devices', return_value=[('Paired', ADDRESS)]), \
                patch.object(bt.socket, 'socket') as create, patch.object(bt, '_connect') as connect:
            sock = create.return_value.__enter__.return_value
            sock.sendall.side_effect = self.sent.append
            sock.recv.side_effect = lambda n: bytes([buf.pop(0)]) if buf else b''
            bt.send_file(ADDRESS, 'file.jpg', data)
            create.assert_called_once_with(32, bt.socket.SOCK_STREAM, 3)
            connect.assert_called_once_with(sock, ADDRESS)
            create.return_value.__exit__.assert_called_once()

    def test_fragmented_responses_and_multi_packet_put(self):
        data = bytes(range(250)) * 2
        cid = bytes.fromhex('cb01020304')
        self.send(data, bytes.fromhex('a0000c100000ff') + cid + CONTINUE*2 + SUCCESS*2)
        self.assertEqual(self.sent[0], bytes.fromhex('80000710001000'))
        self.assertEqual(self.sent[-1], b'\x81\0\x08' + cid)
        self.assertEqual([p[0] for p in self.sent], [0x80, 2, 2, 0x82, 0x81])
        contents = bytearray()
        for i, packet in enumerate(self.sent[1:-1]):
            self.assertEqual(int.from_bytes(packet[1:3], 'big'), len(packet))
            self.assertLessEqual(len(packet), 255)
            self.assertEqual(packet[3:8], cid)
            body = packet[8:]
            if not i:
                self.assertEqual(body[:3], b'\x01\0\x15')
                self.assertEqual(body[3:21].decode('utf-16-be'), 'file.jpg\0')
                self.assertEqual(body[21:26], b'\xc3' + struct.pack('>I', len(data)))
                body = body[26:]
            self.assertEqual(body[0], 0x49 if i == 2 else 0x48)
            self.assertEqual(int.from_bytes(body[1:3], 'big'), len(body))
            contents.extend(body[3:])
        self.assertEqual(contents, data)

    def test_empty_file_and_peer_closing_after_success(self):
        self.send(b'', bytes.fromhex('a0000710000100') + SUCCESS)
        self.assertTrue(self.sent[1].endswith(b'\x49\0\x03'))

    def test_refused_or_truncated_responses_never_claim_success(self):
        for response in ('', 'a00002', 'a0ffff', 'a0000710000001', 'a0000810000100cb',
                         'a0000710000100c30003', 'a0000710000100900003'):
            with self.subTest(response=response), self.assertRaises(OSError):
                self.send(b'file', bytes.fromhex(response))
