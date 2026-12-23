"""Provide a phone-only user network while the build appliance remains offline."""
from contextlib import contextmanager
from ipaddress import IPv4Address
import logging
import socket
import struct
import subprocess as sp
import threading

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


def packets(stream, wap=None):
    data = bytearray()
    while chunk := stream.recv(65536):
        data.extend(chunk)
        while len(data) >= 4:
            n, = struct.unpack_from('!I',data)
            if not 14 <= n <= 2048:
                raise ValueError('Unexpected packet size.')
            if len(data) < n+4:
                break
            frame = bytes(data[4:4+n])
            del data[:4+n]
            if allowed(frame):
                yield struct.pack('!I',n)+frame
            elif wap:
                wap.offer(frame)


class Internet:
    """One local channel per virtual phone, released as soon as the session ends."""
    def __init__(self,ssh,link,message,*,wap=False):
        if type(link) is not int or not 32768 <= link <= 65535:
            raise ValueError('Invalid modem channel.')
        self.done = threading.Event()
        self.wap = None
        if wap:
            from .wap import Wap
            self.wap = Wap(self.done)
        self.thread = threading.Thread(target=self._run, args=(ssh,link,message), daemon=True)
        self.thread.start()

    def _run(self,ssh,link,message):
        try:
            with gateway() as network, ssh.get_transport().open_channel(
                    'direct-tcpip', ('127.0.0.1',link), ('127.0.0.1',0),timeout=6) as channel:
                def transmit():
                    try:
                        for frame in packets(channel,self.wap):
                            network.sendall(frame)
                    except (OSError, EOFError, ValueError):
                        logging.debug('Phone link closed.', exc_info=True)
                    finally:
                        channel.close()

                sender = threading.Thread(target=transmit,daemon=True)
                sender.start()
                network.settimeout(.25)
                if self.wap:
                    message('Virtual SIM ready. In Services, use a GPRS access point with gateway 10.0.2.2.')
                seen = bool(self.wap)
                while not self.done.is_set() and not channel.closed:
                    if self.wap:
                        self.wap.flush(channel)
                    try:
                        packet = network.recv(65536)
                    except socket.timeout:
                        continue
                    if not packet:
                        break
                    channel.sendall(packet)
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
