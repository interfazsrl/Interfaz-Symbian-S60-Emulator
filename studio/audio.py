"""Play the phone's PCM on the host's default output without capturing input."""

import logging
import os
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

RATE = 44100
FRAME = 4
DEFAULT_BUFFER_MS = 100
BUFFER = RATE * DEFAULT_BUFFER_MS // 1000 * FRAME
LIMIT = 2 * BUFFER


def _sink(parent):
    if os.name == "nt":
        os.environ.setdefault("QT_MEDIA_BACKEND", "windows")
    from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices

    device = QMediaDevices.defaultAudioOutput()
    audioFormat = QAudioFormat()
    audioFormat.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    audioFormat.setSampleRate(RATE)
    audioFormat.setChannelCount(2)
    if device.isNull() or not device.isFormatSupported(audioFormat):
        raise RuntimeError("No compatible audio output. Check the host playback device.")
    return QAudioSink(device, audioFormat, parent)


class PhoneAudio(QObject):
    """Bound latency while the UI or SSH reader is busy.

    Only submit runs on the SSH thread. Qt audio objects live on the GUI thread
    and are created lazily on the first non-silent packet of a phone session.
    """

    wake = Signal()
    samples = Signal(float, bytes)

    def __init__(self, runner):
        super().__init__(runner)
        self.runner = runner
        self.lock = threading.Lock()
        self.pending = bytearray()
        self.volume = 100
        self.bufferMs = DEFAULT_BUFFER_MS
        self.bufferBytes = BUFFER
        self.awake = False
        self.closed = False
        self.sink = None
        self.output = None
        self.last = self.retry = 0
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(8)
        self.timer.timeout.connect(self._pump)
        self.wake.connect(self._pump, Qt.QueuedConnection)
        runner.finished.connect(self.close)

    def configure(self, volume, bufferMs):
        """Adjust only this phone's playback, on the GUI thread."""
        if type(volume) is not int or not 0 <= volume <= 100:
            raise ValueError("Choose a volume from 0 to 100%.")
        if type(bufferMs) is not int or not 20 <= bufferMs <= 500:
            raise ValueError("Choose an audio buffer from 20 to 500 ms.")
        with self.lock:
            if self.closed:
                return
            resize = self.bufferMs != bufferMs
            self.volume = volume
            self.bufferMs = bufferMs
            self.bufferBytes = RATE * bufferMs // 1000 * FRAME
            if not volume:
                self.pending.clear()
            elif resize:
                del self.pending[: -2 * self.bufferBytes]
            if not volume or resize:
                self.awake = bool(self.pending)
        if not volume or resize:
            # Qt accepts a new buffer size only before start(). The next
            # packet opens the replacement sink if playback is currently idle.
            self._release()
            if volume and self.awake:
                self._pump()
        elif self.sink is not None:
            self.sink.setVolume(volume / 100)

    def stats(self):
        """Estimate queue duration on the GUI thread, including the host sink."""
        with self.lock:
            queued = len(self.pending)
        if self.sink is not None:
            queued = queued + max(0, self.sink.bufferSize() - self.sink.bytesFree())
        return dict(
            volume=self.volume,
            buffer_ms=self.bufferMs,
            queued_ms=round(1000 * queued / (RATE * FRAME)),
            active=self.sink is not None,
        )

    def submit(self, pcm):
        if not pcm or len(pcm) % FRAME or len(pcm) > 32768:
            raise ValueError("Invalid stereo PCM.")
        # The recorder takes only this phone's sound, before the playback
        # volume or output-device state can alter it.
        if not self.closed:
            self.samples.emit(time.monotonic(), pcm)
        with self.lock:
            if self.closed or not self.volume or time.monotonic() < self.retry:
                return
            self.pending.extend(pcm)
            limit = 2 * self.bufferBytes
            if len(self.pending) > limit:
                del self.pending[:-limit]
            if self.awake:
                return
            self.awake = True
        self.wake.emit()

    @Slot()
    def _pump(self):
        if self.closed or not self.awake:
            return
        try:
            if self.sink is None:
                self.sink = _sink(self)
                self.sink.setBufferSize(self.bufferBytes)
                self.sink.setVolume(self.volume / 100)
                self.output = self.sink.start()
                if self.output is None:
                    raise RuntimeError("Could not open the host audio output.")
                self.timer.start()
            state = self.sink.state()
            if state == type(state).StoppedState:
                raise RuntimeError("Audio output was disconnected.")
            space = self.sink.bytesFree()
            space = space - space % FRAME
            with self.lock:
                if self.pending:
                    if not space:
                        return
                    sent = self.output.write(bytes(self.pending[:space]))
                    if sent < 0 or sent % FRAME:
                        raise RuntimeError("Could not play phone audio.")
                    del self.pending[:sent]
                    self.last = time.monotonic()
                    return
                if time.monotonic() - self.last < 1:
                    return
                self.awake = False
        except (ImportError, OSError, RuntimeError) as error:
            logging.warning("Phone sound: %s", error)
            self.runner.message.emit("Phone sound unavailable. Check the host playback device.")
            with self.lock:
                self.retry = time.monotonic() + 5
                self.awake = False
                self.pending.clear()
        self._release()

    def _release(self):
        self.timer.stop()
        if self.sink is not None:
            self.sink.reset()
            self.sink.deleteLater()
            self.sink = self.output = None

    @Slot()
    def close(self):
        with self.lock:
            self.closed = True
            self.pending.clear()
        self._release()
