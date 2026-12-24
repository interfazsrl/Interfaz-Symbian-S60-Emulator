"""Portable motion JPEG / PCM capture using the Qt JPEG encoder and RIFF."""
from pathlib import Path
import struct
import wave

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen

from .audio import FRAME, RATE

FPS = 30
# Keep each segment readable by AVI 1.0 players and bound index memory.
SEGMENT_BYTES = 1900 * 1024**2
INDEX_BYTES = 8 * 1024**2


def screen_size(image, turns):
    size = image.width(), image.height()
    return size[::-1] if turns % 2 else size


def render(size, image, turns, point, gravity):
    """Rotate LCD and digitizer together. Keep the output canvas fixed on slide changes."""
    w, h = size
    result = QImage(w, h, QImage.Format_RGB32)
    result.fill(Qt.black)
    iw, ih = image.width(), image.height()
    sw, sh = screen_size(image, turns)
    scale = min(w / sw, h / sh)
    with QPainter(result) as painter:
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        painter.save()
        painter.translate(w / 2, h / 2)
        painter.rotate(90 * turns)
        painter.scale(scale, scale)
        painter.translate(-iw / 2, -ih / 2)
        painter.drawImage(0, 0, image)
        if point is not None:
            painter.setClipRect(QRectF(0, 0, iw, ih))
            pos = QPointF(point[0] * (iw - 1) / 32767, point[1] * (ih - 1) / 32767)
            radius = max(6., min(iw, ih) * .045)
            painter.setPen(QPen(QColor(255, 255, 255, 202), max(1., radius / 8)))
            painter.setBrush(QColor(255, 95, 24, 115))
            painter.drawEllipse(pos, radius, radius)
        painter.restore()
        if gravity is not None and any(gravity):
            # A dot in a small fixed ring indicates roll. Its distance from
            # centre reflects tilt, and face-down uses a hollow dot.
            x, y, z = gravity
            radius = max(7., min(w, h) * .037)
            center = QPointF(w - 1.65 * radius, 1.65 * radius)
            painter.setPen(QPen(QColor(255, 255, 255, 155), 1.))
            painter.setBrush(QColor(20, 20, 20, 90))
            painter.drawEllipse(center, radius, radius)
            dot = center + QPointF(-x, y) * (radius * .00068)
            painter.setBrush(QColor(255, 99, 32, 215) if z >= 0 else Qt.NoBrush)
            painter.drawEllipse(dot, .23 * radius, .23 * radius)
    return result


def jpeg(image):
    data = QByteArray()
    buf = QBuffer(data)
    if not buf.open(QIODevice.WriteOnly) or not image.save(buf, 'JPEG', 88):
        raise OSError('JPEG encoding failed.')
    buf.close()
    return bytes(data)


def _chunk(name, data):
    return struct.pack('<4sI', name, len(data)) + data + (b'\0' if len(data) % 2 else b'')


def _list(name, data):
    return _chunk(b'LIST', name + data)


class _Avi:
    """One indexed AVI segment. Header sizes are patched only at finalization."""
    def __init__(self, path, size, sound):
        self.size = size
        self.sound = sound
        self.frames = self.samples = 0
        self.index = bytearray()
        self.file = path.open('xb')
        try:
            self.file.write(self._header(0, 0))
            self.origin = self.file.tell() - 4
        except Exception:
            self.file.close()
            raise

    def _header(self, total, movi):
        w, h = self.size
        pixels = w * h * 3
        flags = 0x10 | (0x100 if self.sound else 0)
        main = struct.pack('<14I', round(1e6 / FPS), 0, 0, flags, self.frames, 0,
                           2 if self.sound else 1, pixels, w, h, 0, 0, 0, 0)
        stream = struct.Struct('<4s4sIHH8I4h')
        video = stream.pack(b'vids', b'MJPG', 0, 0, 0, 0, 1, FPS, 0, self.frames, pixels,
                            0xffffffff, 0, 0, 0, w, h)
        bitmap = struct.pack('<IiiHH4sIiiII', 40, w, h, 1, 24, b'MJPG', pixels, 0, 0, 0, 0)
        info = _chunk(b'avih', main) + _list(b'strl', _chunk(b'strh', video) + _chunk(b'strf', bitmap))
        if self.sound:
            audio = stream.pack(b'auds', b'', 0, 0, 0, 0, FRAME, RATE * FRAME, 0, self.samples,
                                32768, 0xffffffff, FRAME, 0, 0, 0, 0)
            pcm = struct.pack('<HHIIHHH', 1, 2, RATE, RATE * FRAME, FRAME, 16, 0)
            info += _list(b'strl', _chunk(b'strh', audio) + _chunk(b'strf', pcm))
        return (b'RIFF' + struct.pack('<I', total) + b'AVI ' + _list(b'hdrl', info)
                + b'LIST' + struct.pack('<I', movi) + b'movi')

    def _write(self, tag, data):
        offset = self.file.tell() - self.origin
        self.file.write(_chunk(tag, data))
        self.index.extend(struct.pack('<4sIII', tag, 0x10 if data else 0, offset, len(data)))

    def picture(self, data):
        self._write(b'00dc', data)
        self.frames += 1

    def audio(self, data):
        self._write(b'01wb', data)
        self.samples += len(data) // FRAME

    def full(self):
        return self.file.tell() >= SEGMENT_BYTES or len(self.index) >= INDEX_BYTES

    def close(self):
        with self.file as f:
            movi = f.tell() - self.origin
            f.write(_chunk(b'idx1', self.index))
            total = f.tell() - 8
            f.seek(0)
            f.write(self._header(total, movi))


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
        self.part += 1
        suffix = '' if self.part == 1 else f'-{self.part:03d}'
        if self.size:
            self.file = _Avi(self.folder / f'Screen{suffix}.avi', self.size, self.sound)
        elif self.sound:
            self.file = wave.open(str(self.folder / f'Audio{suffix}.wav'), 'wb')
            self.file.setparams((2, 2, RATE, 0, 'NONE', 'not compressed'))

    def _write_audio(self, end):
        while self.samples < end:
            count = min(8192, end - self.samples)
            data = bytes(self.pending[:count * FRAME]).ljust(count * FRAME, b'\0')
            del self.pending[:count * FRAME]
            if self.size:
                self.file.audio(data)
            else:
                if self.file.tell() * FRAME >= SEGMENT_BYTES:
                    self.file.close()
                    self._open()
                self.file.writeframesraw(data)
            self.samples += count

    def audio(self, at, pcm):
        start = round(at * RATE) - len(pcm) // FRAME
        # The guest skips silent packets. Align a new burst after a gap, but
        # avoid injecting silence into continuous playback because of SSH jitter.
        if start - self.samples - len(self.pending) // FRAME > RATE // 16:
            self._write_audio(start)
        self.pending.extend(pcm)
        del self.pending[:-FRAME * RATE // 2]

    def _frame(self, changed):
        if self.file.full():
            if self.sound:
                self._write_audio(self.frames * RATE // FPS)
            self.file.close()
            self._open()
        # A zero-length AVI video chunk repeats the last frame. Refresh at
        # least once per second so a static menu is inexpensive and seekable.
        self.file.picture(self.encoded if changed or self.file.frames % FPS == 0 else b'')
        self.frames += 1

    def tick(self, at, image=None, turns=0, point=None, gravity=None):
        if self.size and image is not None:
            target = int(at * FPS)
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
            self._write_audio(round((at - .15) * RATE))

    def close(self, at):
        if self.file is None:
            return
        try:
            if self.size and self.encoded is not None:
                while self.frames < round(at * FPS):
                    self._frame(False)
            if self.sound:
                self._write_audio(self.frames * RATE // FPS if self.size else round(at * RATE))
        finally:
            self.file.close()
