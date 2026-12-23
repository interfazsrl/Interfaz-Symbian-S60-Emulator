"""Local Classic Bluetooth radio. One controller per running phone, in the engine VM."""
import asyncio
import re
import secrets
from pathlib import Path
import socket
import struct
import threading
import zlib

try:
    from tools.hostbridge.services import _btfake as hci
except ImportError:  # Tests from the Windows source checkout.
    from vendor.qembian.tools.hostbridge.services import _btfake as hci

PC = hci.FakeDevice('02:49:46:5a:00:01', 'Interfaz PC', 0x10010c, -29)
ACL_SIZE = 339
U16 = struct.Struct('<H')
VERSION = struct.pack('<BHBHH', 1, 0, 1, 1, 0)
FEATURES = bytes.fromhex('37 00 04 00 00 00 00 00')


def address_for(instance):
    return struct.pack('<I', zlib.crc32(instance.encode('ascii'))) + b'\x49\x02'


def read_h4(buf):
    """Drain complete commands and data. A TCP read can split any header."""
    while buf:
        header = {1: 4, 2: 5, 3: 4}.get(buf[0])
        if not header:
            raise ValueError('Invalid H4 type')
        if len(buf) < header:
            return
        size = U16.unpack_from(buf, 3)[0] if buf[0] == 2 else buf[3]
        if size > 4096:
            raise ValueError('Oversized Bluetooth packet')
        if len(buf) < header + size:
            return
        yield bytes(buf[:header+size])
        del buf[:header+size]


class Radio(hci.FakeController):
    """Extend the upstream HCI command set with real local ACL links."""
    def __init__(self, address, emit, later, peers, send, service, trace):
        self.peers, self.send, self.service, self.trace = peers, send, service, trace
        self.links, self.pending = {}, set()
        self.deadlines = {}
        self.notice = None
        self.offer = None
        self.acl_limit = ACL_SIZE
        self.token = 0
        super().__init__(emit, later, hci.addr_str(address), devices=[PC], log=trace)

    def reset(self):
        for addr in list(self.links):
            self.drop(addr)
        self.pending.clear()
        self.deadlines.clear()
        self.offer = None
        self.acl_limit = ACL_SIZE
        self.token += 1
        super().reset()
        self.inquiry_token = self.token << 32
        self.search = None
        self.physical = {}
        self.windows_paired = set()
        self.devices = [PC]
        self.name = b'Interfaz phone'.ljust(248, b'\0')

    def inquire(self, op, params):
        if len(params) < 5:
            self.emit(hci.cmd_status(op, hci.ST_INVALID_PARAMS))
            return
        self.inquiry_token += 1
        token = self.inquiry_token
        self.emit(hci.cmd_status(op))
        local = [PC, *self.peers(True)]
        limit = params[4]
        self.search = (local, limit)
        # A capped search must leave room for nearby devices. Otherwise
        # report the virtual endpoints while the real radio is scanning.
        if not limit:
            self.announce(token, local)
        self.notice('bt-inquiry', token)
        self.later(15, lambda: self.windows_results(token, [], 'timeout'))

    def announce(self, token, devices):
        for i, device in enumerate(devices):
            self.later(.08 * (i + 1), lambda d=device: token == self.inquiry_token
                       and self.emit(self.inquiry_result(d)))

    def windows_results(self, token, rows, reason='ok'):
        if not self.search or token != self.inquiry_token:
            return
        local, limit = self.search
        self.search = None
        physical = {}
        self.windows_paired.clear()
        reserved = {self.addr, PC.addr, *(d.addr for d in local), *self.links}
        if reason == 'ok' and isinstance(rows, list):
            for row in rows[:32]:
                if not isinstance(row, (tuple, list)) or len(row) != 4:
                    continue
                address, name, cod, paired = row
                if (type(address) is not int or not 0 < address < 0xffffffffffff
                        or type(cod) is not int or not 0 <= cod <= 0xffffff
                        or not isinstance(name, str) or type(paired) is not bool):
                    continue
                addr = address.to_bytes(6, 'little')
                if addr in reserved or addr in physical:
                    continue
                name = ''.join(c for c in name if c.isprintable()).strip()
                name = name.encode('utf-8', 'ignore')[:230].decode('utf-8', 'ignore')
                label = hci.addr_str(addr)
                physical[addr] = hci.FakeDevice(label, name or label, cod)
                if paired:
                    self.windows_paired.add(addr)
        self.physical = physical
        self.devices = [*local, *physical.values()]
        found = list(physical.values())
        self.announce(token, (found + local)[:limit] if limit else found)
        # Symbian shows the results. Only host errors need a separate message.
        if reason != 'ok':
            message = {'unavailable': 'Check the host Bluetooth adapter.',
                       'timeout': 'Host Bluetooth search timed out.'}
            self.notice('bt-message', message.get(reason, 'Host Bluetooth search failed.'))
        self.later(.3 + .08 * len(self.devices), lambda: self._inquiry_done(token))

    def complete(self, addr, status=0):
        self.pending.discard(addr)
        self.deadlines.pop(addr, None)
        handle = 0
        if not status:
            if addr not in self.links:
                self.links[addr] = next(i for i in range(1, 64) if i not in self.links.values())
            handle = self.links[addr]
        self.emit(hci.event(3, struct.pack('<BH', status, handle) + addr + b'\x01\x00'))
        if addr == PC.addr and self.offer:
            offer,self.offer = self.offer,None
            if status:
                self.service.report('The phone did not accept the Bluetooth connection.')
            else:
                self.service.push(*offer)

    def push(self, name, data):
        if self.offer or self.service.outgoing:
            raise ValueError('A Bluetooth transfer is already in progress.')
        if PC.addr in self.links:
            self.service.push(name,data)
        elif self.scan & 2:
            self.offer = (name,data)
            self.wait_for(PC.addr,15)
            self.emit(hci.event(4, PC.addr+struct.pack('<I',PC.cod)[:3]+b'\x01'))
        else:
            raise ValueError('Turn on Bluetooth in Symbian first.')

    def drop(self, addr, local=True):
        self.pending.discard(addr)
        self.deadlines.pop(addr,None)
        handle = self.links.pop(addr, None)
        if addr == PC.addr:
            self.service.close()
        elif local:
            self.send(addr, b'D')
        if handle:
            self.emit(hci.event(5, struct.pack('<BHB', 0, handle, 0x16 if local else 0x13)))

    def wait_for(self, addr, seconds=12):
        # A previous attempt at this address can expire during a retry.
        ticket = self.deadlines[addr] = object()
        self.pending.add(addr)
        def expire():
            if self.deadlines.get(addr) is ticket and addr in self.pending:
                self.complete(addr, 4)
        self.later(seconds,expire)

    def peer(self, addr, payload):
        if payload == b'C' and self.scan & 2 and len(self.links) < 8:
            if addr in self.links:
                self.send(addr, b'Y')
                return
            self.wait_for(addr)
            dev = next((d for d in self.peers(False) if d.addr == addr), None)
            cod = dev.cod if dev else 0x020c
            self.emit(hci.event(4, addr+struct.pack('<I', cod)[:3]+b'\x01'))
        elif payload in (b'Y', b'N') and addr in self.pending:
            self.complete(addr, 0 if payload == b'Y' else 0x0f)
        elif payload == b'D':
            self.drop(addr, False)
        elif payload.startswith(b'A') and len(payload) >= 3 and addr in self.links:
            self.data(addr, payload[2:], payload[1] & 3)

    def data(self, addr, payload, pb=2):
        if addr not in self.links:
            return
        for pos in range(0, len(payload), self.acl_limit):
            part = payload[pos:pos+self.acl_limit]
            word = self.links[addr] | ((1 if pos else pb) << 12)
            self.emit(b'\x02' + struct.pack('<HH', word, len(part)) + part)

    def packet(self, pkt):
        if not pkt:
            return
        if pkt[0] == 2 and len(pkt) >= 5:
            word, n = struct.unpack_from('<HH', pkt, 1)
            handle, pb = word & 4095, (word >> 12) & 3
            addr = next((a for a, v in self.links.items() if v == handle), None)
            if n != len(pkt)-5 or addr is None:
                return
            self.emit(hci.event(0x13, struct.pack('<BHH', 1, handle, 1)))
            if addr == PC.addr:
                self.service.fragment(pb, bytes(pkt[5:]))
            elif not self.send(addr, bytes([65, pb]) + pkt[5:]):
                self.drop(addr, False)
        elif pkt[0] == 1 and len(pkt) >= 4 and len(pkt) == pkt[3]+4:
            super().packet(pkt)

    def command(self, op, p):
        if op in (0x0401,0x0405,0x0406,0x0409,0x040a,0x0c1a,0x1009):
            self.trace('HCI %04x' % op)
        if op == 0x1005:
            self.ok(op, struct.pack('<HBHH', ACL_SIZE, 64, 4, 0))
        elif op == 0x1001:
            self.ok(op, VERSION)
        elif op == 0x1003:
            self.ok(op, FEATURES)
        elif op == 0x1004:
            self.ok(op, b'\0\0'+FEATURES)
        elif op == 0x0c33 and len(p) >= 7:
            self.acl_limit = max(27,min(ACL_SIZE, U16.unpack_from(p)[0] or ACL_SIZE))
            self.ok(op)
        elif op == 0x0c35:  # Host Number Of Completed Packets has no response.
            return
        elif op >> 10 == 0x3f:
            self.ok(op)
        elif op == 0x0401 and self.notice:
            self.inquire(op, p)
        elif op == 0x0402:
            self.search = None
            super().command(op, p)
        elif op in (0x0401, 0x0419):
            self.devices = [PC, *self.peers(op == 0x0401), *self.physical.values()]
            super().command(op, p)
        elif op == 0x0405 and len(p) >= 6:
            addr = p[:6]
            self.emit(hci.cmd_status(op))
            if addr in self.links or addr in self.pending:
                self.complete(addr, 0x0b)
            elif addr == PC.addr:
                self.complete(addr)
            elif addr in self.physical:
                hint = ('Already paired on the host.' if addr in self.windows_paired
                        else 'Pair this device on the host.')
                self.notice('bt-message', hint)
                self.complete(addr, hci.ST_PAGE_TIMEOUT)
            elif len(self.links) >= 8 or not self.send(addr, b'C'):
                self.complete(addr, 4)
            else:
                self.wait_for(addr)
        elif op in (0x0409, 0x040a) and p[:6] in self.pending:
            self.emit(hci.cmd_status(op))
            ok = p[:6] == PC.addr or self.send(p[:6], b'Y' if op == 0x409 else b'N')
            self.complete(p[:6], 0 if ok and op == 0x409 else 0x0f)
        elif op == 0x0408 and p[:6] in self.pending:
            self.ok(op, p[:6])
            self.pending.remove(p[:6])
            self.deadlines.pop(p[:6],None)
            self.send(p[:6], b'D')
        elif op in (0x406, 0x40f, 0x411, 0x413, 0x41b, 0x41c, 0x41d, 0x41f, 0x807,
                    0x809, 0x80c, 0x80d, 0xc36, 0xc37, 0x1403, 0x1405) and len(p) >= 2:
            handle = U16.unpack_from(p)[0] & 4095
            addr = next((a for a, v in self.links.items() if v == handle), None)
            self.link_command(op, addr, U16.pack(handle))
        elif op == 0x080b and len(p) == 7:
            self.emit(hci.cmd_status(op))
            self.emit(hci.event(0x12, b'\0'+p))
        else:
            super().command(op, p)

    def link_command(self, op, addr, handle):
        query = {0x809:b'\0', 0x80c:b'\0\0', 0x80d:b'', 0xc36:b'\x00\x7d', 0xc37:b'',
                 0x1403:b'\xff', 0x1405:b'\xd8'}
        if op in query:
            status = b'\0' if addr else b'\x02'
            self.emit(hci.cmd_complete(op, status+handle+query[op]))
            return
        # The local link carries plain ACL data only. Do not claim that it
        # supports authentication, encryption or synchronous voice channels.
        if not addr or op in (0x411, 0x413):
            self.emit(hci.cmd_status(op, 0x11 if addr else 2))
            return
        self.emit(hci.cmd_status(op))
        if op == 0x406:
            self.drop(addr)
            return
        event, data = {0x40f:(0x1d,b'\x18\x00'), 0x41b:(11,FEATURES), 0x41c:(0x23,b'\0\0'+FEATURES),
                       0x41d:(12,VERSION[3:]), 0x41f:(0x1c,b'\x00\x00'), 0x807:(0x14,b'\0\0\0')}[op]
        self.emit(hci.event(event, b'\0'+handle+data))


class Controller:
    """H4 stream on VM loopback, or a direct mailbox callback for EKA2."""
    def __init__(self, instance, service, log, root=Path('build/studio-bt'), notify=None):
        self.address = address_for(instance)
        self.root = Path(root).resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.log = log
        self.notify = notify
        self.receive = None
        self.writer = None
        self.path = self.root / self.address.hex()
        self.exchange = self.root / (instance+'-files')
        if self.exchange.is_symlink():
            raise ValueError('Invalid Bluetooth folder.')
        self.exchange.mkdir(mode=0o700,exist_ok=True)
        self.bus = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.bus.setblocking(False)
        try:
            self.bus.bind(str(self.path))
        except OSError:
            # Recover a socket left by an interrupted session. Never displace
            # another live phone or a non-socket file.
            try:
                self.bus.sendto(b'?', str(self.path))
            except ConnectionRefusedError:
                if not self.path.is_socket() or self.path.is_symlink():
                    raise
                self.path.unlink()
                self.bus.bind(str(self.path))
            else:
                self.bus.close()
                raise RuntimeError('This Bluetooth profile is already active.')
        self.loop = asyncio.new_event_loop()
        self.radio = Radio(self.address, self.emit, self.loop.call_later, self.peers, self.send, service, self.trace)
        self.radio.notice = notify
        service.transmit = lambda b:self.radio.data(PC.addr, b)
        self.service = service
        self.transfer_deadline = None
        self.loop.add_reader(self.bus.fileno(), self.incoming)
        self.server = self.loop.run_until_complete(asyncio.start_server(self.client, '127.0.0.1', 0))
        self.port = self.server.sockets[0].getsockname()[1]
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()

    def trace(self, msg):
        print('Bluetooth:', msg, file=self.log, flush=True)

    def received(self, name, data):
        if len(list(self.exchange.glob('rx-*'))) >= 4:
            raise ValueError('Bluetooth inbox is full.')
        token = 'rx-'+secrets.token_hex(12)
        with (self.exchange/token).open('xb') as f:
            f.write(data)
        self.notify('bt-file',[token,name[:240],len(data)])

    def stage(self, token, filename):
        if not re.fullmatch('tx-[a-f0-9]{24}',token):
            return
        path = self.exchange / token
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size>16*1024*1024:
                raise ValueError('Bluetooth file is missing or too large.')
            data = path.read_bytes()
            self.loop.call_soon_threadsafe(self.push,filename,data)
        except (OSError,ValueError) as exc:
            self.service.report(str(exc))
        finally:
            path.unlink(missing_ok=True)

    def push(self, filename, data):
        try:
            self.radio.push(filename,data)
            self.watch_transfer()
        except ValueError as exc:
            self.service.report(str(exc))

    def watch_transfer(self):
        if self.transfer_deadline:
            self.transfer_deadline.cancel()
        self.transfer_deadline = self.loop.call_later(75,self.timeout)

    def timeout(self):
        self.transfer_deadline = None
        if self.service.outgoing:
            if not self.service.finishing:
                self.service.abort('Bluetooth transfer timed out. Check the phone and try again.')
            self.radio.drop(PC.addr)

    def peers(self, visible):
        for item in self.root.glob('*.info'):
            if item.stem == self.address.hex() or item.is_symlink():
                continue
            try:
                path = item.with_suffix('')
                if not path.is_socket():
                    continue
                addr = bytes.fromhex(item.stem)
                if len(addr) != 6 or not self.send(addr, b'?'):
                    continue
                info = item.read_bytes()
                if info and (not visible or info[0] & 1):
                    yield hci.FakeDevice(hci.addr_str(addr), info[4:].decode('utf-8','replace') or 'Symbian',
                                         int.from_bytes(info[1:4], 'little') or 0x020c)
            except (ValueError, OSError):
                continue

    def send(self, addr, payload):
        try:
            return self.bus.sendto(payload, str(self.root / addr.hex())) == len(payload)
        except OSError:
            return False

    def incoming(self):
        try:
            data, origin = self.bus.recvfrom(4100)
            if origin and Path(origin).parent == self.root and len(Path(origin).name) == 12:
                self.radio.peer(bytes.fromhex(Path(origin).name), data)
        except (ValueError,OSError) as exc:
            self.trace(str(exc))

    def emit(self, packet):
        if self.writer:
            self.writer.write(packet)
        elif self.receive:
            self.receive(packet)

    def process(self, pkt):
        try:
            self.radio.packet(pkt)
            if self.transfer_deadline and self.service.outgoing and pkt[:1]==b'\x02':
                self.watch_transfer()
            if len(pkt) >= 4 and pkt[0] == 1 and U16.unpack_from(pkt,1)[0] in (0xc03,0xc13,0xc1a,0xc24):
                info = self.path.with_suffix('.info')
                if self.notify:
                    self.notify('bt-state',self.radio.scan)
                if self.radio.scan:
                    tmp = self.path.with_suffix('.new')
                    tmp.write_bytes(bytes([self.radio.scan])+self.radio.cod.to_bytes(3,'little')+
                                    self.radio.name.split(b'\0')[0])
                    tmp.replace(info)
                else:
                    info.unlink(missing_ok=True)
        except (ValueError, IndexError, OSError, struct.error) as exc:
            self.trace('Invalid packet: '+str(exc))

    def packet(self, pkt):
        if not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.process, bytes(pkt))

    async def client(self, reader, writer):
        if self.writer:
            writer.close()
            return
        self.writer = writer
        self.trace('H4 connected')
        buf = bytearray()
        try:
            while chunk := await reader.read(4096):
                buf.extend(chunk)
                for data in read_h4(buf):
                    self.process(data)
                await writer.drain()
        except (ValueError, OSError) as exc:
            self.trace(str(exc))
        finally:
            self.writer = None
            self.radio.reset()
            if self.notify:
                self.notify('bt-state',0)
            self.path.with_suffix('.info').unlink(missing_ok=True)
            writer.close()
            self.trace('H4 disconnected')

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
        self.path.with_suffix('.info').unlink(missing_ok=True)
        for path in self.exchange.iterdir():
            if re.fullmatch('[rt]x-[a-f0-9]{24}',path.name):
                path.unlink(missing_ok=True)
        if not any(self.exchange.iterdir()):
            self.exchange.rmdir()


def create(instance, notify, log):
    from bt_object_push import ObjectPush
    service = ObjectPush(lambda n,d: bt.received(n,d),lambda msg: notify('bt-message',msg),
                         lambda s: bt.trace(s),lambda t,fn:bt.loop.call_later(t,fn))
    bt = Controller(instance, service, log, notify=notify)
    return bt
