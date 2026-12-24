"""Virtual SIM wiring, packet boundaries and offline profile preservation."""
import json
from pathlib import Path
import socket
import struct
import sys
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

from guest import studio_net
from studio import internet
from studio.devices import PHONES
from studio.runner import Runner


def packet(dest='93.184.216.34', port=80, source='10.0.2.15'):
    return (bytes(12) + bytes.fromhex('0800 4500 001c 0000 0000 4011 0000')
            + socket.inet_aton(source) + socket.inet_aton(dest) + struct.pack('!HHHH', 55100, port, 8, 0))


def wire(frame):
    return struct.pack('!I',len(frame)) + frame


class ModemTests(TestCase):
    def test_only_public_ipv4_and_virtual_dns(self):
        self.assertTrue(internet.allowed(packet()))
        self.assertTrue(internet.allowed(packet('10.0.2.3', 53)))
        for ip in ('127.0.0.1', '169.254.169.254', '10.0.2.2', '10.0.2.3', '192.168.1.1',
                   '172.20.1.1', '100.64.0.1', '224.0.0.1', '255.255.255.255', '0.0.0.0'):
            self.assertFalse(internet.allowed(packet(ip)), ip)
        self.assertFalse(internet.allowed(packet(source='10.0.2.16')))
        self.assertFalse(internet.allowed(packet()[:-1]))
        dns = bytearray(packet('10.0.2.3',53))
        dns[20] = 32
        self.assertFalse(internet.allowed(dns))
        self.assertFalse(internet.allowed(b''))

    def test_arp_reply_to_virtual_gateway_only(self):
        arp = (bytes(12) + bytes.fromhex('0806 0001080006040002') + bytes(6)
               + socket.inet_aton('10.0.2.15') + bytes(6) + socket.inet_aton('10.0.2.2'))
        self.assertTrue(internet.allowed(arp))
        self.assertFalse(internet.allowed(arp[:-1]+b'\x01'))

    def test_buffer_split_and_coalesced_messages(self):
        frame = wire(packet())
        chunks = frame + wire(packet('127.0.0.1')) + frame
        sock = Mock()
        sock.recv.side_effect = [chunks[:2], chunks[2:12], chunks[12:], b'']
        self.assertEqual(list(internet.packets(sock)), [frame, frame])
        sock.recv.side_effect = [struct.pack('!I', 2049)]
        with self.assertRaises(ValueError):
            next(internet.packets(sock))

    def test_fragmented_traffic_counts_link_bytes_and_expires_rates(self):
        with patch.object(internet.threading, 'Thread'):
            link = internet.Internet(Mock(), 42908, Mock())
            other = internet.Internet(Mock(), 42909, Mock())
        self.addCleanup(link.close)
        self.addCleanup(other.close)
        self.assertFalse(link.stats()['connected'])
        link.ready.set()
        frame = packet()
        data = wire(frame)
        channel = Mock()
        receiver = internet._Receiver(channel, link.traffic)
        with patch.object(internet.time, 'monotonic', return_value=30) as clock:
            channel.recv.side_effect = [data[:4], data[4:], b'']
            self.assertEqual(list(internet.packets(channel, traffic=link.traffic)), [data])
            receiver.sendall(data[:2])
            self.assertEqual(link.stats()['rx_bytes'], 0)
            receiver.sendall(data[2:] + data)
            self.assertEqual(b''.join(c.args[0] for c in channel.sendall.call_args_list), data*2)
            self.assertEqual(link.stats(), dict(rx_bytes=2*len(frame), tx_bytes=len(frame),
                             rx_bps=2*len(frame), tx_bps=len(frame), connected=True, connections=0))
            self.assertEqual(other.stats()['tx_bytes'], 0)
            clock.return_value += 1
            self.assertEqual(link.stats()['rx_bps'], 0)
            self.assertEqual(link.stats()['tx_bps'], 0)
            self.assertEqual(link.stats()['rx_bytes'], 2*len(frame))
        link.close()
        self.assertFalse(link.stats()['connected'])

    def test_tcp_activity_uses_both_directions_and_never_exposes_endpoints(self):
        def tcp(incoming, flags):
            local = socket.inet_aton('10.0.2.15')
            remote = socket.inet_aton('93.184.216.34')
            ip = bytes(12) + bytes.fromhex('0800 4500 0028 0000 0000 4006 0000')
            pair = remote + local + struct.pack('!HH', 80, 55100) if incoming else (
                local + remote + struct.pack('!HH', 55100, 80))
            return ip + pair + bytes(8) + bytes((0x50, flags)) + bytes(6)

        traffic = internet._Traffic()
        with patch.object(internet.time, 'monotonic', return_value=20) as clock:
            traffic.record(tcp(False, 2), False)
            self.assertEqual(traffic.stats(True)['connections'], 0)
            traffic.record(tcp(True, 0x12), True)
            traffic.record(tcp(True, 0x12), True)
            self.assertEqual(traffic.stats(True)['connections'], 1)
            self.assertTrue(all(isinstance(n, int) for n in traffic.stats(True).values()))
            traffic.record(tcp(False, 0x11), False)
            self.assertEqual(traffic.stats(True)['connections'], 0)
            traffic.record(tcp(True, 0x12), True)
            self.assertEqual(traffic.stats(False)['connections'], 0)
            clock.return_value += 301
            self.assertEqual(traffic.stats(True)['connections'], 0)

    def test_network_event_requires_opt_in_and_only_creates_one_gateway(self):
        phone = next(p for p in PHONES if p.code == 'RM-320')
        ssh = Mock()
        with patch('studio.internet.Internet') as gateway:
            r = Runner(phone)
            event = b'STUDIO ["network", 42908]\n'
            r.read_notifications(event, ssh)
            r.online = True
            r.read_notifications(b'STUDIO ["network", 22]\n', ssh)
            gateway.assert_not_called()
            r.read_notifications(event[:11], ssh)
            r.read_notifications(event[11:] + event, ssh)
            gateway.assert_called_once()
            self.assertEqual(gateway.call_args.args[:2], (ssh, 42908))
            with patch.object(r, 'stream', side_effect=OSError):
                with self.assertRaises(OSError):
                    r.job(ssh)
            gateway.return_value.close.assert_called_once()
            self.assertIsNone(r.gateway)

    def test_recover_after_a_power_cut_but_never_overwrite_later_edits(self):
        from hashlib import sha256
        with tempfile.TemporaryDirectory() as folder:
            side = Path(folder)
            tmp = side / '.sim-reboot'
            tmp.mkdir()
            ini = side / 'instance.toml'
            (tmp / 'offline.toml').write_bytes(b'original')
            (tmp / 'active.sha256').write_bytes(sha256(b'staged').digest())
            ini.write_bytes(b'edited')
            studio_net.restore_profile(side)
            self.assertEqual(ini.read_bytes(), b'edited')
            ini.write_bytes(b'staged')
            studio_net.restore_profile(side)
            self.assertEqual(ini.read_bytes(), b'original')

    def test_temporary_settings_rollback_on_success_and_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            ini = Path(folder) / 'instance.toml'
            original = b'# Original settings\n'
            ini.write_bytes(original)
            p = dict(_dir=folder, name='stest', overrides=dict(board=dict(ram_mb=320)))
            inst = Mock()
            inst.valid_name.side_effect = lambda name:name
            inst.device_id.return_value = 'board'
            inst.running.return_value = False
            inst.profile.return_value = {}
            inst.read.side_effect = lambda name: p if name=='stest' else json.loads((Path(name)/ini.name).read_text())
            inst.write.side_effect = lambda doc:(Path(doc['_dir'])/ini.name).write_text(json.dumps(doc))
            with patch.dict(sys.modules, instance=inst), patch.object(studio_net,'_listening',return_value=True):
                with studio_net.virtual_sim('stest','board') as port:
                    active = json.loads(ini.read_text())['overrides']
                    self.assertEqual(active['board']['ram_mb'],320)
                    self.assertEqual(active['sim']['data'], f'socket,listen=127.0.0.1:{port}')
                self.assertEqual(ini.read_bytes(),original)
                with self.assertRaisesRegex(RuntimeError,'startup'):
                    with studio_net.virtual_sim('stest','board'):
                        raise RuntimeError('startup')
                self.assertEqual(ini.read_bytes(),original)
                self.assertNotIn('sim',p['overrides'])
                inst.running.return_value = True
                with self.assertRaises(ValueError):
                    with studio_net.virtual_sim('stest','board'):
                        self.fail('Changed a running phone.')
                self.assertEqual(ini.read_bytes(),original)
