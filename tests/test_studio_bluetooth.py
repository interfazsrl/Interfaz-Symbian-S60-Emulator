from collections import deque
from io import StringIO
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from guest.bt_object_push import ObjectPush, obex, le, LIMIT, frame
from guest.studio_bluetooth import PC, Radio, Controller, address_for, read_h4, hci


def command(op, data=b''):
    return b'\x01'+le(op)+bytes([len(data)])+data


def acl(data, pb=2):
    return b'\x02'+le(1|(pb<<12),len(data))+data


class TestObjectPush(unittest.TestCase):
    def exchange(self,body):
        queue = deque()
        received = []
        reports = []
        a = ObjectPush(self.fail,reports.append)
        b = ObjectPush(lambda n,d: received.append((n,d)),self.fail)
        a.transmit = lambda packet: queue.append((b, packet))
        b.transmit = lambda packet: queue.append((a, packet))
        a.push('Música.txt',body)
        steps = 0
        while queue:
            s,data = queue.popleft()
            s.fragment(2,data[:7])
            if len(data)>7:
                s.fragment(1,data[7:])
            steps += 1
            self.assertLess(steps,9000)
        self.assertEqual(received,[('Música.txt',body)])
        self.assertEqual(reports,['Bluetooth file accepted by the phone.'])
        self.assertFalse(a.channel or b.channel)

    def test_fragmentation_credits_multi_put_and_close(self):
        self.exchange(bytes(range(256))*900)

    def test_disconnect_acknowledgements_precede_l2cap_teardown(self):
        requests=[]
        reports=[]
        service=ObjectPush(self.fail,reports.append)
        service.transmit=requests.append
        service.push('file.txt',b'x')
        service.channel[73]=[3,65,7]
        service.open=service.initiator=True
        service.position=1
        service.dlci=12
        service.reply(65,obex(0xa0))
        self.assertIn(obex(0x81),requests[-1])
        service.reply(65,obex(0xa0))
        self.assertEqual(requests[-1][4:],frame(12,True,0x53))
        service.rfcomm(65,frame(12,True,0x73))
        self.assertEqual(requests[-1][4:],frame(0,True,0x53))
        self.assertFalse(reports)
        service.rfcomm(65,frame(0,True,0x73))
        self.assertEqual(reports,['Bluetooth file accepted by the phone.'])
        self.assertFalse(service.channel)

    def test_empty_file(self):
        self.exchange(b'')

    def test_sdp_retry_is_limited_and_scoped_to_the_current_transfer(self):
        requests, reports, timers = [], [], []
        service=ObjectPush(self.fail,reports.append,later=lambda t,f:timers.append(f))
        service.transmit=requests.append
        service.push('a',b'abc')
        service.sdp_answer(64,bytes.fromhex('0002350000'))
        self.assertEqual(len(timers),1)
        service.close()
        service.push('b',b'b')
        before=len(requests)
        timers.pop()()
        self.assertEqual(len(requests),before)
        for i in range(3):
            service.sdp_answer(64,bytes.fromhex('0002350000'))
            timers.pop()()
            self.assertEqual(requests[-1][4],6)
        service.sdp_answer(64,bytes.fromhex('0002350000'))
        self.assertFalse(timers or service.outgoing)
        self.assertIn('Object Push unavailable',reports[-1])

    def test_obex_size_limit_abort_and_incomplete_body(self):
        service = ObjectPush(self.fail,self.fail)
        self.assertEqual(service.request(obex(0x82))[0],0xc3)
        service.request(obex(0x80,b'\x10\x00\x02\x00'))
        self.assertEqual(service.request(obex(2,b'\xc3'+struct.pack('>I',LIMIT+1)))[0],0xcd)
        service.request(obex(2,b'\x48\x00\x04x'))
        self.assertEqual(service.request(obex(0xff))[0],0xa0)
        self.assertFalse(service.body)
        self.assertEqual(service.request(obex(0x82,b'\x01\xff\xff'))[0],0xc0)
        self.assertEqual(service.request(obex(0x82,b'\x01\x00\x05\x00a\xc3\0\0\0\2'))[0],0xc0)

    def test_only_missing_sdp_is_retried(self):
        requests, reports, timers = [], [], []
        service=ObjectPush(self.fail,reports.append,later=lambda t,f:timers.append(f))
        service.transmit=requests.append
        service.push('file',b'x')
        service.signaling(b'\x03\x01'+le(8,0,72,2,0))
        self.assertEqual(len(timers),1)
        timers.pop()()
        self.assertEqual(requests[-1][-4:],le(1,72))
        service.signaling(b'\x03\x02'+le(8,0,72,3,0))
        self.assertFalse(service.outgoing or timers)
        self.assertIn('refused',reports[-1])

    def test_rfcomm_checksum(self):
        self.assertEqual(frame(0,True,0x3f),b'\x03\x3f\x01\x1c')
        with self.assertRaises(ValueError):
            ObjectPush(self.fail,self.fail).rfcomm(64,b'\x03\x3f\x01\x11')


@unittest.skipUnless(sys.platform == 'win32', 'Windows app')
class TestStudioBluetooth(unittest.TestCase):
    def test_windows_scan_runs_off_thread_and_supersedes_a_cancelled_search(self):
        from studio.devices import DEFAULT_PHONE
        from studio.runner import Runner
        r=Runner(DEFAULT_PHONE)
        inquiry=b'STUDIO ["bt-inquiry",4294967297]\n'
        entered,release=threading.Event(),threading.Event()
        def scan():
            entered.set()
            release.wait(3)
            return [('Office',123,0x10010c,False)]
        with patch('studio.bt_windows.discover_devices',side_effect=scan) as discover:
            r.read_notifications(inquiry)
            r.bluetooth=True
            for invalid in (b'true',b'0',b'-1',b'1.5',b'9223372036854775808'):
                r.read_notifications(inquiry.replace(b'4294967297',invalid))
            discover.assert_not_called()
            r.read_notifications(inquiry[:8])
            r.read_notifications(inquiry[8:])
            self.assertTrue(entered.wait(2))
            r.read_notifications(inquiry.replace(b'97]',b'99]'))
            self.assertTrue(r.pending.empty())
            release.set()
            self.assertEqual(r.pending.get(timeout=2),('bt-results',4294967299,[[123,'Office',0x10010c,False]],'ok'))
            discover.assert_called_once()

    def test_windows_scan_failure_has_no_private_diagnostics_or_stale_response(self):
        from studio.devices import DEFAULT_PHONE
        from studio.runner import Runner
        from studio.bt_windows import BluetoothUnavailableError
        r=Runner(DEFAULT_PHONE)
        r.bluetooth=True
        for error,reason in [(BluetoothUnavailableError,'unavailable'),(TimeoutError,'timeout'),(OSError,'error')]:
            with patch('studio.bt_windows.discover_devices',side_effect=error('private detail')):
                r.read_notifications(b'STUDIO ["bt-inquiry",123]\n')
                self.assertEqual(r.pending.get(timeout=2),('bt-results',123,[],reason))
        with patch('studio.bt_windows.discover_devices',return_value=[]):
            r._inquiry_token=7
            r.stopping=True
            r._discover()
            self.assertTrue(r.pending.empty())

    def test_driver_for_every_bundled_phone(self):
        from guest.bluetooth_eka2 import BOARDS
        from guest.bluetooth_808 import BOARD
        from guest.legacy_bluetooth import DCT4, OMAP
        from studio.devices import PHONES
        builtins={p.engine for p in PHONES if p.engine and not p.template}
        self.assertEqual(builtins, BOARDS | DCT4 | OMAP | {BOARD})
        self.assertEqual(len(builtins),16)

    def test_bluetooth_file_notices_are_scoped_to_the_session(self):
        from studio.devices import DEFAULT_PHONE
        from studio.runner import Runner
        r=Runner(DEFAULT_PHONE)
        accepted=b'STUDIO ["bt-file",["rx-0123456789abcdef00000000","file.txt",5]]\n'
        r.read_notifications(accepted)
        self.assertTrue(r.pending.empty())
        r.bluetooth=True
        r.read_notifications(accepted.replace(b'rx-',b'../'))
        r.read_notifications(accepted.replace(b',5]',b',17000000]'))
        self.assertTrue(r.pending.empty())
        r.read_notifications(accepted[:15])
        r.read_notifications(accepted[15:])
        self.assertEqual(r.pending.get_nowait()[0],'bt-receive')

    def test_windows_filename_never_becomes_a_path(self):
        from studio.bt_dialog import display_name
        self.assertEqual(display_name('note.txt'),'note.txt')
        self.assertEqual(display_name('CON.txt'),'Bluetooth file')
        self.assertNotIn('/',display_name('../temp/hello.txt'))
        self.assertNotIn(':',display_name(r'c:\x.txt:other'))
        self.assertNotIn('\\',display_name(r'c:\x.txt'))


class TestDeviceSearch(unittest.TestCase):
    def setUp(self):
        self.events,self.timers,self.notices=[],[],[]
        self.peer=hci.FakeDevice('02:11:22:33:44:55','Second phone')
        self.radio=Radio(address_for('test'),self.events.append,lambda t,f:self.timers.append((t,f)),
                         lambda visible:[self.peer],Mock(),Mock(),Mock())
        self.radio.notice=lambda event,value:self.notices.append((event,value))
        self.row=[0x123456789abc,'Café\x00',0x020c,False]
        self.addr=self.row[0].to_bytes(6,'little')

    def start(self,limit=0):
        self.radio.packet(command(0x401,b'\x33\x8b\x9e\x08'+bytes([limit])))
        self.assertEqual(self.notices[-1][0],'bt-inquiry')
        return self.notices[-1][1]

    def drain(self):
        while self.timers:
            self.timers.sort(key=lambda pair:pair[0])
            self.timers.pop(0)[1]()

    def results(self,kind=hci.EV_INQUIRY_RESULT):
        return [e[4:10] for e in self.events if e[1]==kind]

    def test_native_inquiry_merges_windows_and_virtual_results_then_resolves_name(self):
        token=self.start()
        self.radio.windows_results(token,[self.row,self.row,[],None,
            [0,'Invalid',0,False],[1,'Broken',-1,True],[1<<48,'Overflow',1,False],
            [int.from_bytes(PC.addr,'little'),'Duplicate',0,True],
            [int.from_bytes(self.radio.addr,'little'),'Self',0,True]])
        self.radio.windows_results(token,[self.row])
        self.drain()
        self.assertCountEqual(self.results(),[PC.addr,self.peer.addr,self.addr])
        self.assertEqual(self.notices,[('bt-inquiry',token)])
        self.assertEqual(sum(e[1]==hci.EV_INQUIRY_COMPLETE for e in self.events),1)
        self.radio.packet(command(0x419,self.addr+bytes(4)))
        self.drain()
        self.assertEqual(self.events[-1][3:].rstrip(b'\0'),b'\0'+self.addr+'Café'.encode())
        self.radio.packet(command(0x405,self.addr+bytes(7)))
        self.assertEqual(self.events[-1][3],hci.ST_PAGE_TIMEOUT)
        self.radio.send.assert_not_called()
        self.assertFalse(self.radio.links)
        self.assertIn('on the host',self.notices[-1][1])

    def test_limited_extended_search_and_multibyte_name(self):
        self.radio.inquiry_mode=2
        self.row[1]='界'*200
        self.row[3]=True
        self.radio.windows_results(self.start(limit=1),[self.row])
        self.drain()
        self.assertEqual(self.results(hci.EV_EXT_INQUIRY_RESULT),[self.addr])
        name=self.radio.physical[self.addr].name
        self.assertTrue(name and len(name.encode())<=230)
        self.assertIn(name.encode(),self.events[-2])
        self.radio.packet(command(0x405,self.addr+bytes(7)))
        self.assertIn('Already paired on the host',self.notices[-1][1])

    def test_stop_reset_and_retry_discard_late_results(self):
        first=self.start()
        self.radio.packet(command(0x402))
        self.assertEqual(self.notices,[('bt-inquiry',first)])
        second=self.start()
        self.radio.reset()
        third=self.start()
        self.radio.windows_results(first,[self.row])
        self.radio.windows_results(second,[self.row])
        self.radio.windows_results(third,[],'unavailable')
        self.drain()
        self.assertEqual(self.results(),[PC.addr,self.peer.addr])
        self.assertFalse(self.radio.physical)
        self.assertEqual(sum(e[1]==hci.EV_INQUIRY_COMPLETE for e in self.events),1)
        self.assertIn('adapter',self.notices[-1][1])

    def test_timeout_keeps_local_devices_and_new_search_can_recover(self):
        first=self.start()
        self.drain()
        self.assertIn('timed out',self.notices[-1][1])
        self.radio.windows_results(first,[self.row])
        self.assertEqual(self.results(),[PC.addr,self.peer.addr])
        self.radio.windows_results(self.start(),[self.row])
        self.drain()
        self.assertIn(self.addr,self.results())

    def test_slow_device_name_resolution_still_arrives_before_controller_timeout(self):
        token=self.start()
        self.timers.append((12,lambda:self.radio.windows_results(token,[self.row])))
        self.drain()
        self.assertIn(self.addr,self.results())
        self.assertEqual(sum(e[1]==hci.EV_INQUIRY_COMPLETE for e in self.events),1)


class TestController(unittest.TestCase):
    def test_h4_stream(self):
        buf = bytearray(b'\x01')
        self.assertEqual(list(read_h4(buf)),[])
        commands = command(0xc03)+acl(b'abc')+command(0x1009)
        buf.extend(commands[1:-1])
        self.assertEqual(list(read_h4(buf)),[command(0xc03),acl(b'abc')])
        buf.extend(commands[-1:])
        self.assertEqual(list(read_h4(buf)),[command(0x1009)])
        for data in (b'\xff',b'\x02\x00\x00\xff\xff'):
            with self.assertRaises(ValueError):
                list(read_h4(bytearray(data)))

    def test_native_scan_connect_send_close(self):
        events, air = [[],[]],deque()
        radios = []
        for i in range(2):
            def send(addr,packet,i=i):
                air.append((1-i,radios[i].addr,packet))
                return True
            radios.append(Radio(address_for(str(i)),events[i].append,Mock(),lambda visible:[],
                                send,Mock(),Mock()))
        def drain():
            while air:
                i,addr,data = air.popleft()
                radios[i].peer(addr,data)
        a,b = radios
        b.packet(command(0xc1a,b'\x03'))
        a.packet(command(0x0405,b.addr+bytes(7)))
        drain()
        self.assertEqual(events[1][-1][1],4)
        b.packet(command(0x0409,a.addr+b'\1'))
        drain()
        self.assertEqual(a.links,{b.addr:1})
        self.assertEqual(b.links,{a.addr:1})
        a.packet(acl(b'phone to phone'))
        drain()
        self.assertIn(acl(b'phone to phone'),events[1])
        b.packet(command(0x406,le(1)+b'\x13'))
        drain()
        self.assertFalse(a.links or b.links)

    def test_incoming_phone_must_accept_before_any_data(self):
        events = []
        timeouts = []
        opp = Mock(outgoing=None)
        a=Radio(address_for('phone'),events.append,lambda t,f:timeouts.append(f),Mock(),Mock(),opp,Mock())
        with self.assertRaises(ValueError):
            a.push('x',b'abc')
        a.packet(command(0xc1a,b'\x02'))
        a.push('x',b'abc')
        opp.push.assert_not_called()
        a.packet(command(0x40a,PC.addr+b'\x0f'))
        opp.push.assert_not_called()
        self.assertFalse(a.links)
        a.push('x',b'abc')
        timeouts[0]()
        self.assertIn(PC.addr,a.pending)
        a.packet(command(0x409,PC.addr+b'\0'))
        opp.push.assert_called_once_with('x',b'abc')

    def test_sdp_stays_open_until_rfcomm_is_connected(self):
        service=ObjectPush(self.fail,self.fail)
        requests=[]
        service.transmit=requests.append
        service.push('file.txt',b'hello')
        service.channel[72]=[1,64,7]
        service.sdp_answer(64,bytes.fromhex('00073505190003080900'))
        self.assertEqual(service.channel[72],[1,64,7])
        self.assertEqual(requests[-1][4],2)
        self.assertEqual(requests[-1][-4:],le(3,73))

    @unittest.skipUnless(hasattr(socket, 'AF_UNIX') and hasattr(__import__('os'),'getuid'),'Linux VM')
    def test_local_socket_discovery_and_cleanup(self):
        with tempfile.TemporaryDirectory() as root:
            a = Controller('sone',Mock(),StringIO(),Path(root))
            b = Controller('stwo',Mock(),StringIO(),Path(root))
            try:
                self.assertEqual(list(a.peers(True)),[])
                b.process(command(0xc13,b'Phone'))
                b.process(command(0xc1a,b'\3'))
                self.assertEqual([d.name for d in a.peers(True)],['Phone'])
                b.process(command(0xc1a,b'\2'))
                self.assertEqual(list(a.peers(True)),[])
                with socket.create_connection(('127.0.0.1',a.port),timeout=2) as s:
                    s.sendall(command(0x1009))
                    self.assertEqual(s.recv(13,socket.MSG_WAITALL),hci.cmd_complete(0x1009,b'\0'+a.address))
                    # QEMU holds the socket open while the controller stops.
                    a.close()
                    self.assertEqual(s.recv(1),b'')
            finally:
                if not a.loop.is_closed():
                    a.close()
                b.close()
            self.assertEqual(list(Path(root).iterdir()),[])
