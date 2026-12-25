"""Classic Bluetooth Object Push for the local PC endpoint.

Only the RFCOMM channel advertised by this service is open. Incoming objects
are offered to Studio for saving. The name sent by Symbian is display-only.
"""

import struct
from collections import deque

LIMIT = 16 * 1024 * 1024
MTU = 672
OPP_CHANNEL = 9
ACCEPTED = "Bluetooth file accepted by the phone."


def short(number):
    return struct.pack(">H", number)


def packLittleEndianWords(*numbers):
    return struct.pack("<" + "H" * len(numbers), *numbers)


def readBigEndianWord(buffer, byteOffset=0):
    return struct.unpack_from(">H", buffer, byteOffset)[0]


def seq(payload):
    if len(payload) < 256:
        return b"\x35" + bytes([len(payload)]) + payload
    else:
        return b"\x36" + short(len(payload)) + payload


def uuid(number):
    return b"\x19" + short(number)


# Service Discovery Protocol, one Object Push record per PC endpoint.
RECORD = {
    0: b"\x0a\x00\x01\x00\x01",
    1: seq(uuid(0x1105)),
    4: seq(seq(uuid(0x100)) + seq(uuid(3) + bytes([8, OPP_CHANNEL])) + seq(uuid(8))),
    5: seq(uuid(0x1002)),
    6: seq(b"\x09en\x09\x00\x6a\x09\x01\x00"),
    9: seq(seq(uuid(0x1105) + b"\x09\x01\x00")),
    0x100: b"\x25\x0bObject Push",
    0x303: seq(b"".join(bytes([8, objectFormat]) for objectFormat in (1, 2, 3, 4, 5, 6, 255))),
}


def element(packet, position):
    tag = packet[position]
    position = position + 1
    lengthCode = tag & 7
    if lengthCode < 5:
        size = 1 << lengthCode
    else:
        length = 1 << (lengthCode - 5)
        size = int.from_bytes(packet[position : position + length], "big")
        position = position + length
    if position + size > len(packet):
        raise ValueError("SDP element length")
    return packet[position : position + size], position + size


def sdpResponse(operation, request):
    found = True
    position = 0
    if operation in (2, 6):
        pattern, position = element(request, 0)
        found = any(short(serviceId) in pattern for serviceId in (0x1105, 0x1002, 0x0003, 0x0008))
    if operation == 2:
        if found:
            serviceHandles = b"\0\1\0\1\0\1\0\1"
        else:
            serviceHandles = bytes(4)
        return serviceHandles + b"\0"
    if operation == 4:
        found = request[:4] == b"\0\1\0\1"
        position = 4
    if operation not in (4, 6):
        raise ValueError("Unsupported SDP request")
    maximum = min(readBigEndianWord(request, position), 600)
    if maximum < 7:
        raise ValueError("Invalid SDP limit")
    ids, position = element(request, position + 2)
    include = set()
    offset = 0
    while offset < len(ids):
        value, offset = element(ids, offset)
        first = readBigEndianWord(value)
        if len(value) == 4:
            last = readBigEndianWord(value, 2)
        else:
            last = first
        include.update(attributeId for attributeId in RECORD if first <= attributeId <= last)
    payload = seq(
        b"".join(
            b"\x09" + short(attributeId) + attributeData
            for attributeId, attributeData in RECORD.items()
            if attributeId in include
        )
    )
    if operation == 6:
        if found:
            payload = seq(payload)
        else:
            payload = seq(b"")
    if request[position] == 2:
        start = readBigEndianWord(request, position + 1)
    else:
        start = 0
    chunk = payload[start : start + maximum]
    end = start + len(chunk)
    if end < len(payload):
        continuationState = b"\x02" + short(end)
    else:
        continuationState = b"\0"
    return short(len(chunk)) + chunk + continuationState


def fcs(data):
    value = 255
    for byteValue in data:
        value = value ^ byteValue
        for _ in range(8):
            if value & 1:
                feedbackMask = 0xE0
            else:
                feedbackMask = 0
            value = (value >> 1) ^ feedbackMask
    return 255 - value


def frame(dlci, command, ctrl, data=b"", grant=None):
    if grant is not None:
        ctrl = ctrl | 16
    if command:
        commandBits = 3
    else:
        commandBits = 1
    head = bytes([(dlci << 2) | commandBits, ctrl])
    size = len(data)
    if size < 128:
        length = bytes([size * 2 + 1])
    else:
        length = bytes([(size * 2) & 255, size >> 7])
    if ctrl & 0xEF == 0xEF:
        checksumInput = head
    else:
        checksumInput = head + length
    check = fcs(checksumInput)
    if grant is not None:
        grantBytes = bytes([grant])
    else:
        grantBytes = b""
    return head + length + grantBytes + data + bytes([check])


def obex(operation, body=b""):
    return bytes([operation]) + short(3 + len(body)) + body


def headers(data):
    while data:
        headerId = data[0]
        if headerId < 128:
            size, start = readBigEndianWord(data, 1), 3
        else:
            if headerId < 192:
                lengthFieldSize = 2
            else:
                lengthFieldSize = 5
            size, start = lengthFieldSize, 1
        if not start <= size <= len(data):
            raise ValueError("OBEX header length")
        yield headerId, data[start:size]
        data = data[size:]


def ignoreTraceMessage(messageText):
    return None


class ObjectPush:
    """One connection with a phone. Both OBEX endpoints use actual ACL packets."""

    def __init__(self, received, report, trace=ignoreTraceMessage, later=None):
        self.received, self.report, self.trace = received, report, trace
        self.later = later
        self.transmit = None
        self.serial = 0
        self.outgoing = None
        self.close()

    def close(self):
        if self.outgoing:
            if self.finishing:
                self.report(ACCEPTED)
            else:
                self.report("Bluetooth transfer stopped.")
        self.outgoing = None
        self.channel = {}
        self.buf = bytearray()
        self.newMux()

    def newMux(self):
        self.finishing = False
        self.initiator = False
        self.dlci = None
        self.credits = None
        self.maxFrame = 240
        self.queue = deque()
        self.stream = bytearray()
        self.open = False
        self.resetObject()

    def resetObject(self):
        self.name = ""
        self.total = None
        self.body = bytearray()

    def fragment(self, packetBoundary, part):
        if packetBoundary != 1:
            self.buf.clear()
        if len(self.buf) + len(part) > 65539:
            self.buf.clear()
            return
        self.buf.extend(part)
        if len(self.buf) < 4:
            return
        size, cid = struct.unpack_from("<HH", self.buf)
        if len(self.buf) < size + 4:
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
            self.trace("Invalid Bluetooth message: " + str(error))
            self.close()

    def send(self, dest, data):
        self.transmit(packLittleEndianWords(len(data), dest) + data)

    def signal(self, operation, data, ident=None):
        if ident is None:
            self.serial = self.serial % 255 + 1
            ident = self.serial
        self.send(1, bytes([operation, ident]) + packLittleEndianWords(len(data)) + data)

    def configure(self, dest):
        self.signal(4, packLittleEndianWords(dest, 0) + b"\x01\x02" + packLittleEndianWords(MTU))

    def signaling(self, bufferData):
        while bufferData:
            operation, ident, size = struct.unpack_from("<BBH", bufferData)
            packet, bufferData = bufferData[4 : 4 + size], bufferData[4 + size :]
            if not ident or len(packet) != size:
                raise ValueError("L2CAP command length")
            self.trace("L2CAP %02x" % operation)
            if operation == 2:
                psm, dest = struct.unpack("<HH", packet)
                if psm not in (1, 3) or dest < 64 or len(self.channel) >= 6:
                    self.signal(3, packLittleEndianWords(0, dest, 2, 0), ident)
                    continue
                cid = next(index for index in range(64, 72) if index not in self.channel)
                self.channel[cid] = [psm, dest, 0]
                self.signal(3, packLittleEndianWords(cid, dest, 0, 0), ident)
                self.configure(dest)
            elif operation == 3:
                dest, cid, result, _ = struct.unpack("<HHHH", packet)
                if cid in self.channel and result != 1:

                    def retryServiceConnection():
                        return self.signal(2, packLittleEndianWords(1, 72))

                    if cid == 72 and result == 2 and self.retrySdp(retryServiceConnection):
                        continue
                    if result:
                        self.abort(
                            "The phone refused the Bluetooth channel. Wait for startup to finish and try again."
                        )
                        return
                    self.channel[cid][1] = dest
                    self.configure(dest)
            elif operation in (4, 5):
                cid = struct.unpack_from("<H", packet)[0]
                if cid not in self.channel:
                    continue
                entry = self.channel[cid]
                if operation == 4:
                    self.signal(5, packLittleEndianWords(entry[1], 0, 0), ident)
                elif struct.unpack_from("<H", packet, 4)[0] != 0:
                    continue
                if operation == 4:
                    channelFlag = 1
                else:
                    channelFlag = 2
                entry[2] = entry[2] | channelFlag
                if entry[2] == 3 and self.outgoing and cid in (72, 73):
                    entry[2] = 7
                    if entry[0] == 1:
                        self.sdpQuery(entry[1])
                    else:
                        self.send(entry[1], frame(0, True, 0x3F))
            elif operation in (6, 7):
                first, second = struct.unpack("<HH", packet)
                if operation == 6:
                    cid = first
                else:
                    cid = second
                if operation == 6:
                    self.signal(7, packet, ident)
                state = self.channel.pop(cid, None)
                if state and state[0] == 3:
                    if self.outgoing:
                        if self.finishing:
                            self.abort(ACCEPTED)
                        else:
                            self.abort("Bluetooth file transfer interrupted.")
                    self.newMux()
            elif operation == 8:
                self.signal(9, packet, ident)
            elif operation == 10:
                if packet == packLittleEndianWords(2):
                    responseFields = packLittleEndianWords(0, 0, 0)
                else:
                    responseFields = packLittleEndianWords(1)
                self.signal(
                    11,
                    packet + responseFields,
                    ident,
                )
            elif operation not in (1, 9, 11):
                self.signal(1, packLittleEndianWords(0), ident)

    def sdp(self, dest, packet):
        operation, transactionId, size = struct.unpack_from(">BHH", packet)
        if size != len(packet) - 5:
            raise ValueError("SDP length")
        if operation == 7 and self.outgoing:
            self.sdpAnswer(dest, packet[5:])
            return
        if operation == 1 and self.outgoing:
            self.abort("Object Push is unavailable on the phone.")
            return
        try:
            response = sdpResponse(operation, packet[5:])
            data = bytes([operation + 1])
        except (IndexError, ValueError, struct.error):
            response, data = short(3), b"\x01"
        self.send(dest, data + short(transactionId) + short(len(response)) + response)

    def rfcomm(self, dest, payloadBytes):
        frameAddress, ctrl, lengthCode = payloadBytes[:3]
        dlci = frameAddress >> 2
        if lengthCode & 1:
            position = 3
        else:
            position = 4
        if position == 4:
            upperLength = payloadBytes[3] << 7
        else:
            upperLength = 0
        size = (lengthCode >> 1) + upperLength
        kind = ctrl & 0xEF
        if kind == 0xEF:
            checksumInput = payloadBytes[:2]
        else:
            checksumInput = payloadBytes[:position]
        if fcs(checksumInput) != payloadBytes[-1]:
            raise ValueError("RFCOMM frame check")
        if kind == 0x2F:  # SABM
            if dlci and dlci != OPP_CHANNEL * 2:
                self.send(dest, frame(dlci, True, 0x1F))
                return
            self.send(dest, frame(dlci, True, 0x73))
            if dlci:
                self.dlci = dlci
                self.modem(dest)
        elif kind == 0x43:  # DISC
            self.send(dest, frame(dlci, not self.initiator, 0x73))
            if self.outgoing:
                if self.finishing:
                    self.abort(ACCEPTED)
                else:
                    self.abort("The phone closed the Bluetooth connection.")
            self.newMux()
        elif kind == 0x63 and self.initiator and self.outgoing:
            if self.finishing and dlci:
                # Close the multiplexer too. Belle reports a failed receive
                # if L2CAP goes away while the control channel is still up.
                self.send(dest, frame(0, True, 0x53))
            elif self.finishing:
                self.abort(ACCEPTED)
            elif not dlci:
                self.mcc(
                    dest,
                    0x83,
                    bytes([self.dlci, 0xF0, 7, 0]) + packLittleEndianWords(240) + b"\0\x07",
                )
            else:
                self.modem(dest)
                self.enqueue(dest, obex(0x80, b"\x10\x00\x10\x00"))
        elif kind == 0x0F and self.outgoing:
            if self.finishing:
                self.abort(ACCEPTED)
            else:
                self.abort("Object Push channel refused by the phone.")
        elif kind == 0xEF:
            if dlci and ctrl & 16 and self.credits is not None:
                self.credits = self.credits + payloadBytes[position]
                position = position + 1
            if len(payloadBytes) != size + position + 1:
                raise ValueError("RFCOMM length")
            data = payloadBytes[position:-1]
            if not dlci:
                self.control(dest, data)
            elif dlci == self.dlci:
                if data and self.credits is not None:
                    self.send(dest, frame(dlci, self.initiator, 0xEF, grant=1))
                self.stream.extend(data)
                while len(self.stream) >= 3:
                    length = readBigEndianWord(self.stream, 1)
                    if not 3 <= length <= 65535:
                        raise ValueError("OBEX length")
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
        self.mcc(dest, 0xE3, bytes([(self.dlci << 2) | 3, 0x8D]))

    def mcc(self, dest, kind, data):
        self.send(dest, frame(0, self.initiator, 0xEF, bytes([kind, len(data) * 2 + 1]) + data))

    def control(self, dest, data):
        kind, payload = data[0], data[2:]
        if kind in (0x83, 0x81) and len(payload) == 8:
            self.maxFrame = max(
                23, min(struct.unpack_from("<H", payload, 4)[0], MTU - 6, ACL_SIZE_SAFE)
            )
            useCredit = payload[1] in (0xF0, 0xE0)
            if useCredit:
                self.credits = payload[7]
            else:
                self.credits = None
            if kind == 0x83:
                if useCredit:
                    flowControlFlags = 0xE0
                    initialCredits = 7
                else:
                    flowControlFlags = 0
                    initialCredits = 0
                self.mcc(
                    dest,
                    0x81,
                    bytes([payload[0], flowControlFlags, payload[2], 0])
                    + packLittleEndianWords(self.maxFrame)
                    + bytes([0, initialCredits]),
                )
            elif self.initiator:
                self.send(dest, frame(self.dlci, True, 0x3F))
        elif kind & 2:
            if kind in (0xE3, 0x23, 0xA3, 0x63, 0x93, 0x53):
                self.mcc(dest, kind & ~2, payload)
            else:
                self.mcc(dest, 0x11, bytes([kind]))

    def enqueue(self, dest, data):
        for start in range(0, len(data), self.maxFrame):
            self.queue.append(data[start : start + self.maxFrame])
        self.drain(dest)

    def drain(self, dest):
        while self.queue and self.credits != 0 and self.dlci:
            if self.credits is not None:
                self.credits = self.credits - 1
            self.send(dest, frame(self.dlci, self.initiator, 0xEF, self.queue.popleft()))

    def request(self, packet):
        operation = packet[0]
        if operation == 0x80 and len(packet) >= 7:
            self.resetObject()
            self.open = True
            return obex(0xA0, b"\x10\x00\x10\x00")
        if not self.open:
            return obex(0xC3)
        if operation in (0xFF, 0x81):
            self.resetObject()
            self.open = operation != 0x81
            return obex(0xA0)
        if operation not in (2, 0x82):
            return obex(0xD1)
        try:
            for headerId, value in headers(packet[3:]):
                if headerId == 1:
                    self.name = value.decode("utf-16-be").rstrip("\0")
                elif headerId == 0xC3:
                    self.total = int.from_bytes(value, "big")
                elif headerId in (0x48, 0x49):
                    self.body.extend(value)
            if (self.total or 0) > LIMIT or len(self.body) > LIMIT:
                self.resetObject()
                return obex(0xCD)
            if operation == 2:
                return obex(0x90)
            if not self.name or (self.total is not None and len(self.body) != self.total):
                raise ValueError("Invalid object")
            self.received(self.name, bytes(self.body))
            return obex(0xA0)
        except (ValueError, OSError, struct.error):
            self.resetObject()
            return obex(0xC0)
        finally:
            if operation == 0x82:
                self.resetObject()

    def push(self, filename, data):
        if (
            self.outgoing
            or len(data) > LIMIT
            or not filename
            or len(filename.encode("utf-16-be")) > 220
        ):
            raise ValueError("Choose a file up to 16 MB with a shorter name.")
        if any(channelInfo[0] == 3 for channelInfo in self.channel.values()):
            raise ValueError("Finish the current Bluetooth connection first.")
        self.outgoing = (filename, data)
        self.position = 0
        self.retries = 0
        self.percent = -1
        self.sdpData = b""
        self.channel[72] = [1, 0, 0]
        self.signal(2, packLittleEndianWords(1, 72))

    def abort(self, text):
        self.outgoing = None
        self.report(text)
        for cid in (72, 73):
            entry = self.channel.pop(cid, None)
            if entry and entry[1]:
                self.signal(6, packLittleEndianWords(entry[1], cid))
        self.newMux()

    def sdpQuery(self, dest, continuation=b"\0"):
        body = seq(uuid(0x1105)) + short(512) + seq(b"\x09\x00\x04") + continuation
        self.send(dest, b"\x06\x00\x01" + short(len(body)) + body)

    def retrySdp(self, query):
        # A cold boot can expose the controller before SDP and Messaging.
        # Retry only unavailable services, never a rejected file or pairing.
        if not self.later or not self.outgoing or self.retries >= 3:
            return False
        self.retries = self.retries + 1
        self.sdpData = b""
        current = self.outgoing

        def retry():
            if self.outgoing is current and 72 in self.channel and not self.initiator:
                query()

        if self.retries == 1:
            self.report("Waiting for the phone to start its Bluetooth file service...")
        self.later(3, retry)
        return True

    def sdpAnswer(self, dest, payload):
        count = readBigEndianWord(payload)
        self.sdpData = self.sdpData + payload[2 : 2 + count]
        if len(self.sdpData) > 4096 or count == 0:
            raise ValueError("SDP record size")
        if payload[2 + count]:
            self.sdpQuery(dest, payload[2 + count :])
            return
        key = uuid(3) + b"\x08"
        keyOffset = self.sdpData.find(key)
        if (
            keyOffset < 0
            or keyOffset + len(key) >= len(self.sdpData)
            or not 1 <= self.sdpData[keyOffset + len(key)] <= 30
        ):

            def retryServiceQuery():
                return self.sdpQuery(dest)

            if self.sdpData in (seq(b""), b"\x36\0\0") and self.retrySdp(retryServiceQuery):
                return
            self.abort(
                "Object Push unavailable. Wait for startup to finish or switch Bluetooth off and on in Symbian, then retry."
            )
            return
        self.initiator = True
        self.dlci = self.sdpData[keyOffset + len(key)] * 2
        # Some phones drop the ACL link when the last L2CAP channel closes.
        # Keep SDP open through the transfer and release both in abort().
        self.channel[73] = [3, 0, 0]
        self.signal(2, packLittleEndianWords(3, 73))

    def reply(self, dest, packet):
        if not self.outgoing:
            return
        name, contents = self.outgoing
        if self.finishing:
            self.send(dest, frame(self.dlci, True, 0x53))
            return
        if packet[0] not in (0xA0, 0x90):
            self.abort("The phone did not accept the Bluetooth file.")
            return
        if not self.open:
            if len(packet) < 7:
                raise ValueError("Short OBEX connect response")
            self.chunk = min(4096, max(255, readBigEndianWord(packet, 5))) - 24
            self.open = True
            title = (name + "\0").encode("utf-16-be")
            self.enqueue(
                dest,
                obex(
                    2,
                    b"\x01"
                    + short(len(title) + 3)
                    + title
                    + b"\xc3"
                    + struct.pack(">I", len(contents)),
                ),
            )
        elif packet[0] == 0xA0 and self.position == len(contents):
            # Wait for the phone to complete OBEX disconnect before RFCOMM
            # and L2CAP teardown. Belle can otherwise report a failed receive.
            self.finishing = True
            self.enqueue(dest, obex(0x81))
        else:
            if self.later and len(contents) >= 16384:
                percent = self.position * 100 // len(contents)
                if percent >= self.percent + 2:
                    self.percent = percent
                    self.report(f"Sending Bluetooth file... {percent}%")
            chunk = contents[self.position : self.position + self.chunk]
            self.position = self.position + len(chunk)
            final = self.position == len(contents)
            if final:
                operationCode = 0x82
                bodyHeader = 0x49
            else:
                operationCode = 2
                bodyHeader = 0x48
            self.enqueue(
                dest,
                obex(
                    operationCode,
                    bytes([bodyHeader]) + short(len(chunk) + 3) + chunk,
                ),
            )


# Leave room for both protocol headers in one legacy ACL packet.
ACL_SIZE_SAFE = 320
