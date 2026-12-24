"""Provide a phone-only user network while the build appliance remains offline."""
from collections import deque
from contextlib import contextmanager
from ipaddress import IPv4Address
import logging
import socket
import struct
import subprocess as sp
import threading
import time

import machine

_PHONE = socket.inet_aton('10.0.2.15')
_DNS = socket.inet_aton('10.0.2.3')
_GATEWAY = socket.inet_aton('10.0.2.2')


def allowed(frame):
    """Only let the emulated modem reach the public Internet and the virtual DNS server."""
    if frame[12:14] == b'\x08\x06':
        return (len(frame) >= 42 and frame[14:22] == bytes.fromhex('0001080006040002')
                and frame[28:32] == _PHONE and frame[38:42] == _GATEWAY)
    if (len(frame) < 34 or frame[12:14] != b'\x08\x00' or frame[14] != 0x45
            or not 20 <= int.from_bytes(frame[16:18], 'big') <= len(frame) - 14
            or frame[26:30] != _PHONE):
        return False
    dest = IPv4Address(bytes(frame[30:34]))
    if dest.packed == _DNS:
        return (int.from_bytes(frame[16:18], 'big') >= 28 and frame[23] in (6,17) and frame[36:38] == b'\0\x35'
                and not (int.from_bytes(frame[20:22], 'big') & 0x3fff))
    return dest.is_global and not dest.is_multicast and not dest.is_reserved


@contextmanager
def gateway():
    """Only QEMU's user networking runs here. No VM, drives or port forwards."""
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0))
        listener.listen(1)
        listener.settimeout(6)
        port = listener.getsockname()[1]
        args = [str(machine.Q/'qemu-system-x86_64.exe'), '-machine','none','-nodefaults',
                '-display','none','-monitor','none',
                '-netdev','user,id=public,ipv6=off',
                '-netdev',f'stream,id=phone,addr.type=inet,addr.host=127.0.0.1,addr.port={port},server=off',
                '-netdev','hubport,id=net,hubid=0,netdev=public',
                '-netdev','hubport,id=sim,hubid=0,netdev=phone']
        proc = sp.Popen(args,stdin=sp.DEVNULL,stderr=sp.DEVNULL,stdout=sp.DEVNULL,
                        creationflags=getattr(sp,'CREATE_NO_WINDOW',0))
        try:
            conn,_ = listener.accept()
            listener.close()
            with conn:
                conn.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                yield conn
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=5)


def _frames(data, limit=2048):
    """Consume complete Ethernet frames from a possibly fragmented QEMU stream."""
    while len(data) >= 4:
        n, = struct.unpack_from('!I',data)
        if not 14 <= n <= limit:
            raise ValueError('Unexpected packet size.')
        if len(data) < n+4:
            break
        frame = bytes(data[4:4+n])
        del data[:4+n]
        yield frame


def packets(stream, wap=None, traffic=None):
    data = bytearray()
    while chunk := stream.recv(65536):
        data.extend(chunk)
        for frame in _frames(data):
            if traffic:
                traffic.record(frame, incoming=False)
            if allowed(frame):
                yield struct.pack('!I',len(frame))+frame
            elif wap:
                wap.offer(frame)


class _Traffic:
    """Session counters at the virtual SIM, excluding QEMU framing and SSH."""
    def __init__(self):
        self.lock = threading.Lock()
        self.rx = self.tx = 0
        self.recent = deque(maxlen=10)
        self.flows = {}
        self.details = None

    def inspect(self, enabled):
        """Only collect endpoint metadata while the phone inspector is open."""
        with self.lock:
            self.details = {} if enabled else None

    def endpoints(self):
        with self.lock:
            return [(*key, *row) for key, row in (self.details or {}).items()]

    def _inspect(self, frame, incoming, now):
        if (len(frame) < 34 or frame[12:14] != b'\x08\x00' or frame[14] >> 4 != 4
                or int.from_bytes(frame[20:22], 'big') & 0x1fff):
            return
        start = 14 + (frame[14] & 15) * 4
        protocol = {1:'ICMP', 6:'TCP', 17:'UDP'}.get(frame[23])
        minimum = start + (20 if protocol == 'TCP' else 8)
        if not protocol or start < 34 or len(frame) < minimum:
            return
        endpoints = []
        for offset, port in ((26,start), (30,start+2)):
            ip = '.'.join(map(str, frame[offset:offset+4]))
            if protocol != 'ICMP':
                ip += ':' + str(int.from_bytes(frame[port:port+2], 'big'))
            endpoints.append(ip)
        if incoming:
            endpoints.reverse()
        key = (protocol, *endpoints)
        if key not in self.details and len(self.details) >= 512:
            del self.details[next(iter(self.details))]
        row = self.details.pop(key, [0, 0, 0, now, ''])
        row[0 if incoming else 1] += len(frame)
        row[2] += 1
        row[3] = now
        if protocol == 'TCP':
            flags = frame[start+13]
            row[4] = ('Reset' if flags & 4 else 'Closing' if flags & 1 else 'Opening'
                      if flags & 2 and not flags & 16 else 'Active' if row[4] != 'Closing' else 'Closing')
        self.details[key] = row

    def record(self, frame, incoming):
        with self.lock:
            now = time.monotonic()
            if self.details is not None:
                self._inspect(frame, incoming, now)
            tick = int(now * 10)
            if not self.recent or self.recent[-1][0] != tick:
                self.recent.append([tick, 0, 0])
            if incoming:
                self.rx += len(frame)
                self.recent[-1][1] += len(frame)
            else:
                self.tx += len(frame)
                self.recent[-1][2] += len(frame)
            # Track TCP handshakes and closes without storing endpoint details.
            if (len(frame) < 54 or frame[12:15] != b'\x08\x00E' or frame[23] != 6
                    or int.from_bytes(frame[20:22], 'big') & 0x1fff):
                return
            remote = frame[26:30] + frame[34:36] if incoming else frame[30:34] + frame[36:38]
            local = frame[36:38] if incoming else frame[34:36]
            key = hash(remote + local)
            flags = frame[47]
            if flags & 0x05:  # FIN or RST
                self.flows.pop(key, None)
            elif key in self.flows or incoming and flags & 0x12 == 0x12:  # SYN + ACK
                if key not in self.flows and len(self.flows) >= 512:
                    self.flows.pop(min(self.flows, key=self.flows.get))
                self.flows[key] = now

    def stats(self, connected):
        with self.lock:
            now = time.monotonic()
            tick = int(now * 10)
            while self.recent and tick - self.recent[0][0] >= 10:
                self.recent.popleft()
            return dict(rx_bytes=self.rx, tx_bytes=self.tx, connected=connected,
                        rx_bps=sum(r for _, r, _ in self.recent) if connected else 0,
                        tx_bps=sum(t for _, _, t in self.recent) if connected else 0,
                        connections=sum(now - t < 300 for t in self.flows.values()) if connected else 0)


class _Receiver:
    """Count complete frames sent to the phone, including local WAP replies."""
    def __init__(self, channel, traffic):
        self.channel = channel
        self.traffic = traffic
        self.pending = bytearray()

    def sendall(self, data):
        self.channel.sendall(data)
        self.pending.extend(data)
        # The host may coalesce incoming packets beyond the phone's MTU.
        for frame in _frames(self.pending, limit=65535+14):
            self.traffic.record(frame, incoming=True)


class Internet:
    """One local channel per virtual phone, released as soon as the session ends."""
    def __init__(self,ssh,link,message,*,wap=False):
        if type(link) is not int or not 32768 <= link <= 65535:
            raise ValueError('Invalid modem channel.')
        self.done = threading.Event()
        self.ready = threading.Event()
        self.traffic = _Traffic()
        self.wap = None
        if wap:
            from .wap import Wap
            self.wap = Wap(self.done)
        self.thread = threading.Thread(target=self._run, args=(ssh,link,message), daemon=True)
        self.thread.start()

    def stats(self):
        return self.traffic.stats(self.ready.is_set() and not self.done.is_set())

    def _run(self,ssh,link,message):
        try:
            with gateway() as network, ssh.get_transport().open_channel(
                    'direct-tcpip', ('127.0.0.1',link), ('127.0.0.1',0),timeout=6) as channel:
                def transmit():
                    try:
                        for frame in packets(channel,self.wap,self.traffic):
                            network.sendall(frame)
                    except (OSError, EOFError, ValueError):
                        logging.debug('Phone link closed.', exc_info=True)
                    finally:
                        channel.close()

                receiver = _Receiver(channel, self.traffic)
                self.ready.set()
                sender = threading.Thread(target=transmit,daemon=True)
                sender.start()
                network.settimeout(.25)
                if self.wap:
                    message('Virtual SIM ready. In Services, use a GPRS access point with gateway 10.0.2.2.')
                seen = bool(self.wap)
                while not self.done.is_set() and not channel.closed:
                    if self.wap and not receiver.pending:
                        self.wap.flush(receiver)
                    try:
                        packet = network.recv(65536)
                    except socket.timeout:
                        continue
                    if not packet:
                        break
                    receiver.sendall(packet)
                    if not seen:
                        message('Virtual SIM connected. Choose Interfaz Internet in the phone.')
                        seen = True
        except Exception:
            if not self.done.is_set():
                logging.exception('Virtual SIM connection')
        finally:
            if not self.done.is_set():
                self.done.set()
                message('Internet disconnected. Restart the phone to reconnect.')

    def close(self):
        self.done.set()
        self.thread.join(2)
