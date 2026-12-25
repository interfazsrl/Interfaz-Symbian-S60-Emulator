"""Small WSP gateway for the built-in Services app on first-edition phones.

Only single-packet WTP requests for public HTTP pages are supported. The
session lives for one phone boot, and the gateway has no listening socket.
"""

import socket
import struct
import threading
import time
from html.parser import HTMLParser
from http.client import HTTPConnection, HTTPException
from ipaddress import IPv4Address
from queue import Empty, Full, Queue
from urllib.parse import urljoin, urlsplit

_ENDPOINTS = socket.inet_aton("10.0.2.15") + socket.inet_aton("10.0.2.2")
_LIMIT = 1024


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = set()

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.hidden.discard("head")
        if tag in ("head", "script", "style", "template", "svg"):
            self.hidden.add(tag)

    def handle_endtag(self, tag):
        self.hidden.discard(tag)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.extend(data.split())


def _card(text):
    # WSP Reply, application/vnd.wap.wmlc, WBXML 1.1, WML 1.1, UTF-8.
    # A single card and paragraph fit in one unsegmented response.
    data = text.replace("\0", "").encode("utf-8")
    if len(data) > _LIMIT:
        data = data[: _LIMIT - 3].decode("utf-8", "ignore").encode("utf-8") + b"..."
    return bytes.fromhex("04 20 01 94 01 04 6a 00 7f 67 60 03") + data + b"\0\1\1\1"


def _get(url):
    for _ in range(4):
        parsed = urlsplit(url)
        if (
            parsed.scheme != "http"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.port not in (None, 80)
            or any(ord(character) <= 32 or ord(character) >= 127 for character in url)
        ):
            return _card("Services supports public HTTP pages only.")
        host = parsed.hostname
        # Pin the checked IPv4 address. Recheck every redirect without a proxy.
        resolvedAddress = IPv4Address(
            socket.getaddrinfo(host, 80, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
        )
        if (
            not resolvedAddress.is_global
            or resolvedAddress.is_multicast
            or resolvedAddress.is_reserved
        ):
            return _card("This address is unavailable.")
        conn = HTTPConnection(str(resolvedAddress), 80, timeout=5)
        try:
            if parsed.query:
                querySuffix = "?" + parsed.query
            else:
                querySuffix = ""
            path = (parsed.path or "/") + querySuffix
            conn.request("GET", path, headers={"Host": host, "Connection": "close"})
            with conn.getresponse() as response:
                if response.status in (301, 302, 303, 307, 308) and response.getheader("Location"):
                    url = urljoin(url, response.getheader("Location"))
                    continue
                if response.status != 200:
                    return _card("HTTP %s" % response.status)
                kind = response.headers.get_content_type()
                body = response.read(65536)
                if kind == "application/vnd.wap.wmlc" and len(body) <= _LIMIT:
                    return b"\x04\x20\x01\x94" + body
                if kind not in (
                    "text/html",
                    "text/plain",
                    "text/vnd.wap.wml",
                    "application/xhtml+xml",
                ):
                    return _card("Unsupported content type.")
                text = body.decode("utf-8", "replace")
                if kind != "text/plain":
                    doc = _Text()
                    doc.feed(text)
                    text = " ".join(doc.parts)
                return _card(text or "Empty page.")
        finally:
            conn.close()
    return _card("Too many redirects.")


def _invoke(data):
    # Some first-edition browsers concatenate an ACK and the next Invoke.
    if data[:3] == b"\0\x03\x18" and len(data) >= 6:
        lengthValue = data[5]
        start = 6
        if lengthValue & 128 and len(data) > 6:
            lengthValue = ((lengthValue & 127) << 8) | data[6]
            start = start + 1
        if len(data) == start + lengthValue:
            data = data[start:]
    return data


def _reply(data):
    # WTP Invoke, final segment, no optional transaction information.
    if len(data) < 6 or data[0] & 0xFA != 0x0A:
        return
    tid = bytes([data[1] ^ 128, data[2]])
    result = b"\x16" + tid
    if data[4] == 1:  # WSP ConnectReply, session 1, no extra capabilities or headers
        return result + b"\x02\x01\0\0"
    if data[4] == 5:  # WSP Disconnect
        return b"\x18" + tid
    if data[4] != 0x40:
        return
    lengthValue = data[5]
    start = 6
    if lengthValue & 128:
        if len(data) < 7 or data[6] & 128:
            return
        lengthValue = ((lengthValue & 127) << 7) + data[6]
        start = start + 1
    if not lengthValue or len(data) < start + lengthValue:
        return
    try:
        page = _get(data[start : start + lengthValue].decode("ascii"))
    except (HTTPException, OSError, ValueError, UnicodeError, IndexError, AssertionError):
        page = _card("Could not load this page.")
    return result + page


def _frame(request, data):
    udp = struct.pack("!HHHH", 9201, int.from_bytes(request[34:36], "big"), 8 + len(data), 0) + data
    ipPacket = bytearray(
        struct.pack(
            "!BBHHHBBH", 0x45, 0, 20 + len(udp), int.from_bytes(request[18:20], "big"), 0, 64, 17, 0
        )
        + _ENDPOINTS[4:]
        + _ENDPOINTS[:4]
    )
    total = sum(struct.unpack("!10H", ipPacket))
    while total > 65535:
        total = (total & 65535) + (total >> 16)
    struct.pack_into("!H", ipPacket, 10, total ^ 65535)
    frame = request[6:12] + request[:6] + b"\x08\x00" + ipPacket + udp
    return struct.pack("!I", len(frame)) + frame


class Wap:
    def __init__(self, done):
        self.done = done
        self.requests = Queue(4)
        self.outgoing = Queue(4)
        self.worker = None

    def offer(self, frame):
        if (
            len(frame) < 48
            or frame[12:15] != b"\x08\x00E"
            or frame[23] != 17
            or frame[26:34] != _ENDPOINTS
            or frame[36:38] != b"\x23\xf1"
            or int.from_bytes(frame[20:22], "big") & 0x3FFF
            or int.from_bytes(frame[16:18], "big") != len(frame) - 14
            or int.from_bytes(frame[38:40], "big") != len(frame) - 34
        ):
            return
        if not self.worker:
            self.worker = threading.Thread(target=self._serve, daemon=True)
            self.worker.start()
        try:
            self.requests.put_nowait(frame)
        except Full:
            pass

    def _serve(self):
        key = result = None
        expiry = 0
        while not self.done.is_set():
            try:
                request = self.requests.get(timeout=0.25)
            except Empty:
                continue
            data = _invoke(request[42:])
            if len(data) < 6 or data[0] & 0xFA != 0x0A:
                continue
            # Retransmitted invokes differ only in the RID flag.
            if not data[0] & 1 or key != data[1:] or time.monotonic() > expiry:
                result = _reply(data)
                key, expiry = data[1:], time.monotonic() + 15
            if result and not self.done.is_set():
                try:
                    self.outgoing.put_nowait(_frame(request, result))
                except Full:
                    pass

    def flush(self, channel):
        while True:
            try:
                frame = self.outgoing.get_nowait()
            except Empty:
                return
            channel.sendall(frame)
