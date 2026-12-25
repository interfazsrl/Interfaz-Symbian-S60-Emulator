"""Opt-in Classic Bluetooth discovery and Object Push using the Windows stack."""

import ctypes
import select
import socket
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from uuid import UUID

_LIMIT = 16 * 1024 * 1024
_OBEX_MAX = 4096
_OPP = UUID("00001105-0000-1000-8000-00805f9b34fb").bytes_le
_AF_BTH, _RFCOMM, _SO_BTH_ENCRYPT = 32, 3, 2
_NO_MORE_ITEMS = 259
_inquiryLock = threading.Lock()
_pendingInquiry = None


class BluetoothUnavailableError(OSError):
    """Windows could not open a Classic Bluetooth radio or run an inquiry."""


class _Search(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("authenticated", ctypes.c_int32),
        ("remembered", ctypes.c_int32),
        ("unknown", ctypes.c_int32),
        ("connected", ctypes.c_int32),
        ("inquiry", ctypes.c_int32),
        ("timeout", ctypes.c_ubyte),
        ("radio", ctypes.c_void_p),
    ]


class _Device(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("address", ctypes.c_uint64),
        ("deviceClass", ctypes.c_uint32),
        ("connected", ctypes.c_int32),
        ("remembered", ctypes.c_int32),
        ("authenticated", ctypes.c_int32),
        ("lastSeen", ctypes.c_uint16 * 8),
        ("last_used", ctypes.c_uint16 * 8),
        ("name", ctypes.c_uint16 * 248),
    ]


def _dll(name):
    if sys.platform != "win32":
        raise OSError("Host Bluetooth is unavailable.")
    return ctypes.WinDLL(name, winmode=0x800, use_last_error=True)  # LOAD_LIBRARY_SEARCH_SYSTEM32


def _checkEnd():
    code = ctypes.get_last_error()
    if code != _NO_MORE_ITEMS:
        raise ctypes.WinError(code)


def _devices(api, params):
    first = api.BluetoothFindFirstDevice
    first.argtypes = [ctypes.POINTER(_Search), ctypes.POINTER(_Device)]
    first.restype = ctypes.c_void_p
    advance = api.BluetoothFindNextDevice
    advance.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Device)]
    advance.restype = ctypes.c_int
    close = api.BluetoothFindDeviceClose
    close.argtypes = [ctypes.c_void_p]
    close.restype = ctypes.c_int
    item = _Device(size=ctypes.sizeof(_Device))
    handle = first(ctypes.byref(params), ctypes.byref(item))
    if not handle:
        _checkEnd()
        return []
    found = []
    try:
        while True:
            if 0 < item.address < 1 << 48:
                found.append(item)
            item = _Device(size=ctypes.sizeof(_Device))
            if not advance(handle, ctypes.byref(item)):
                _checkEnd()
                break
    finally:
        close(handle)
    return found


def _name(item):
    name = bytes(item.name).decode("utf-16-le", "replace").partition("\0")[0]
    return (
        "".join(character for character in name if character.isprintable()).strip()
        or "Bluetooth device"
    )


def pairedDevices() -> list[tuple[str, int]]:
    """Read the paired Classic devices cache. No radio inquiry or pairing UI."""
    params = _Search(size=ctypes.sizeof(_Search), authenticated=1)
    found = {
        item.address: _name(item)
        for item in _devices(_dll("bthprops.cpl"), params)
        if item.authenticated
    }

    def pairedDeviceSortKey(pair):
        return pair[0].casefold()

    return sorted(((name, addr) for addr, name in found.items()), key=pairedDeviceSortKey)


def _inquire(api, radio):
    # fIssueInquiry can give *all* known devices the same temporary timestamp.
    # Only the cache before and after the search has individual stLastSeen times.
    flags = dict(
        size=ctypes.sizeof(_Search),
        authenticated=1,
        remembered=1,
        unknown=1,
        connected=1,
        radio=radio,
    )
    cache = _Search(**flags)
    before = {item.address: bytes(item.lastSeen) for item in _devices(api, cache)}
    params = _Search(**flags, inquiry=1, timeout=3)  # 3 x 1.28 seconds.
    try:
        results = _devices(api, params)
    except OSError as error:
        # A concurrent Windows inquiry can briefly occupy the radio.
        if getattr(error, "winerror", None) != 1238:
            raise
        results = _devices(api, params)
    seen = {item.address for item in results}
    # An unpaired device can appear only in the live result set and vanish
    # before the cache is read again. Keep it if it wasn't in the old cache.
    found = {item.address: item for item in results if item.address not in before}
    for item in _devices(api, cache):
        changed = before.get(item.address) != bytes(item.lastSeen)
        if item.connected or (changed and item.address in seen):
            found[item.address] = item
    rows = [
        (_name(item), item.address, item.deviceClass & 0xFFFFFF, bool(item.authenticated))
        for item in found.values()
    ]

    def inquiryResultSortKey(row):
        return row[0].casefold()

    return sorted(rows, key=inquiryResultSortKey)


def _scan():
    try:
        api = _dll("bthprops.cpl")
        first = api.BluetoothFindFirstRadio
        first.argtypes = [ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_void_p)]
        first.restype = ctypes.c_void_p
        finish = api.BluetoothFindRadioClose
        finish.argtypes = [ctypes.c_void_p]
        finish.restype = ctypes.c_int
        close = _dll("kernel32.dll").CloseHandle
        close.argtypes = [ctypes.c_void_p]
        close.restype = ctypes.c_int
        # BLUETOOTH_FIND_RADIO_PARAMS consists of a single DWORD dwSize.
        params = ctypes.c_uint32(ctypes.sizeof(ctypes.c_uint32))
        radio = ctypes.c_void_p()
        search = first(ctypes.byref(params), ctypes.byref(radio))
        if not search:
            raise BluetoothUnavailableError("Turn on Bluetooth on the host.")
        try:
            return _inquire(api, radio.value)
        finally:
            close(radio.value)
            finish(search)
    except BluetoothUnavailableError:
        raise
    except OSError as errorDetails:
        raise BluetoothUnavailableError("Host Bluetooth search failed.") from errorDetails


def discoverDevices() -> list[tuple[str, int, int, bool]]:
    """Return devices seen by a live Classic inquiry or connected to this radio."""
    global _pendingInquiry

    def run(job):
        global _pendingInquiry
        try:
            job.set_result(_scan())
        except Exception as errorDetails:
            job.set_exception(errorDetails)
        finally:
            with _inquiryLock:
                if _pendingInquiry is job:
                    _pendingInquiry = None

    # Name resolution and a busy-radio retry can take longer than the actual
    # inquiry. Leave time for both before the controller's 15 s deadline.
    with _inquiryLock:
        job = _pendingInquiry
        if job is None or job.done():
            job = Future()
            threading.Thread(target=run, args=(job,), daemon=True).start()
            _pendingInquiry = job
    try:
        return list(job.result(timeout=14))
    except TimeoutError as errorDetails:
        raise TimeoutError("Host Bluetooth search timed out.") from errorDetails


def _connect(sock, address):
    # SOCKADDR_BTH in ws2bth.h is packed. A zero channel asks Winsock for
    # Object Push via SDP. Python's Bluetooth tuple only accepts a channel.
    endpoint = struct.pack("<HQ16sI", _AF_BTH, address, _OPP, 0)
    api = _dll("ws2_32.dll")
    connect = api.connect
    connect.argtypes = [ctypes.c_size_t, ctypes.c_char_p, ctypes.c_int]
    connect.restype = ctypes.c_int
    # Require encryption on an existing bond. SO_BTH_AUTHENTICATE could
    # start a new pairing wizard, which is left to Windows Settings.
    sock.setsockopt(_RFCOMM, _SO_BTH_ENCRYPT, 1)
    sock.setblocking(False)
    if connect(sock.fileno(), endpoint, len(endpoint)):
        code = api.WSAGetLastError()
        if code not in (10035, 10036):  # WSAEWOULDBLOCK, WSAEINPROGRESS
            raise ctypes.WinError(code)
        _, ready, failed = select.select([], [sock], [sock], 30)
        if not ready and not failed:
            raise TimeoutError("The Bluetooth device did not respond.")
        code = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
        if code:
            raise ctypes.WinError(code)
        if failed:
            raise OSError("The device could not open Bluetooth Object Push.")


def _response(sock, expected, timeout=60):
    deadline = time.monotonic() + timeout

    def read(count):
        result = bytearray()
        while len(result) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Bluetooth file transfer timed out.")
            sock.settimeout(remaining)
            part = sock.recv(count - len(result))
            if not part:
                raise ConnectionError("The Bluetooth device disconnected.")
            result.extend(part)
        return bytes(result)

    code, length = struct.unpack(">BH", read(3))
    if not 3 <= length <= _OBEX_MAX:
        raise OSError("Invalid Bluetooth response size.")
    if code != expected:
        raise OSError(f"The Bluetooth device refused the transfer (OBEX 0x{code:02X}).")
    return read(length - 3)


def _connectionId(headers):
    """Preserve the optional OBEX Connection ID assigned by the peer."""
    cid = b""
    while headers:
        kind = headers[0] >> 6
        if kind < 2:
            size = int.from_bytes(headers[1:3], "big")
        elif kind == 2:
            size = 2
        else:
            size = 5
        if (kind < 2 and size < 3) or size > len(headers):
            raise OSError("Invalid Bluetooth connection headers.")
        if headers[0] == 0xCB:
            cid = headers[:size]
        headers = headers[size:]
    return cid


def _push(sock, title, data):
    def send(operation, payload):
        sock.settimeout(30)
        sock.sendall(struct.pack(">BH", operation, len(payload) + 3) + payload)

    send(0x80, struct.pack(">BBH", 0x10, 0, _OBEX_MAX))
    reply = _response(sock, 0xA0)
    if len(reply) < 4 or int.from_bytes(reply[2:4], "big") < 255:
        raise OSError("Invalid Bluetooth Object Push handshake.")
    maximum = min(_OBEX_MAX, int.from_bytes(reply[2:4], "big"))
    cid = _connectionId(reply[4:])
    headers = (
        cid + struct.pack(">BH", 1, len(title) + 3) + title + struct.pack(">BI", 0xC3, len(data))
    )
    offset = 0
    while True:
        chunk = data[offset : offset + maximum - len(headers) - 6]
        offset = offset + len(chunk)
        final = offset == len(data)
        if final:
            bodyHeader = 0x49
        else:
            bodyHeader = 0x48
        body = struct.pack(">BH", bodyHeader, len(chunk) + 3) + chunk
        if final:
            operationCode = 0x82
        else:
            operationCode = 0x02
        send(operationCode, headers + body)
        if final:
            expectedResponse = 0xA0
        else:
            expectedResponse = 0x90
        _response(sock, expectedResponse)
        if final:
            break
        headers = cid
    try:
        send(0x81, cid)
        _response(sock, 0xA0, timeout=2)
    except OSError:
        # Some receivers close immediately after confirming the final PUT.
        pass


def sendFile(address: int, name: str, data: bytes) -> None:
    """Send one explicitly selected file to an existing Windows pairing."""
    if type(address) is not int or not 0 < address < 1 << 48:
        raise ValueError("Select a paired Bluetooth device.")
    if (
        not isinstance(name, str)
        or not name.strip()
        or name in (".", "..")
        or any(character in "/\\:\0" or not character.isprintable() for character in name)
    ):
        raise ValueError("Use a file name without a path.")
    title = (name + "\0").encode("utf-16-be")
    if len(title) > 222:
        raise ValueError("The file name is too long for Bluetooth transfer.")
    if not isinstance(data, bytes) or len(data) > _LIMIT:
        raise ValueError("Choose a file up to 16 MB.")
    if not any(addr == address for _, addr in pairedDevices()):
        raise OSError("Pair this device on the host first.")
    with socket.socket(_AF_BTH, socket.SOCK_STREAM, _RFCOMM) as sock:
        _connect(sock, address)
        _push(sock, title, data)


def receiveFile() -> None:
    """Open the interactive Windows receive wizard only on user request."""
    getdir = _dll("kernel32.dll").GetSystemDirectoryW
    getdir.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
    getdir.restype = ctypes.c_uint
    path = ctypes.create_unicode_buffer(32768)
    if not 0 < getdir(path, len(path)) < len(path):
        raise OSError("Host Bluetooth file transfer is unavailable.")
    subprocess.Popen([str(Path(path.value) / "fsquirt.exe"), "-receive"])
