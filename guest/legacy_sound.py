"""DCT4 modem tone requests for the EKA1 engine.

This is the phone's ISI tone generator only. Music and other DSP streams
need a separate device on these models.
"""
import math
import os
import struct

START = 'static void on_send(NgageIsiChan *c, unsigned unit, const uint8_t *b, uint32_t len)\n{'
# Forward only the tone service. ngage_isi_call has a 512-byte request buffer.
# A record fits in PIPE_BUF so a blocked reader can never stall the phone.
HOOK = '''
    if (len >= 10 && len <= 512 && b[3] == 0x1f &&
        ((b[9] == 0x01 && len >= 36) || b[9] == 0x04)) {
        const char *path = getenv("IFZ_MODEM_TONES");
        if (path) {
            int fd = open(path, O_WRONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
            if (fd >= 0) {
                uint8_t packet[514] = { (uint8_t)(len >> 8), (uint8_t)len };
                ssize_t sent;
                memcpy(packet + 2, b, len);
                sent = write(fd, packet, sizeof(packet));
                (void)sent;
                close(fd);
            }
        }
    }
'''


def inject_tones(source):
    if source.count(START) != 1:
        raise RuntimeError('Unsupported EKA1 modem source.')
    return source.replace(START, START + HOOK)


MAX_REQUEST = 512
RECORD_SIZE = 2 + MAX_REQUEST
MAX_DURATION_TICKS = 3000
MAX_VOICES = 4


def _program(request):
    """Recognize only explicit frequency pulses and the known keypad DTMF program."""
    if (not 36 <= len(request) <= MAX_REQUEST or request[3] != 0x1f
            or request[9] != 1 or request[24] != 2 or request[16] == 0):
        return ()
    length = int.from_bytes(request[28:30], 'big')
    if length < 6 or length > len(request) - 30:
        return ()
    body = request[30:30 + length]
    if body[:2] == b'\x0c\x11' and request[15] == 0x40:
        digit = b'123456789*0#'.find(request[19])
        if digit < 0:
            return ()
        pair = ((697, 770, 852, 941)[digit // 3], (1209, 1336, 1477)[digit % 3])
        return ((pair, 10),)

    # 00, then one or more 11 <frequency BE16> <centiseconds>, then 0B.
    # Reject the entire program if it needs an unsupported instruction.
    if body[0] != 0 or body[-1] != 0x0b or (length - 2) % 4:
        return ()
    pulses = []
    total = 0
    for opcode, frequency, duration in struct.iter_unpack('>BHB', body[1:-1]):
        total += duration
        if (opcode != 0x11 or not 20 <= frequency <= 12000
                or not duration or total > MAX_DURATION_TICKS):
            return ()
        pulses.append(((frequency,), duration))
    return pulses


def _samples(program, volume, rate):
    """Yield mono samples lazily so Stop can interrupt even a long note."""
    edge = max(1, rate // 500)
    for notes, duration in program:
        count = rate * duration // 100
        gain = min(volume, 8) * 650 / (edge * len(notes))
        steps = tuple(math.tau * frequency / rate for frequency in notes)
        for index in range(count):
            value = math.sin(index * steps[0])
            if len(steps) == 2:
                value += math.sin(index * steps[1])
            yield round(value * gain * min(edge, index, count - 1 - index))


def render(request, rate):
    """Render a complete bounded request for offline checks."""
    program = _program(request)
    if not program:
        return b''
    pcm = bytearray()
    for value in _samples(program, request[16], rate):
        pcm.extend(struct.pack('<hh', value, value))
    return bytes(pcm)


class ToneStream:
    """Mix modem channels in 20 ms frames without blocking the command pipe."""

    def __init__(self, rate):
        self.rate = rate
        self.buffer = bytearray()
        self.voices = {}
        self.deadline = 0.0

    def _command(self, request):
        if len(request) < 10 or request[3] != 0x1f:
            return
        sender = request[7]
        if request[9] == 4:
            for key in list(self.voices):
                if key[0] == sender:
                    del self.voices[key]
            return
        program = _program(request)
        if not program:
            return
        # A keypad pulse may come from the same object as a ringing melody.
        key = (sender, len(program) > 1)
        self.voices.pop(key, None)
        if len(self.voices) >= MAX_VOICES:
            del self.voices[next(iter(self.voices))]
        self.voices[key] = _samples(program, request[16], self.rate)

    def feed(self, data):
        self.buffer.extend(data)
        while len(self.buffer) >= RECORD_SIZE:
            length = int.from_bytes(self.buffer[:2], 'big')
            if length <= MAX_REQUEST:
                self._command(self.buffer[2:2 + length])
            del self.buffer[:RECORD_SIZE]

    def timeout(self, now):
        if not self.voices:
            return 0.1
        return max(0.0, self.deadline - now)

    def pull(self, now):
        if not self.voices or now < self.deadline:
            return b''
        frames = self.rate // 50
        # Per-channel amplitude is at most 5200. Four concurrent channels
        # therefore fit signed 16-bit samples without clipping.
        mixed = [0] * frames
        used = 0
        for key, voice in list(self.voices.items()):
            for index in range(frames):
                value = next(voice, None)
                if value is None:
                    del self.voices[key]
                    used = max(used, index)
                    break
                mixed[index] += value
            else:
                used = frames
        duration = used / self.rate
        if now - self.deadline > duration:
            self.deadline = now
        self.deadline += duration
        return b''.join(struct.pack('<hh', sample, sample) for sample in mixed[:used])


def connect_tones(sound, here, model, online=False):
    if model in ('nokian70', 'nokia6630'):
        raise ValueError('This phone uses a separate DSP.')
    if not online and not os.environ.get('IFZ_CAMERA_FRAME'):
        # Camera and online builds include the ISI tone device already.
        if __package__:
            from .camera_engine import camera_engine
        else:
            from camera_engine import camera_engine
        base = here / 'build/qemu-ngage/build/qemu-system-arm'
        os.environ['NGAGE_QEMU'] = camera_engine(base, camera=False, tones=True)
    os.environ['IFZ_MODEM_TONES'] = sound.open_pipe(ToneStream(sound.sample_rate))
