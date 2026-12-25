"""DCT4 modem tones and first-edition DevSound playback."""

import math
import os
import struct
from collections import deque
from pathlib import Path
from typing import NamedTuple

START = "static void on_send(NgageIsiChan *c, unsigned unit, const uint8_t *b, uint32_t len)\n{"
DIGITAL_HEADER = Path(__file__).with_name("legacy_audio.h")
HOOK = """
    if (c && len >= 10 && b[3] == 0xe8 && receiveDigitalAudio(c, b, len)) {
        return;
    }
    if (len >= 10 && len <= 512 && b[3] == 0x1f &&
        ((b[9] == 0x01 && len >= 36) || b[9] == 0x04)) {
        uint8_t packet[514] = { (uint8_t)(len >> 8), (uint8_t)len };
        memcpy(packet + 2, b, len);
        sendPhoneAudio(packet, sizeof(packet));
    }
"""


def injectTones(source):
    if source.count(START) != 1:
        raise RuntimeError("Unsupported EKA1 modem source.")
    return source.replace(START, DIGITAL_HEADER.read_text(encoding="utf-8") + "\n" + START + HOOK)


def injectAudioClock(source):
    """Deliver timed requests through the board's normal NOS receive flag."""
    entry = "static uint64_t ngage_intc_read(void *opaque, hwaddr addr, unsigned size)\n{"
    setup = "NgageNos *n = g_new0(NgageNos, 1);"
    if any(source.count(marker) != 1 for marker in (entry, setup, "} NgageNos;")):
        raise RuntimeError("Unsupported EKA1 audio clock.")
    source = source.replace(
        entry, "static void pollPhoneAudio(void);\n" + entry + "\n    pollPhoneAudio();"
    )
    source = source.replace(
        "} NgageNos;",
        """} NgageNos;
static NgageNos *audioModem;
extern bool ifzRequestAudio(void);

static void pollPhoneAudio(void)
{
    if (audioModem && !audioModem->rx_flag && !audioModem->rx_dfc_busy &&
        !audioModem->dfc && current_cpu && ngm->nos_rx_flag && ifzRequestAudio()) {
        uint32_t ready = cpu_to_le32(1);
        if (!cpu_memory_rw_debug(current_cpu, ngm->nos_rx_flag, &ready, 4, true)) {
            audioModem->rx_flag = ready;
        }
    }
}""",
    )
    return source.replace(setup, setup + "\n        audioModem = n;")


MAX_REQUEST = 512
RECORD_SIZE = 2 + MAX_REQUEST
MAX_DURATION_TICKS = 3000
MAX_VOICES = 4
PCM_MARKER = 0x8000
DIGITAL_RATE = 16000
MAX_PCM_BYTES = 3840


_FIRST_EDITION = {"ngage", "ngageqd", "nokia3650", "nokia7650"}
_AUDIO_CONTROL = (
    "reply E8 20 21",
    "reply E8 23 24 00 00",
    # The streaming device consumes normal 27 blocks. Complete the silent
    # end marker and any unsupported buffer instead of wedging DevSound.
    "reply E8 27 2B 00 00",
    "reply E8 2A 2B 00 00",
    "reply 0B 19 1A 00 00",
    "reply 0B 04 05 00 00",
)


def audioOptions(here, model, sound, options):
    """Acknowledge stream start, first buffer and stop on a session copy."""
    if model not in _FIRST_EDITION or sound.temp is None:
        return options
    result = list(options)
    if "--isi" in result:
        position = result.index("--isi") + 1
        source = Path(result[position])
    else:
        source = here / "src/qemu-ngage/isi-replies.txt"
        result.extend(["--isi", ""])
        position = len(result) - 1
    text = source.read_text(encoding="utf-8")
    existing = {tuple(line.upper().split()[:3]) for line in text.splitlines()}
    extra = [line for line in _AUDIO_CONTROL if tuple(line.upper().split()[:3]) not in existing]
    target = Path(sound.temp.name) / "phone-audio.txt"
    target.write_text(text + "\n" + "\n".join(extra) + "\n", encoding="utf-8")
    result[position] = str(target)
    return result


# Nokia Smart Messaging Specification 3.0, section 3.6. Tempo values are
# five-bit indices, not MIDI tempo codes or literal beats per minute.
_TEMPOS = (
    25,
    28,
    31,
    35,
    40,
    45,
    50,
    56,
    63,
    70,
    80,
    90,
    100,
    112,
    125,
    140,
    160,
    180,
    200,
    225,
    250,
    285,
    320,
    355,
    400,
    450,
    500,
    565,
    635,
    715,
    800,
    900,
)
_DURATION_FACTORS = (1, 1.5, 1.75, 2 / 3)
# Articulation is device-dependent. Keep each gap inside the note's beat.
_GATE = (7 / 8, 1, 1 / 2)


class _Pulse(NamedTuple):
    frequencies: tuple
    ticks: float  # Centiseconds, including any silence at the end of the beat.
    gate: float = 1
    level: float = 1


def _patterns(body):
    """Unpack RTPL commands most significant bit first."""
    data = int.from_bytes(body, "big")
    remaining = len(body) * 8

    def read(width):
        nonlocal remaining
        if width > remaining:
            raise ValueError("Truncated ringtone")
        remaining = remaining - width
        return (data >> remaining) & ((1 << width) - 1)

    parts = read(8)
    if parts not in (2, 3) or read(8) != 0x4A:
        raise ValueError("Missing ringtone header")
    if parts == 3 and read(8) != 0x44:
        raise ValueError("Invalid Unicode command")
    # The seven-bit sound command shares its last byte with the song type.
    if read(7) != 0x1D:
        raise ValueError("Invalid sound command")
    song = read(3)
    if song == 1:  # Basic song. The title is irrelevant to playback.
        if parts == 3:
            bitsPerCharacter = 16
        else:
            bitsPerCharacter = 8
        read(read(4) * bitsPerCharacter)
    elif song != 2:  # Temporary songs omit the title.
        raise ValueError("Unsupported song type")

    definitions = {}
    sequence = []
    for _ in range(read(8)):
        if read(3) != 0:
            raise ValueError("Missing pattern header")
        number, loops, length = read(2), read(4), read(8)
        if length:
            instructions = []
            for _ in range(length):
                opcode = read(3)
                if opcode == 1:
                    pitch, duration, modifier = read(4), read(3), read(2)
                    if pitch > 12 or duration > 5:
                        raise ValueError("Reserved note")
                    argument = (pitch, duration, modifier)
                elif opcode in (2, 3):
                    argument = read(2)
                    if opcode == 3 and argument == 3:
                        raise ValueError("Reserved style")
                elif opcode in (4, 5):
                    if opcode == 4:
                        argument = read(5)
                    else:
                        argument = read(4)
                else:
                    raise ValueError("Reserved instruction")
                instructions.append((opcode, argument))
            definitions[number] = instructions
        if number not in definitions:
            raise ValueError("Undefined pattern")
        sequence.append((definitions[number], loops))

    # Skip the filler bits, then consume the byte-aligned command terminator.
    read(remaining % 8)
    if read(8) or read(remaining):
        raise ValueError("Invalid command terminator")
    return sequence


def _ringtone(body):
    """Turn a bounded Smart Messaging song into timed monophonic pulses."""
    if not 6 <= len(body) <= 4096:
        return ()
    try:
        patterns = _patterns(body)
    except ValueError:
        return ()
    tempo, scale, style, volume = 63, 1, 0, 7
    pulses = []
    remaining = MAX_DURATION_TICKS
    budget = 16384  # Reused patterns can contain only control commands.
    for instructions, loops in patterns:
        repeat = 0
        while repeat <= loops or loops == 15:
            budget = budget - len(instructions)
            if budget < 0:
                return ()
            before = remaining
            for opcode, argument in instructions:
                if opcode == 2:
                    scale = argument
                elif opcode == 3:
                    style = argument
                elif opcode == 4:
                    tempo = _TEMPOS[argument]
                elif opcode == 5:
                    volume = argument
                else:
                    pitch, duration, modifier = argument
                    ticks = 24000 * _DURATION_FACTORS[modifier] / (tempo * (1 << duration))
                    frequencies = ()
                    if pitch and volume:
                        frequencies = (440 * 2 ** (scale + (pitch - 10) / 12),)
                    pulses.append(
                        _Pulse(frequencies, min(remaining, ticks), _GATE[style], volume / 15)
                    )
                    remaining = remaining - ticks
                    if remaining <= 0:
                        return pulses
            if loops == 15 and before == remaining:
                return ()
            repeat = repeat + 1
    return pulses


def _program(request):
    """Decode RTPL ringtones, explicit frequency pulses and keypad DTMF."""
    if (
        not 36 <= len(request) <= MAX_REQUEST
        or request[3] != 0x1F
        or request[9] != 1
        or request[24] != 2
        or request[16] == 0
    ):
        return ()
    length = int.from_bytes(request[28:30], "big")
    if length < 6 or length > len(request) - 30:
        return ()
    body = request[30 : 30 + length]
    if body[:2] in (b"\x02\x4a", b"\x03\x4a"):
        return _ringtone(body)
    if body[:2] == b"\x0c\x11" and request[15] == 0x40:
        digit = b"123456789*0#".find(request[19])
        if digit < 0:
            return ()
        pair = ((697, 770, 852, 941)[digit // 3], (1209, 1336, 1477)[digit % 3])
        return (_Pulse(pair, 10),)

    # 00, then one or more 11 <frequency BE16> <centiseconds>, then 0B.
    # Reject the entire program if it needs an unsupported instruction.
    if body[0] != 0 or body[-1] != 0x0B or (length - 2) % 4:
        return ()
    pulses = []
    total = 0
    for opcode, frequency, duration in struct.iter_unpack(">BHB", body[1:-1]):
        total = total + duration
        if (
            opcode != 0x11
            or not 20 <= frequency <= 12000
            or not duration
            or total > MAX_DURATION_TICKS
        ):
            return ()
        pulses.append(_Pulse((frequency,), duration))
    return pulses


def _samples(program, volume, rate):
    """Yield mono samples lazily so Stop can interrupt even a long note."""
    edge = max(1, rate // 500)
    position = 0
    elapsed = 0
    for pulse in program:
        # Round absolute boundaries so short triplets do not drift over a song.
        elapsed = elapsed + pulse.ticks
        end = round(rate * elapsed / 100)
        count = end - position
        position = end
        if pulse.frequencies:
            sustain = round(count * pulse.gate)
        else:
            sustain = 0
        if sustain:
            gain = min(volume, 8) * 650 * pulse.level / (edge * len(pulse.frequencies))
            steps = tuple(math.tau * frequency / rate for frequency in pulse.frequencies)
            for index in range(sustain):
                value = math.sin(index * steps[0])
                if len(steps) == 2:
                    value = value + math.sin(index * steps[1])
                yield round(value * gain * min(edge, index, sustain - 1 - index))
        for _ in range(count - sustain):
            yield 0


def render(request, rate):
    """Render a complete bounded request for offline checks."""
    program = _program(request)
    if not program:
        return b""
    return _stereo(program, request[16], rate)


def renderRng(data, rate):
    """Render a binary Nokia ringtone to interleaved stereo signed 16-bit LE."""
    return _stereo(_ringtone(data), 6, rate)


def _stereo(program, volume, rate):
    pcm = bytearray()
    for value in _samples(program, volume, rate):
        pcm.extend(struct.pack("<hh", value, value))
    return bytes(pcm)


def _digitalSamples(block, rate):
    """Interpolate the phone's 16 kHz mono output at the mixer rate."""
    samples = memoryview(block).cast("h")
    for frame in range(round(len(samples) * rate / DIGITAL_RATE)):
        position, fraction = divmod(frame * DIGITAL_RATE, rate)
        first = samples[position]
        second = samples[min(position + 1, len(samples) - 1)]
        yield first + (second - first) * fraction // rate


class ToneStream:
    """Mix modem channels in 20 ms frames without blocking the command pipe."""

    def __init__(self, rate):
        self.rate = rate
        self.buffer = bytearray()
        self.voices = {}
        self.digital = deque(maxlen=3)
        self.deadline = 0.0
        self.ringing = None
        self.ringFrames = 0

    def _command(self, request):
        if len(request) < 10 or request[3] != 0x1F:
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
        # Profiles replaces a preview without sending a separate Stop. A click
        # on leaving the list also ends it. Ignore a delayed key click from
        # the initial selection for the first 120 ms of audio.
        if request[30:32] in (b"\x02\x4a", b"\x03\x4a"):
            self.digital.clear()
            self.voices.pop(self.ringing, None)
            key = (sender, "ringtone")
            self.ringing = key
            self.ringFrames = 0
        else:
            if len(program) == 1 and self.ringFrames >= self.rate * 120 // 1000:
                self.voices.pop(self.ringing, None)
            if len(program) == 1:
                programType = "pulse"
            else:
                programType = "sequence"
            key = (sender, programType)
        self.voices.pop(key, None)
        if len(self.voices) >= MAX_VOICES:
            del self.voices[next(iter(self.voices))]
        self.voices[key] = _samples(program, request[16], self.rate)

    def feed(self, data):
        self.buffer.extend(data)
        while len(self.buffer) >= 2:
            length = int.from_bytes(self.buffer[:2], "big")
            # Only the PCM record has a variable length. A zero-byte PCM
            # record cancels queued samples when Profiles changes selection.
            if PCM_MARKER <= length <= PCM_MARKER + MAX_PCM_BYTES:
                size = length - PCM_MARKER
                if len(self.buffer) < 2 + size:
                    return
                if size == 0:
                    self.digital.clear()
                elif size % 2 == 0:
                    self.voices.pop(self.ringing, None)
                    block = self.buffer[2 : 2 + size]
                    self.digital.append(_digitalSamples(block, self.rate))
                del self.buffer[: 2 + size]
                continue
            if len(self.buffer) < RECORD_SIZE:
                return
            if length <= MAX_REQUEST:
                self._command(self.buffer[2 : 2 + length])
            del self.buffer[:RECORD_SIZE]

    def timeout(self, now):
        if not self.voices and not self.digital:
            return 0.1
        return max(0.0, self.deadline - now)

    def pull(self, now):
        if now < self.deadline or not (self.voices or self.digital):
            return b""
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
                mixed[index] = mixed[index] + value
            else:
                used = frames
        if self.ringing in self.voices:
            self.ringFrames = self.ringFrames + used
        position = 0
        while self.digital and position < frames:
            sample = next(self.digital[0], None)
            if sample is None:
                self.digital.popleft()
                continue
            mixed[position] = max(-32768, min(32767, mixed[position] + sample))
            position = position + 1
        used = max(used, position)
        duration = used / self.rate
        if now - self.deadline > duration:
            self.deadline = now
        self.deadline = self.deadline + duration
        return b"".join(struct.pack("<hh", sample, sample) for sample in mixed[:used])


def connectTones(sound, here, model, online=False):
    if model in ("nokian70", "nokia6630"):
        raise ValueError("This phone uses a separate DSP.")
    if not online and not os.environ.get("IFZ_CAMERA_FRAME"):
        # Camera and online builds include the ISI tone device already.
        if __package__:
            from .camera_engine import cameraEngine
        else:
            from camera_engine import cameraEngine
        base = here / "build/qemu-ngage/build/qemu-system-arm"
        os.environ["NGAGE_QEMU"] = cameraEngine(base, camera=False, tones=True)
    os.environ["IFZ_MODEM_TONES"] = sound.openPipe(ToneStream(sound.sampleRate))
    if model in _FIRST_EDITION:
        os.environ["IFZ_DCT4_AUDIO"] = "1"
    else:
        os.environ.pop("IFZ_DCT4_AUDIO", None)
