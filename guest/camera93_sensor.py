"""Publish live viewfinder frames only to the current N93 camera's RChunk."""
import base64
import ctypes
import errno
import mmap
import os
import stat
import struct
import threading
import time


# See camera93_sensor.h. The guest allocator may scatter the pages in RAM.
TAG = b'IFZ.N93.CAMERA.1'
PAGE, HEADER = 4096, 64
DATA = PAGE - HEADER
PIXELS, MAX_JPEG = 320 * 240 * 2, 256 * 1024
COUNT = (PIXELS + MAX_JPEG + DATA - 1) // DATA
IDENTITY = struct.Struct('<16sIIII')
CONTROL = struct.Struct('<IIIII')  # open, busy, demand, sequence, JPEG bytes


def _convert(data):
    from PyQt6 import QtCore, QtGui

    if not isinstance(data, str) or len(data) > 4 * ((MAX_JPEG + 2) // 3):
        raise ValueError('Unexpected N93 sensor frame size.')
    jpeg = base64.b64decode(data, validate=True)
    if not 0 < len(jpeg) <= MAX_JPEG:
        raise ValueError('Invalid JPEG size.')
    source = QtCore.QBuffer()
    source.setData(jpeg)
    source.open(QtCore.QIODevice.OpenModeFlag.ReadOnly)
    reader = QtGui.QImageReader(source, b'jpeg')
    if reader.size() != QtCore.QSize(640, 480):
        raise ValueError('Expected a 640 x 480 sensor.')
    reader.setScaledSize(QtCore.QSize(320, 240))
    img = reader.read().convertToFormat(QtGui.QImage.Format.Format_RGB16)
    if img.isNull() or img.sizeInBytes() != PIXELS:
        raise ValueError('Could not decode the sensor frame.')
    return bytes(img.constBits().asarray(PIXELS)) + jpeg


def _ranges(ram, fd):
    # Skip unmapped guest RAM. Reading it would allocate empty tmpfs pages.
    offset = 0
    while offset < len(ram):
        try:
            begin = os.lseek(fd, offset, os.SEEK_DATA)
            offset = os.lseek(fd, begin, os.SEEK_HOLE)
        except OSError as error:
            if error.errno == errno.ENXIO:
                break
            raise
        yield begin, offset


def _pages(ram, fd):
    """Only complete, unambiguous chunks of this protocol may receive a frame."""
    groups = {}
    for start, end in _ranges(ram, fd):
        starts = ram[start:end:PAGE]
        page = starts.find(TAG[:1])
        while page >= 0:
            offset = start + page * PAGE
            magic, token, owner, index, count = IDENTITY.unpack_from(ram, offset)
            if magic == TAG and token and index < COUNT and count == COUNT:
                pages = groups.setdefault((token, owner), {})
                pages[index] = offset if index not in pages else None
            page = starts.find(TAG[:1], page + 1)
    for (token, owner), pages in groups.items():
        if len(pages) == COUNT and None not in pages.values():
            yield [(pages[i], IDENTITY.pack(TAG, token, owner, i, COUNT)) for i in range(COUNT)]


class Camera93Sensor:
    def __init__(self, ram):
        self.lock = threading.Lock()
        self.slots = None
        self.prior = {}
        self.next_scan = 0
        self.last_active = 0
        # A writer may enter only while the matching camera handle is open.
        self.cas = getattr(ctypes.CDLL('libatomic.so.1'), '__atomic_compare_exchange_8')
        self.cas.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint64,
                             ctypes.c_bool, ctypes.c_int, ctypes.c_int)
        self.cas.restype = ctypes.c_bool
        fd = os.open(ram, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size % PAGE or info.st_size < PAGE * COUNT:
                raise ValueError('Invalid camera RAM backing.')
            self.ram = mmap.mmap(fd, 0, access=mmap.ACCESS_WRITE)
            self.fd = fd
        except BaseException:
            os.close(fd)
            raise

    def _swap(self, base, expected, new):
        word = ctypes.c_uint64.from_buffer(self.ram, base + IDENTITY.size)
        # Sequentially consistent compare/exchange on the aligned open/busy pair.
        return self.cas(ctypes.byref(word), ctypes.byref(ctypes.c_uint64(expected)), new, False, 5, 5)

    def _ready(self, slots, prior):
        base, header = slots[0]
        if self.ram[base:base + IDENTITY.size] != header:
            return False
        token = IDENTITY.unpack(header)[1]
        armed, busy, demand, _, _ = CONTROL.unpack_from(self.ram, base + IDENTITY.size)
        if armed != token or busy:
            return False
        # Stale pages (e.g. after a process exit) never advance their demand.
        key = (base, header)
        prior[key] = demand
        return demand and demand != self.prior.get(key, demand)

    def _find_reader(self):
        now = time.monotonic()
        if self.slots and now - self.last_active >= 1:
            self.slots = None
        if not self.slots and now < self.next_scan:
            return False
        prior = {}
        candidates = [self.slots] if self.slots else _pages(self.ram, self.fd)
        for slots in candidates:
            if self._ready(slots, prior):
                self.slots = slots
                self.last_active = now
                self.prior = prior
                return True
        if not prior:
            self.slots = None
        self.next_scan = now + (0.1 if prior else 0.4)
        self.prior = prior
        return False

    def _write(self, frame):
        base, header = self.slots[0]
        token = IDENTITY.unpack(header)[1]
        busy = token << 32
        if any(self.ram[p:p + IDENTITY.size] != tag for p, tag in self.slots):
            return False
        if not self._swap(base, token, token | busy):
            return False
        try:
            _, _, _, sequence, old_size = CONTROL.unpack_from(self.ram, base + IDENTITY.size)
            # A revoked or partial transfer must not present as the previous frame.
            struct.pack_into('<I', self.ram, base + 44, 0)
            size = len(frame) - PIXELS if frame else 0
            # Stop sharing clears the previous frame. Also erase any longer JPEG's tail.
            payload = frame.ljust(PIXELS + min(old_size, MAX_JPEG), b'\0')
            for i, start in enumerate(range(0, len(payload), DATA)):
                offset, tag = self.slots[i]
                if (self.ram[offset:offset + IDENTITY.size] != tag or
                        CONTROL.unpack_from(self.ram, base + IDENTITY.size)[:2] != (token, token)):
                    return False
                part = payload[start:start + DATA]
                self.ram[offset + HEADER:offset + HEADER + len(part)] = part
            if CONTROL.unpack_from(self.ram, base + IDENTITY.size)[:2] != (token, token):
                return False
            sequence = ((sequence + 1) & 0xffffffff or 1) if frame else 0
            struct.pack_into('<II', self.ram, base + 44, sequence, size)
            return True
        finally:
            if self.ram[base:base + IDENTITY.size] == header and not self._swap(base, token | busy, token):
                self._swap(base, busy, 0)  # guest closed while the host was writing

    def requesting(self):
        """Only advancing viewfinder reads can request the PC camera."""
        with self.lock:
            if self.ram.closed:
                return False
            # A normal publish has already observed this reader. Avoid
            # consuming its next request when a frame is on the way.
            if self.slots and time.monotonic() - self.last_active < 0.4:
                return True
            return self._find_reader()

    def publish(self, data):
        with self.lock:
            if self.ram.closed:
                return False
            if not data:
                return self._write(b'') if self.slots else False
            if not self._find_reader():
                return False
            return self._write(_convert(data))

    def cleanup(self):
        with self.lock:
            if not self.ram.closed:
                if self.slots:
                    self._write(b'')
                self.ram.close()
                os.close(self.fd)
