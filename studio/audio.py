"""Play the phone's PCM on the Windows default output without capturing input."""
import logging
import os
import threading
import time

from PySide6.QtCore import QObject, QTimer, Qt, Signal, Slot

RATE = 44100
FRAME = 4
BUFFER = RATE * FRAME // 10
LIMIT = 2 * BUFFER


def _sink(parent):
    if os.name == 'nt':
        os.environ.setdefault('QT_MEDIA_BACKEND', 'windows')
    from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
    device = QMediaDevices.defaultAudioOutput()
    fmt = QAudioFormat()
    fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    fmt.setSampleRate(RATE)
    fmt.setChannelCount(2)
    if device.isNull() or not device.isFormatSupported(fmt):
        raise RuntimeError('No compatible audio output. Check the host playback device.')
    sink = QAudioSink(device, fmt, parent)
    sink.setBufferSize(BUFFER)
    return sink


class PhoneAudio(QObject):
    """Bound latency while the UI or SSH reader is busy.

    Only submit runs on the SSH thread. Qt audio objects live on the GUI thread
    and are created lazily on the first non-silent packet of a phone session.
    """
    wake = Signal()

    def __init__(self, runner):
        super().__init__(runner)
        self.runner = runner
        self.lock = threading.Lock()
        self.pending = bytearray()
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

    def submit(self, pcm):
        if not pcm or len(pcm) % FRAME or len(pcm) > 32768:
            raise ValueError('Invalid stereo PCM.')
        with self.lock:
            if self.closed or time.monotonic() < self.retry:
                return
            self.pending.extend(pcm)
            if len(self.pending) > LIMIT:
                del self.pending[:-LIMIT]
            if self.awake:
                return
            self.awake = True
        self.wake.emit()

    @Slot()
    def _pump(self):
        if self.closed:
            return
        try:
            if self.sink is None:
                self.sink = _sink(self)
                self.output = self.sink.start()
                if self.output is None:
                    raise RuntimeError('Could not open the host audio output.')
                self.timer.start()
            state = self.sink.state()
            if state == type(state).StoppedState:
                raise RuntimeError('Audio output was disconnected.')
            space = self.sink.bytesFree()
            space -= space % FRAME
            with self.lock:
                if self.pending:
                    if not space:
                        return
                    sent = self.output.write(bytes(self.pending[:space]))
                    if sent < 0 or sent % FRAME:
                        raise RuntimeError('Could not play phone audio.')
                    del self.pending[:sent]
                    self.last = time.monotonic()
                    return
                if time.monotonic() - self.last < 1:
                    return
                self.awake = False
        except (ImportError, OSError, RuntimeError) as error:
            logging.warning('Phone sound: %s', error)
            self.runner.message.emit('Phone sound unavailable. Check the host playback device.')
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
