"""Forward the sound device's live stereo PCM. No recording or speaker in the VM."""
import os
from collections import deque
from pathlib import Path
import select
import struct
import sys
import tempfile
import threading
import time

RATE = 44100
FRAME = 4
CHUNK = 8192
# QEMU's fixed-layout WAV backend writes a header with zero lengths until exit.
FORMAT = struct.pack('<4sIHHIIHH4s', b'fmt ', 16, 1, 2, RATE, RATE*FRAME, FRAME, 16, b'data')


class PhoneSound:
    """Keep the phone's clock running even if the UI or SSH stalls."""
    sample_rate = RATE

    def __init__(self):
        self.temp = None
        self.fd = None
        self.worker = self.timer = None
        self.done = threading.Event()
        self.queue = deque(maxlen=8)
        self.pending = bytearray()
        self.header = True
        self.trailing = 0

    def open_pipe(self, tones=None):
        if self.fd is None:
            self.tones = tones
            self.header = tones is None
            self.temp = tempfile.TemporaryDirectory(prefix='studio-sound-', dir='/dev/shm')
            self.path = Path(self.temp.name) / 'pcm'
            os.mkfifo(self.path, 0o600)
            # Open both ends before QEMU starts so a silent device never waits.
            self.fd = os.open(self.path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
            self.worker = threading.Thread(target=self._read, name='phone-sound', daemon=True)
            self.worker.start()
        return str(self.path)

    @property
    def driver(self):
        return 'wav,out.frequency=44100,out.channels=2,out.format=s16,path=' + self.open_pipe()

    def start(self):
        if self.fd is None:
            return
        from PyQt6.QtCore import QTimer, Qt
        # Serialize audio and display packets on one Qt thread.
        self.timer = QTimer()
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.drain)
        self.timer.start(12)

    def consume(self, data):
        self.pending.extend(data)
        if self.header:
            if len(self.pending) < 44:
                return
            if (self.pending[:4] != b'RIFF' or self.pending[8:12] != b'WAVE'
                    or self.pending[12:40] != FORMAT):
                raise ValueError('Unexpected sound device output.')
            del self.pending[:44]
            self.header = False
        while len(self.pending) >= FRAME:
            size = min(CHUNK, len(self.pending) // FRAME * FRAME)
            block = self.pending[:size]
            del self.pending[:size]
            # Do not keep the Windows mixer awake for a silent phone. Include
            # a short tail so the final samples are played before the sink idles.
            if block.count(0) == size:
                if self.trailing <= 0:
                    continue
                self.trailing -= size
            else:
                self.trailing = RATE*FRAME // 10
            # Width and height zero distinguish sound packets from LCD updates.
            self.queue.append(struct.pack('!HHI', 0, 0, size) + block)

    def _read(self):
        healthy = True
        while not self.done.is_set():
            timeout = 0.1 if self.tones is None else self.tones.timeout(time.monotonic())
            ready = select.select([self.fd], [], [], timeout)[0]
            if self.done.is_set():
                break
            try:
                if ready:
                    data = os.read(self.fd, CHUNK)
                    if self.tones is not None:
                        self.tones.feed(data)
                    elif healthy:
                        self.consume(data)
                if self.tones is not None:
                    block = self.tones.pull(time.monotonic())
                    if block:
                        self.consume(block)
            except BlockingIOError:
                continue
            except ValueError as exc:
                # Keep draining the FIFO even after a malformed header.
                healthy = False
                print(exc, file=sys.stderr, flush=True)

    def drain(self):
        for _ in range(len(self.queue)):
            sys.stdout.buffer.write(self.queue.popleft())
        sys.stdout.buffer.flush()

    def close(self):
        if self.timer is not None:
            self.timer.stop()
            self.timer = None
        if self.worker is not None:
            self.done.set()
            self.worker.join()
            self.worker = None
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        if self.temp is not None:
            self.temp.cleanup()
            self.temp = None
