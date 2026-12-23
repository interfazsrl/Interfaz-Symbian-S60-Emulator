"""DCT4 modem tone requests for the EKA1 engine.

This is the phone's ISI tone generator only. Music and other DSP streams
need a separate device on these models.
"""
import math
import os
import struct

START = 'static void on_send(NgageIsiChan *c, unsigned unit, const uint8_t *b, uint32_t len)\n{'
# All service traffic other than short tone requests stays inside the modem.
# A record fits in PIPE_BUF so a blocked reader can never stall the phone.
HOOK = '''
    if (len >= 36 && len <= 255 && b[3] == 0x1f && b[9] == 0x01) {
        const char *path = getenv("IFZ_MODEM_TONES");
        if (path) {
            int fd = open(path, O_WRONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
            if (fd >= 0) {
                uint8_t packet[256] = { len };
                ssize_t sent;
                memcpy(packet + 1, b, len);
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


def render(request, rate):
    """Render a recognized tone program into interleaved stereo PCM."""
    if (len(request) < 36 or request[3] != 0x1f or request[9] != 1
            or request[24] != 2 or request[16] == 0):
        return b''
    if request[30:32] == b'\x00\x11' and request[35] == 0x0b:
        frequency = int.from_bytes(request[32:34], 'big')
        if not 20 <= frequency <= 12000:
            return b''
        notes = (frequency,)
        samples = rate * min(request[34], 20) // 100
    elif request[30:32] == b'\x0c\x11' and request[15] == 0x40:
        digit = b'123456789*0#'.find(request[19])
        if digit < 0:
            return b''
        notes = ((697, 770, 852, 941)[digit // 3], (1209, 1336, 1477)[digit % 3])
        samples = rate // 10
    else:
        return b''
    # Short attack and release avoid clipping at either end of a pulse.
    edge = max(1, rate // 500)
    gain = min(request[16], 8) * 650 / (edge * len(notes))
    steps = tuple(math.tau * frequency / rate for frequency in notes)
    pcm = bytearray(samples * 4)
    for i in range(samples):
        value = sum(math.sin(i * step) for step in steps)
        sample = round(value * gain * min(edge, i, samples - 1 - i))
        struct.pack_into('<hh', pcm, i * 4, sample, sample)
    return pcm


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
    os.environ['IFZ_MODEM_TONES'] = sound.open_pipe(render)
