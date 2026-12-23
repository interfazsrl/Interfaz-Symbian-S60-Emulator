"""Classic Bluetooth Object Push for the local PC endpoint.

Only the RFCOMM channel advertised by this service is open. Incoming objects
are offered to Studio for saving. The name sent by Symbian is display-only.
"""
import struct
from collections import deque

LIMIT = 16 * 1024 * 1024
MTU = 672
OPP_CHANNEL = 9
ACCEPTED = 'Bluetooth file accepted by the phone.'


def short(x):
    return struct.pack('>H', x)


def le(*nums):
    return struct.pack('<' + 'H'*len(nums), *nums)


def be(b, off=0):
    return struct.unpack_from('>H', b, off)[0]


def seq(v):
    return b'\x35' + bytes([len(v)]) + v if len(v) < 256 else b'\x36'+short(len(v))+v


def uuid(x):
    return b'\x19' + short(x)


# Service Discovery Protocol, one Object Push record per PC endpoint.
RECORD = {
    0: b'\x0a\x00\x01\x00\x01',
    1: seq(uuid(0x1105)),
    4: seq(seq(uuid(0x100)) + seq(uuid(3)+bytes([8, OPP_CHANNEL])) + seq(uuid(8))),
    5: seq(uuid(0x1002)),
    6: seq(b'\x09en\x09\x00\x6a\x09\x01\x00'),
    9: seq(seq(uuid(0x1105)+b'\x09\x01\x00')),
    0x100: b'\x25\x0bObject Push',
    0x303: seq(b''.join(bytes([8,n]) for n in (1,2,3,4,5,6,255))),
}


def element(packet, pos):
    tag = packet[pos]
    pos += 1
    n = tag & 7
    if n < 5:
        size = 1 << n
    else:
        length = 1 << (n-5)
        size = int.from_bytes(packet[pos:pos+length], 'big')
        pos += length
    if pos + size > len(packet):
        raise ValueError('SDP element length')
    return packet[pos:pos+size], pos+size


def sdp_response(op, request):
    found = True
    pos = 0
    if op in (2,6):
        pattern, pos = element(request, 0)
        found = any(short(u) in pattern for u in (0x1105, 0x1002, 0x0003, 0x0008))
    if op == 2:
        return (b'\0\1\0\1\0\1\0\1' if found else bytes(4)) + b'\0'
    if op == 4:
        found = request[:4] == b'\0\1\0\1'
        pos = 4
    if op not in (4,6):
        raise ValueError('Unsupported SDP request')
    maximum = min(be(request, pos), 600)
    if maximum < 7:
        raise ValueError('Invalid SDP limit')
    ids, pos = element(request, pos+2)
    include = set()
    offset = 0
    while offset < len(ids):
        value, offset = element(ids, offset)
        first = be(value)
        last = be(value,2) if len(value)==4 else first
        include.update(k for k in RECORD if first <= k <= last)
    payload = seq(b''.join(b'\x09'+short(k)+v for k,v in RECORD.items() if k in include))
    if op == 6:
        payload = seq(payload if found else b'')
    start = be(request, pos+1) if request[pos] == 2 else 0
    chunk = payload[start:start+maximum]
    end = start+len(chunk)
    return short(len(chunk))+chunk+(b'\x02'+short(end) if end < len(payload) else b'\0')


def fcs(data):
    value = 255
    for b in data:
        value ^= b
        for _ in range(8):
            value = (value >> 1) ^ (0xe0 if value & 1 else 0)
    return 255-value


def frame(dlci, command, ctrl, data=b'', grant=None):
    if grant is not None:
        ctrl |= 16
    head = bytes([(dlci << 2) | (3 if command else 1), ctrl])
    size = len(data)
    length = bytes([size*2+1]) if size < 128 else bytes([(size*2)&255, size >> 7])
    check = fcs(head if ctrl & 0xef == 0xef else head+length)
    return head+length+(bytes([grant]) if grant is not None else b'')+data+bytes([check])


def obex(op, body=b''):
    return bytes([op])+short(3+len(body))+body


def headers(data):
    while data:
        k = data[0]
        if k < 128:
            size, start = be(data,1), 3
        else:
            size, start = (2 if k < 192 else 5), 1
        if not start <= size <= len(data):
            raise ValueError('OBEX header length')
        yield k, data[start:size]
        data = data[size:]


class ObjectPush:
    """One connection with a phone. Both OBEX endpoints use actual ACL packets."""
    def __init__(self, received, report, trace=lambda msg: None, later=None):
        self.received, self.report, self.trace = received, report, trace
        self.later = later
        self.transmit = None
        self.serial = 0
        self.outgoing = None
        self.close()

    def close(self):
        if self.outgoing:
            self.report(ACCEPTED if self.finishing else 'Bluetooth transfer stopped.')
        self.outgoing = None
        self.channel = {}
        self.buf = bytearray()
        self.new_mux()

    def new_mux(self):
        self.finishing = False
        self.initiator = False
        self.dlci = None
        self.credits = None
        self.max_frame = 240
        self.queue = deque()
        self.stream = bytearray()
        self.open = False
        self.reset_object()

    def reset_object(self):
        self.name = ''
        self.total = None
        self.body = bytearray()

    def fragment(self, pb, part):
        if pb != 1:
            self.buf.clear()
        if len(self.buf)+len(part) > 65539:
            self.buf.clear()
            return
        self.buf.extend(part)
        if len(self.buf) < 4:
            return
        size, cid = struct.unpack_from('<HH', self.buf)
        if len(self.buf) < size+4:
            return
        packet = bytes(self.buf[4:])
        self.buf.clear()
        if size != len(packet):
            return
        try:
            if cid == 1:
                self.signaling(packet)
            elif cid in self.channel:
                psm, dest, _ = self.channel[cid]
                if psm == 1:
                    self.sdp(dest, packet)
                elif psm == 3:
                    self.rfcomm(dest, packet)
        except (ValueError, IndexError, struct.error) as error:
            self.trace('Invalid Bluetooth message: '+str(error))
            self.close()

    def send(self, dest, data):
        self.transmit(le(len(data),dest)+data)

    def signal(self, op, data, ident=None):
        if ident is None:
            self.serial = self.serial % 255 + 1
            ident = self.serial
        self.send(1, bytes([op,ident])+le(len(data))+data)

    def configure(self, dest):
        self.signal(4, le(dest,0)+b'\x01\x02'+le(MTU))

    def signaling(self, buf):
        while buf:
            op, ident, size = struct.unpack_from('<BBH',buf)
            p, buf = buf[4:4+size], buf[4+size:]
            if not ident or len(p) != size:
                raise ValueError('L2CAP command length')
            self.trace('L2CAP %02x' % op)
            if op == 2:
                psm, dest = struct.unpack('<HH', p)
                if psm not in (1,3) or dest < 64 or len(self.channel) >= 6:
                    self.signal(3, le(0,dest,2,0),ident)
                    continue
                cid = next(i for i in range(64,72) if i not in self.channel)
                self.channel[cid] = [psm, dest, 0]
                self.signal(3, le(cid,dest,0,0),ident)
                self.configure(dest)
            elif op == 3:
                dest,cid,result,_ = struct.unpack('<HHHH',p)
                if cid in self.channel and result != 1:
                    if cid == 72 and result == 2 and self.retry_sdp(lambda:self.signal(2,le(1,72))):
                        continue
                    if result:
                        self.abort('The phone refused the Bluetooth channel. Wait for startup to finish and try again.')
                        return
                    self.channel[cid][1] = dest
                    self.configure(dest)
            elif op in (4,5):
                cid = struct.unpack_from('<H',p)[0]
                if cid not in self.channel:
                    continue
                entry = self.channel[cid]
                if op == 4:
                    self.signal(5, le(entry[1],0,0), ident)
                elif struct.unpack_from('<H',p,4)[0] != 0:
                    continue
                entry[2] |= 1 if op == 4 else 2
                if entry[2] == 3 and self.outgoing and cid in (72,73):
                    entry[2] = 7
                    if entry[0] == 1:
                        self.sdp_query(entry[1])
                    else:
                        self.send(entry[1],frame(0,True,0x3f))
            elif op in (6,7):
                first,second = struct.unpack('<HH',p)
                cid = first if op == 6 else second
                if op == 6:
                    self.signal(7,p,ident)
                state = self.channel.pop(cid,None)
                if state and state[0] == 3:
                    if self.outgoing:
                        self.abort(ACCEPTED if self.finishing else 'Bluetooth file transfer interrupted.')
                    self.new_mux()
            elif op == 8:
                self.signal(9,p,ident)
            elif op == 10:
                self.signal(11,p+(le(0,0,0) if p == le(2) else le(1)),ident)
            elif op not in (1,9,11):
                self.signal(1,le(0),ident)

    def sdp(self,dest,p):
        op, tx, size = struct.unpack_from('>BHH', p)
        if size != len(p)-5:
            raise ValueError('SDP length')
        if op == 7 and self.outgoing:
            self.sdp_answer(dest, p[5:])
            return
        if op == 1 and self.outgoing:
            self.abort('Object Push is unavailable on the phone.')
            return
        try:
            response = sdp_response(op,p[5:])
            data = bytes([op+1])
        except (IndexError, ValueError, struct.error):
            response, data = short(3), b'\x01'
        self.send(dest,data+short(tx)+short(len(response))+response)

    def rfcomm(self,dest,p):
        addr, ctrl, n = p[:3]
        dlci = addr >> 2
        pos = 3 if n & 1 else 4
        size = (n>>1) + (p[3]<<7 if pos==4 else 0)
        kind = ctrl & 0xef
        if fcs(p[:2] if kind == 0xef else p[:pos]) != p[-1]:
            raise ValueError('RFCOMM frame check')
        if kind == 0x2f:  # SABM
            if dlci and dlci != OPP_CHANNEL*2:
                self.send(dest,frame(dlci,True,0x1f))
                return
            self.send(dest,frame(dlci,True,0x73))
            if dlci:
                self.dlci = dlci
                self.modem(dest)
        elif kind == 0x43:  # DISC
            self.send(dest,frame(dlci,not self.initiator,0x73))
            if self.outgoing:
                self.abort(ACCEPTED if self.finishing else 'The phone closed the Bluetooth connection.')
            self.new_mux()
        elif kind == 0x63 and self.initiator and self.outgoing:
            if self.finishing and dlci:
                # Close the multiplexer too. Belle reports a failed receive
                # if L2CAP goes away while the control channel is still up.
                self.send(dest,frame(0,True,0x53))
            elif self.finishing:
                self.abort(ACCEPTED)
            elif not dlci:
                self.mcc(dest,0x83,bytes([self.dlci,0xf0,7,0])+le(240)+b'\0\x07')
            else:
                self.modem(dest)
                self.enqueue(dest,obex(0x80,b'\x10\x00\x10\x00'))
        elif kind == 0x0f and self.outgoing:
            self.abort(ACCEPTED if self.finishing else 'Object Push channel refused by the phone.')
        elif kind == 0xef:
            if dlci and ctrl & 16 and self.credits is not None:
                self.credits += p[pos]
                pos += 1
            if len(p) != size+pos+1:
                raise ValueError('RFCOMM length')
            data = p[pos:-1]
            if not dlci:
                self.control(dest,data)
            elif dlci == self.dlci:
                if data and self.credits is not None:
                    self.send(dest,frame(dlci,self.initiator,0xef,grant=1))
                self.stream.extend(data)
                while len(self.stream) >= 3:
                    length = be(self.stream,1)
                    if not 3 <= length <= 65535:
                        raise ValueError('OBEX length')
                    if len(self.stream) < length:
                        break
                    packet = bytes(self.stream[:length])
                    del self.stream[:length]
                    if self.initiator:
                        self.reply(dest, packet)
                    else:
                        self.enqueue(dest, self.request(packet))
                self.drain(dest)

    def modem(self, dest):
        self.mcc(dest,0xe3,bytes([(self.dlci<<2)|3,0x8d]))

    def mcc(self,dest,kind,data):
        self.send(dest,frame(0,self.initiator,0xef,bytes([kind,len(data)*2+1])+data))

    def control(self,dest,data):
        kind, payload = data[0], data[2:]
        if kind in (0x83,0x81) and len(payload)==8:
            self.max_frame = max(23,min(struct.unpack_from('<H',payload,4)[0],MTU-6,ACL_SIZE_SAFE))
            use_credit = payload[1] in (0xf0,0xe0)
            self.credits = payload[7] if use_credit else None
            if kind == 0x83:
                self.mcc(dest,0x81,bytes([payload[0],0xe0 if use_credit else 0,payload[2],0])+
                         le(self.max_frame)+bytes([0,7 if use_credit else 0]))
            elif self.initiator:
                self.send(dest, frame(self.dlci,True,0x3f))
        elif kind & 2:
            if kind in (0xe3,0x23,0xa3,0x63,0x93,0x53):
                self.mcc(dest, kind & ~2, payload)
            else:
                self.mcc(dest,0x11,bytes([kind]))

    def enqueue(self,dest,data):
        for start in range(0,len(data),self.max_frame):
            self.queue.append(data[start:start+self.max_frame])
        self.drain(dest)

    def drain(self,dest):
        while self.queue and self.credits != 0 and self.dlci:
            if self.credits is not None:
                self.credits -= 1
            self.send(dest,frame(self.dlci,self.initiator,0xef,self.queue.popleft()))

    def request(self,p):
        op = p[0]
        if op == 0x80 and len(p) >= 7:
            self.reset_object()
            self.open = True
            return obex(0xa0,b'\x10\x00\x10\x00')
        if not self.open:
            return obex(0xc3)
        if op in (0xff,0x81):
            self.reset_object()
            self.open = op != 0x81
            return obex(0xa0)
        if op not in (2,0x82):
            return obex(0xd1)
        try:
            for k, value in headers(p[3:]):
                if k == 1:
                    self.name = value.decode('utf-16-be').rstrip('\0')
                elif k == 0xc3:
                    self.total = int.from_bytes(value,'big')
                elif k in (0x48,0x49):
                    self.body.extend(value)
            if (self.total or 0) > LIMIT or len(self.body)>LIMIT:
                self.reset_object()
                return obex(0xcd)
            if op == 2:
                return obex(0x90)
            if not self.name or (self.total is not None and len(self.body)!=self.total):
                raise ValueError('Invalid object')
            self.received(self.name,bytes(self.body))
            return obex(0xa0)
        except (ValueError,OSError,struct.error):
            self.reset_object()
            return obex(0xc0)
        finally:
            if op == 0x82:
                self.reset_object()

    def push(self, filename, data):
        if self.outgoing or len(data)>LIMIT or not filename or len(filename.encode('utf-16-be'))>220:
            raise ValueError('Choose a file up to 16 MB with a shorter name.')
        if any(c[0] == 3 for c in self.channel.values()):
            raise ValueError('Finish the current Bluetooth connection first.')
        self.outgoing = (filename,data)
        self.position = 0
        self.retries = 0
        self.percent = -1
        self.sdp_data = b''
        self.channel[72] = [1,0,0]
        self.signal(2,le(1,72))

    def abort(self,text):
        self.outgoing = None
        self.report(text)
        for cid in (72,73):
            entry = self.channel.pop(cid,None)
            if entry and entry[1]:
                self.signal(6,le(entry[1],cid))
        self.new_mux()

    def sdp_query(self,dest,continuation=b'\0'):
        body = seq(uuid(0x1105))+short(512)+seq(b'\x09\x00\x04')+continuation
        self.send(dest,b'\x06\x00\x01'+short(len(body))+body)

    def retry_sdp(self,query):
        # A cold boot can expose the controller before SDP and Messaging.
        # Retry only unavailable services, never a rejected file or pairing.
        if not self.later or not self.outgoing or self.retries>=3:
            return False
        self.retries+=1
        self.sdp_data=b''
        current = self.outgoing
        def retry():
            if self.outgoing is current and 72 in self.channel and not self.initiator:
                query()
        if self.retries==1:
            self.report('Waiting for the phone to start its Bluetooth file service...')
        self.later(3,retry)
        return True

    def sdp_answer(self,dest,payload):
        count = be(payload)
        self.sdp_data += payload[2:2+count]
        if len(self.sdp_data)>4096 or count==0:
            raise ValueError('SDP record size')
        if payload[2+count]:
            self.sdp_query(dest,payload[2+count:])
            return
        key = uuid(3)+b'\x08'
        at = self.sdp_data.find(key)
        if at<0 or at+len(key) >= len(self.sdp_data) or not 1<=self.sdp_data[at+len(key)]<=30:
            if self.sdp_data in (seq(b''),b'\x36\0\0') and self.retry_sdp(lambda:self.sdp_query(dest)):
                return
            self.abort('Object Push unavailable. Wait for startup to finish or switch Bluetooth off and on in Symbian, then retry.')
            return
        self.initiator = True
        self.dlci = self.sdp_data[at+len(key)]*2
        # Some phones drop the ACL link when the last L2CAP channel closes.
        # Keep SDP open through the transfer and release both in abort().
        self.channel[73] = [3,0,0]
        self.signal(2,le(3,73))

    def reply(self,dest,p):
        if not self.outgoing:
            return
        name, contents = self.outgoing
        if self.finishing:
            self.send(dest,frame(self.dlci,True,0x53))
            return
        if p[0] not in (0xa0,0x90):
            self.abort('The phone did not accept the Bluetooth file.')
            return
        if not self.open:
            if len(p)<7:
                raise ValueError('Short OBEX connect response')
            self.chunk = min(4096, max(255,be(p,5)))-24
            self.open = True
            title = (name+'\0').encode('utf-16-be')
            self.enqueue(dest,obex(2, b'\x01'+short(len(title)+3)+title+b'\xc3'+struct.pack('>I',len(contents))))
        elif p[0]==0xa0 and self.position==len(contents):
            # Wait for the phone to complete OBEX disconnect before RFCOMM
            # and L2CAP teardown. Belle can otherwise report a failed receive.
            self.finishing = True
            self.enqueue(dest,obex(0x81))
        else:
            if self.later and len(contents)>=16384:
                percent = self.position*100//len(contents)
                if percent>=self.percent+2:
                    self.percent=percent
                    self.report(f'Sending Bluetooth file... {percent}%')
            chunk = contents[self.position:self.position+self.chunk]
            self.position += len(chunk)
            final = self.position == len(contents)
            self.enqueue(dest,obex(0x82 if final else 2,bytes([0x49 if final else 0x48])+short(len(chunk)+3)+chunk))


# Leave room for both protocol headers in one legacy ACL packet.
ACL_SIZE_SAFE = 320
