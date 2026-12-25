"""Portable motion JPEG / PCM capture using the Qt JPEG encoder and RIFF."""

import struct
import wave
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen

from .audio import FRAME, RATE

FPS = 30
# Keep each segment readable by AVI 1.0 players and bound index memory.
SEGMENT_BYTES = 1900 * 1024**2
INDEX_BYTES = 8 * 1024**2


def screenSize(image, turns):
    size = image.width(), image.height()
    if turns % 2:
        return size[::-1]
    else:
        return size


def render(size, image, turns, point, gravity):
    """Rotate LCD and digitizer together. Keep the output canvas fixed on slide changes."""
    width, height = size
    result = QImage(width, height, QImage.Format_RGB32)
    result.fill(Qt.black)
    imageWidth, imageHeight = image.width(), image.height()
    screenWidth, screenHeight = screenSize(image, turns)
    scale = min(width / screenWidth, height / screenHeight)
    with QPainter(result) as painter:
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        painter.save()
        painter.translate(width / 2, height / 2)
        painter.rotate(90 * turns)
        painter.scale(scale, scale)
        painter.translate(-imageWidth / 2, -imageHeight / 2)
        painter.drawImage(0, 0, image)
        if point is not None:
            painter.setClipRect(QRectF(0, 0, imageWidth, imageHeight))
            position = QPointF(
                point[0] * (imageWidth - 1) / 32767, point[1] * (imageHeight - 1) / 32767
            )
            radius = max(6.0, min(imageWidth, imageHeight) * 0.045)
            painter.setPen(QPen(QColor(255, 255, 255, 202), max(1.0, radius / 8)))
            painter.setBrush(QColor(255, 95, 24, 115))
            painter.drawEllipse(position, radius, radius)
        painter.restore()
        if gravity is not None and any(gravity):
            # A dot in a small fixed ring indicates roll. Its distance from
            # centre reflects tilt, and face-down uses a hollow dot.
            positionX, positionY, positionZ = gravity
            radius = max(7.0, min(width, height) * 0.037)
            center = QPointF(width - 1.65 * radius, 1.65 * radius)
            painter.setPen(QPen(QColor(255, 255, 255, 155), 1.0))
            painter.setBrush(QColor(20, 20, 20, 90))
            painter.drawEllipse(center, radius, radius)
            dot = center + QPointF(-positionX, positionY) * (radius * 0.00068)
            if positionZ >= 0:
                painter.setBrush(QColor(255, 99, 32, 215))
            else:
                painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(dot, 0.23 * radius, 0.23 * radius)
    return result


def jpeg(image):
    data = QByteArray()
    bufferData = QBuffer(data)
    if not bufferData.open(QIODevice.WriteOnly) or not image.save(bufferData, "JPEG", 88):
        raise OSError("JPEG encoding failed.")
    bufferData.close()
    return bytes(data)


def _chunk(name, data):
    if len(data) % 2:
        paddingByte = b"\0"
    else:
        paddingByte = b""
    return struct.pack("<4sI", name, len(data)) + data + paddingByte


def _list(name, data):
    return _chunk(b"LIST", name + data)


class _Avi:
    """One indexed AVI segment. Header sizes are patched only at finalization."""

    def __init__(self, path, size, sound):
        self.size = size
        self.sound = sound
        self.frames = self.samples = 0
        self.index = bytearray()
        self.file = path.open("xb")
        try:
            self.file.write(self._header(0, 0))
            self.origin = self.file.tell() - 4
        except Exception:
            self.file.close()
            raise

    def _header(self, total, movi):
        width, height = self.size
        pixels = width * height * 3
        if self.sound:
            audioFlag = 0x100
        else:
            audioFlag = 0
        flags = 0x10 | audioFlag
        if self.sound:
            streamCount = 2
        else:
            streamCount = 1
        main = struct.pack(
            "<14I",
            round(1e6 / FPS),
            0,
            0,
            flags,
            self.frames,
            0,
            streamCount,
            pixels,
            width,
            height,
            0,
            0,
            0,
            0,
        )
        stream = struct.Struct("<4s4sIHH8I4h")
        video = stream.pack(
            b"vids",
            b"MJPG",
            0,
            0,
            0,
            0,
            1,
            FPS,
            0,
            self.frames,
            pixels,
            0xFFFFFFFF,
            0,
            0,
            0,
            width,
            height,
        )
        bitmap = struct.pack("<IiiHH4sIiiII", 40, width, height, 1, 24, b"MJPG", pixels, 0, 0, 0, 0)
        info = _chunk(b"avih", main) + _list(
            b"strl", _chunk(b"strh", video) + _chunk(b"strf", bitmap)
        )
        if self.sound:
            audio = stream.pack(
                b"auds",
                b"",
                0,
                0,
                0,
                0,
                FRAME,
                RATE * FRAME,
                0,
                self.samples,
                32768,
                0xFFFFFFFF,
                FRAME,
                0,
                0,
                0,
                0,
            )
            pcm = struct.pack("<HHIIHHH", 1, 2, RATE, RATE * FRAME, FRAME, 16, 0)
            info = info + _list(b"strl", _chunk(b"strh", audio) + _chunk(b"strf", pcm))
        return (
            b"RIFF"
            + struct.pack("<I", total)
            + b"AVI "
            + _list(b"hdrl", info)
            + b"LIST"
            + struct.pack("<I", movi)
            + b"movi"
        )

    def _write(self, tag, data):
        offset = self.file.tell() - self.origin
        self.file.write(_chunk(tag, data))
        if data:
            keyFrameFlag = 0x10
        else:
            keyFrameFlag = 0
        self.index.extend(struct.pack("<4sIII", tag, keyFrameFlag, offset, len(data)))

    def picture(self, data):
        self._write(b"00dc", data)
        self.frames = self.frames + 1

    def audio(self, data):
        self._write(b"01wb", data)
        self.samples = self.samples + len(data) // FRAME

    def full(self):
        return self.file.tell() >= SEGMENT_BYTES or len(self.index) >= INDEX_BYTES

    def close(self):
        with self.file as outputFile:
            movi = outputFile.tell() - self.origin
            outputFile.write(_chunk(b"idx1", self.index))
            total = outputFile.tell() - 8
            outputFile.seek(0)
            outputFile.write(self._header(total, movi))


class Media:
    """One phone clock. Preserve silence omitted by the engine without stretching the sound."""

    def __init__(self, folder, size, sound):
        self.folder = Path(folder)
        self.size = size
        self.sound = sound
        self.frames = self.samples = self.part = 0
        self.pending = bytearray()
        self.previous = self.encoded = self.file = None
        self._open()

    def _open(self):
        self.part = self.part + 1
        if self.part == 1:
            suffix = ""
        else:
            suffix = f"-{self.part:03d}"
        if self.size:
            self.file = _Avi(self.folder / f"Screen{suffix}.avi", self.size, self.sound)
        elif self.sound:
            self.file = wave.open(str(self.folder / f"Audio{suffix}.wav"), "wb")
            self.file.setparams((2, 2, RATE, 0, "NONE", "not compressed"))

    def _writeAudio(self, end):
        while self.samples < end:
            count = min(8192, end - self.samples)
            data = bytes(self.pending[: count * FRAME]).ljust(count * FRAME, b"\0")
            del self.pending[: count * FRAME]
            if self.size:
                self.file.audio(data)
            else:
                if self.file.tell() * FRAME >= SEGMENT_BYTES:
                    self.file.close()
                    self._open()
                self.file.writeframesraw(data)
            self.samples = self.samples + count

    def audio(self, timestamp, pcm):
        start = round(timestamp * RATE) - len(pcm) // FRAME
        # The guest skips silent packets. Align a new burst after a gap, but
        # avoid injecting silence into continuous playback because of SSH jitter.
        if start - self.samples - len(self.pending) // FRAME > RATE // 16:
            self._writeAudio(start)
        self.pending.extend(pcm)
        del self.pending[: -FRAME * RATE // 2]

    def _frame(self, changed):
        if self.file.full():
            if self.sound:
                self._writeAudio(self.frames * RATE // FPS)
            self.file.close()
            self._open()
        # A zero-length AVI video chunk repeats the last frame. Refresh at
        # least once per second so a static menu is inexpensive and seekable.
        if changed or self.file.frames % FPS == 0:
            pictureData = self.encoded
        else:
            pictureData = b""
        self.file.picture(pictureData)
        self.frames = self.frames + 1

    def tick(self, timestamp, image=None, turns=0, point=None, gravity=None):
        if self.size and image is not None:
            target = int(timestamp * FPS)
            if self.frames <= target:
                if self.encoded is not None:
                    while self.frames < target:
                        self._frame(False)
                signature = image.cacheKey(), turns, point, gravity
                changed = signature != self.previous
                if changed:
                    self.encoded = jpeg(render(self.size, image, turns, point, gravity))
                    self.previous = signature
                self._frame(changed)
        if self.sound:
            self._writeAudio(round((timestamp - 0.15) * RATE))

    def close(self, timestamp):
        if self.file is None:
            return
        try:
            if self.size and self.encoded is not None:
                while self.frames < round(timestamp * FPS):
                    self._frame(False)
            if self.sound:
                if self.size:
                    self._writeAudio(self.frames * RATE // FPS)
                else:
                    self._writeAudio(round(timestamp * RATE))
        finally:
            self.file.close()
