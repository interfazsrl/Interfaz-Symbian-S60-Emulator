"""Render portable ringtone previews without a host MIDI device or sound bank."""

from array import array
from dataclasses import dataclass
from functools import lru_cache
import io
import math
import random
import re
import struct
import sys
import wave


MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_WAV_BYTES = 8 * 1024 * 1024
MAX_EVENTS = 65536
MAX_NOTES = 8192
MAX_VOICES = 12
DRUM_CHANNEL = 9
DRUM_PROGRAM = 128

NOTE_OFF = 0x80
NOTE_ON = 0x90
CONTROL = 0xB0
PROGRAM = 0xC0
PITCH = 0xE0
TEMPO = 0xFF


@dataclass
class _Note:
    start: int
    end: int
    pitch: float
    program: int
    gain: float
    sustained: bool = False


def _unwrapRiff(data):
    """RIFF chunks have little-endian lengths and are padded to even offsets."""
    limit = int.from_bytes(data[4:8], 'little') + 8
    if data[8:12] != b'RMID' or limit > len(data):
        raise ValueError('Expected a RIFF MIDI ringtone.')
    offset = 12
    while offset + 8 <= limit:
        chunk, length = struct.unpack_from('<4sI', data, offset)
        offset = offset + 8
        if offset + length > limit:
            break
        if chunk == b'data':
            return data[offset:offset + length]
        offset = offset + length + length % 2
    raise ValueError('Missing RIFF MIDI data.')


def _variableLength(track, offset):
    value = 0
    for byteIndex in range(4):
        if offset >= len(track):
            break
        digit = track[offset]
        offset = offset + 1
        value = value * 128 + (digit & 127)
        if digit < 128:
            return value, offset
    raise ValueError('Invalid MIDI timing or event length.')


def _trackEvents(track):
    offset = 0
    tick = 0
    runningStatus = 0
    while offset < len(track):
        delta, offset = _variableLength(track, offset)
        tick = tick + delta
        if offset >= len(track):
            raise ValueError('Missing MIDI event.')
        status = track[offset]
        if status >= 128:
            offset = offset + 1
            runningStatus = status
        elif runningStatus:
            status = runningStatus
        else:
            raise ValueError('Missing MIDI status.')

        if status in (0xF0, 0xF7, 0xFF):
            runningStatus = 0
            meta = None
            if status == 0xFF:
                if offset >= len(track):
                    raise ValueError('Missing MIDI metadata.')
                meta = track[offset]
                offset = offset + 1
            length, offset = _variableLength(track, offset)
            end = offset + length
            if end > len(track):
                raise ValueError('Truncated MIDI metadata.')
            if meta == 0x51:
                tempo = int.from_bytes(track[offset:end], 'big')
                if length != 3 or not tempo:
                    raise ValueError('Invalid MIDI tempo.')
                yield tick, TEMPO, 0, tempo, 0
            else:
                # Preserve rests and end-of-track time, including on conductor tracks.
                yield tick, 0, 0, 0, 0
            if meta == 0x2F:
                return
            offset = end
            continue

        kind = status & 0xF0
        length = 2
        if kind in (PROGRAM, 0xD0):
            length = 1
        if kind == 0xF0 or offset + length > len(track):
            raise ValueError('Invalid MIDI channel event.')
        first = track[offset]
        second = 0
        if length == 2:
            second = track[offset + 1]
        if first >= 128 or second >= 128:
            raise ValueError('Invalid MIDI data byte.')
        yield tick, kind, status & 15, first, second
        offset = offset + length


def _midiEvents(data):
    if len(data) < 14:
        raise ValueError('Incomplete MIDI header.')
    headerSize, layout, count, division = struct.unpack_from('>IHHH', data, 4)
    if headerSize < 6 or layout not in (0, 1) or not 1 <= count <= 64 or not division:
        raise ValueError('Unsupported MIDI header.')
    if layout == 0 and count != 1:
        raise ValueError('Expected one track for MIDI format 0.')
    offset = 8 + headerSize
    events = []
    for trackIndex in range(count):
        if data[offset:offset + 4] != b'MTrk' or offset + 8 > len(data):
            raise ValueError('Missing MIDI track.')
        size = int.from_bytes(data[offset + 4:offset + 8], 'big')
        offset = offset + 8
        if offset + size > len(data):
            raise ValueError('Truncated MIDI track.')
        for event in _trackEvents(data[offset:offset + size]):
            if len(events) >= MAX_EVENTS:
                raise ValueError('Too many MIDI events.')
            events.append(event)
        offset = offset + size
    # Stable merge preserves simultaneous program changes and notes in file order.
    events.sort(key=lambda event: event[0])
    return division, events


def _timedEvents(data, rate):
    division, events = _midiEvents(data)
    # Accumulate exact integer time so short ticks do not round away.
    tempo = 500000
    denominator = division * 1000000
    fixedTime = bool(division & 0x8000)
    if fixedTime:
        fps = 256 - (division >> 8)
        ticksPerFrame = division & 255
        if fps not in (24, 25, 29, 30) or not ticksPerFrame:
            raise ValueError('Invalid MIDI frame rate.')
        tempo = 1
        denominator = fps * ticksPerFrame
        if fps == 29:
            tempo = 1001
            denominator = 30000 * ticksPerFrame
    previousTick = 0
    elapsed = 0
    for tick, kind, channel, first, second in events:
        elapsed = elapsed + (tick - previousTick) * tempo * rate
        previousTick = tick
        if kind == TEMPO and not fixedTime:
            tempo = first
        yield elapsed // denominator, kind, channel, first, second


def _midiNotes(data, rate, limit):
    programs = [0] * 16
    volumes = [100] * 16
    expression = [127] * 16
    pedals = [False] * 16
    bends = [0.0] * 16
    active = {}
    notes = []
    frame = 0
    for frame, kind, channel, first, second in _timedEvents(data, rate):
        if frame >= limit:
            frame = limit
            break
        key = channel, first
        if kind == PROGRAM:
            programs[channel] = first
        elif kind == PITCH:
            bends[channel] = (second * 128 + first - 8192) / 4096
        elif kind == CONTROL:
            if first == 7:
                volumes[channel] = second
            elif first == 11:
                expression[channel] = second
            elif first in (64, 120, 123):
                if first == 64:
                    pedals[channel] = second >= 64
                    if pedals[channel]:
                        continue
                for voice in list(active):
                    if voice[0] == channel and (first != 64 or active[voice].sustained):
                        active.pop(voice).end = frame
        elif kind == NOTE_OFF or (kind == NOTE_ON and second == 0):
            if key in active:
                if pedals[channel]:
                    active[key].sustained = True
                else:
                    active.pop(key).end = frame
        elif kind == NOTE_ON:
            if len(notes) >= MAX_NOTES:
                raise ValueError('Too many notes in the ringtone.')
            if key in active:
                active.pop(key).end = frame
            if len(active) >= MAX_VOICES:
                active.pop(next(iter(active))).end = frame
            gain = 3400 * second * volumes[channel] * expression[channel] / 127**3
            program = programs[channel]
            pitch = first + bends[channel]
            if channel == DRUM_CHANNEL:
                program = DRUM_PROGRAM
                pitch = first
            note = _Note(frame, frame, pitch, program, gain)
            active[key] = note
            notes.append(note)
    for note in active.values():
        note.end = frame
    return notes, frame


_RTTTL_NOTE = re.compile(r'(\d{0,2})([a-ghp])(#?)(\.?)([0-8]?)(\.?)')
_SEMITONES = {'c': 0, 'd': 2, 'e': 4, 'f': 5, 'g': 7, 'a': 9, 'b': 11, 'h': 11}


def _rtttlNotes(data, rate, limit):
    if len(data) > 65536:
        raise ValueError('RTTTL file too large.')
    fields = data.decode('utf-8-sig', errors='replace').lower().split(':', 2)
    if len(fields) != 3:
        raise ValueError('Expected MIDI or RTTTL ringtone data.')
    defaults = {'d': 4, 'o': 6, 'b': 63}
    for setting in fields[1].split(','):
        if not setting.strip():
            continue
        match = re.fullmatch(r'\s*([dob])\s*=\s*(\d{1,3})\s*', setting)
        if not match:
            raise ValueError('Invalid RTTTL settings.')
        defaults[match[1]] = int(match[2])
    if not 1 <= defaults['d'] <= 64 or defaults['o'] > 8 or not defaults['b']:
        raise ValueError('Invalid RTTTL tempo or octave.')
    wholeNote = rate * 240 / defaults['b']
    notes = []
    elapsed = 0.0
    for token in fields[2].split(','):
        match = _RTTTL_NOTE.fullmatch(token.strip())
        if not match:
            raise ValueError('Invalid RTTTL note.')
        length, key, sharp, beforeDot, octave, afterDot = match.groups()
        divisor = int(length or defaults['d'])
        if divisor not in (1, 2, 4, 8, 16, 32, 64):
            raise ValueError('Invalid RTTTL duration.')
        frames = wholeNote / divisor
        if beforeDot or afterDot:
            frames = frames * 1.5
        if key != 'p':
            pitch = (int(octave or defaults['o']) + 1) * 12 + _SEMITONES[key] + bool(sharp)
            end = min(limit, round(elapsed + frames * 0.94))
            notes.append(_Note(round(elapsed), end, pitch, 80, 2400))
        elapsed = elapsed + frames
        if elapsed >= limit:
            break
    return notes, min(limit, round(elapsed))



# Harmonic weights and the time until a held note decays to 1/e. One small
# wavetable per General MIDI family keeps the preview independent of sound fonts.
_VOICES = (
    ((1, .40, .18, .07), 1.1),            # piano
    ((1, .05, .02, .38, 0, 0, .14), .4),  # tuned percussion
    ((1, .66, .05, .35), 0),              # organ
    ((1, .33, .24, .12, .06), .65),       # guitar
    ((1, .35, .08), .95),                 # bass
    ((1, .56, .38, .19, .12), 0),         # strings
    ((1, .2, .15), 0),                    # ensemble
    ((1, .76, .52, .31, .12), 0),         # brass
    ((1, .07, .42, .05, .16), 0),         # reed
    ((1, .05), 0),                        # pipe
    ((1, 0, .33, 0, .2, 0, .14), 0),      # lead
    ((1, .17, .03), 0),                   # pad
    ((1, .04, .18, .04, .19), 1.2),       # effects
    ((1, .23, .42, .16), .5),             # ethnic
    ((1, .22, .39, .03, .17), .22),       # percussive
    ((1, .46, .22, .11), .33),            # sound effects
)
_TABLE_SIZE = 1024


@lru_cache(maxsize=128)
def _wavetable(weights):
    strength = sum(weights)
    samples = []
    for index in range(_TABLE_SIZE):
        phase = math.tau * index / _TABLE_SIZE
        value = sum(weight * math.sin(number * phase)
                    for number, weight in enumerate(weights, start=1))
        samples.append(value / strength)
    return samples


def _mixTone(mix, note, rate):
    frequency = 440 * 2 ** ((note.pitch - 69) / 12)
    if frequency >= rate / 2:
        return
    weights, decay = _VOICES[note.program // 8]
    harmonics = math.ceil(rate / (2 * frequency)) - 1
    table = _wavetable(weights[:harmonics])
    step = round(frequency * _TABLE_SIZE * 65536 / rate)
    phase = 0
    gain = note.gain
    drop = 1.0
    if decay:
        drop = math.exp(-1 / (rate * decay))
    attack = max(1, rate // 250)
    release = max(1, rate // 80)
    for frame in range(note.start, note.end):
        sample = table[(phase >> 16) & 1023] * gain
        if frame < note.start + attack:
            sample = sample * (frame - note.start) / attack
        if frame >= note.end - release:
            sample = sample * (note.end - 1 - frame) / release
        mix[frame] = mix[frame] + round(sample)
        phase = phase + step
        gain = gain * drop
        if gain < 0.5:
            break


def _mixDrum(mix, note, rate):
    # Drum note-offs are often sent very early in a Standard MIDI File.
    # Limit each transient to its actual note span to bound dense drum rolls.
    kick = note.pitch in (35, 36)
    decay = 0.045
    if note.pitch in (42, 44):
        decay = 0.018
    noise = random.Random(int(note.pitch))
    phase = 0.0
    gain = note.gain
    drop = math.exp(-1 / (rate * decay))
    end = min(note.end, note.start + round(rate * decay * 6))
    edge = max(1, rate // 500)
    for frame in range(note.start, end):
        if kick:
            phase = phase + math.tau * (50 + 110 * drop ** (frame - note.start)) / rate
            value = math.sin(phase)
        else:
            value = noise.random() * 2 - 1
        ramp = min(edge, frame - note.start, end - 1 - frame)
        mix[frame] = mix[frame] + round(value * gain * ramp / edge)
        gain = gain * drop


def _stereoBytes(samples, channelCount):
    if channelCount == 1:
        stereo = array('h', [0]) * (len(samples) * 2)
        channels = memoryview(stereo)
        channels[::2] = memoryview(samples)
        channels[1::2] = memoryview(samples)
    else:
        stereo = samples
    if sys.byteorder != 'little':
        stereo.byteswap()
    return stereo.tobytes()


def _renderWave(data, rate, limit):
    if len(data) > MAX_WAV_BYTES or int.from_bytes(data[4:8], 'little') + 8 > len(data):
        raise ValueError('Expected a complete WAV file of at most 8 MiB.')
    try:
        with wave.open(io.BytesIO(data), 'rb') as source:
            channels = source.getnchannels()
            width = source.getsampwidth()
            sourceRate = source.getframerate()
            if channels not in (1, 2) or width not in (1, 2) or not 1000 <= sourceRate <= 192000:
                raise ValueError('Expected 8-bit or 16-bit mono or stereo PCM.')
            # Keep one extra input frame for interpolation at the preview boundary.
            frameCount = min(source.getnframes(), limit * sourceRate // rate + 2)
            raw = source.readframes(frameCount)
            if not frameCount or len(raw) != frameCount * width * channels:
                raise ValueError('Incomplete WAV samples.')
    except (wave.Error, EOFError, struct.error, RuntimeError) as error:
        raise ValueError('Invalid or unsupported PCM WAV file.') from error

    if width == 1:
        # 8-bit WAV is unsigned. Leave headroom for the phone's other sounds.
        samples = array('h', ((value - 128) * 64 for value in raw))
    else:
        samples = array('h', (value // 4 for value in memoryview(raw).cast('h')))
    outputFrames = min(limit, max(1, round(frameCount * rate / sourceRate)))
    if sourceRate == rate:
        return _stereoBytes(samples[:outputFrames * channels], channels)
    samples.extend(samples[-channels:])
    output = array('h')
    for frame in range(outputFrames):
        index, fraction = divmod(frame * sourceRate, rate)
        offset = index * channels
        left = samples[offset]
        output.append(left + (samples[offset + channels] - left) * fraction // rate)
        if channels == 2:
            right = samples[offset + 1]
            output.append(right + (samples[offset + 3] - right) * fraction // rate)
    return _stereoBytes(output, channels)


def render_ringtone(data: bytes, rate=44100, max_seconds=45) -> bytes:
    """Return bounded stereo signed 16-bit little-endian PCM for a phone preview.

    Accept SMF 0/1, RIFF MIDI, PCM WAV, Nokia RNG and RTTTL. Never open a device.
    """
    if type(rate) is not int or not 8000 <= rate <= 48000 or not 0 < max_seconds <= 60:
        raise ValueError('Unsupported ringtone preview settings.')
    limit = round(rate * max_seconds)
    if data.startswith((b'\x02\x4a\x3a', b'\x03\x4a\x44\x3a')):
        from guest.legacy_sound import render_rng
        samples = render_rng(data, rate)
        if not samples:
            raise ValueError('Unsupported Nokia ringtone.')
        return samples[:limit * 4]
    if data.startswith(b'RIFF') and data[8:12] == b'WAVE':
        return _renderWave(data, rate, limit)
    if not data or len(data) > MAX_FILE_BYTES:
        raise ValueError('Ringtone must be between 1 byte and 2 MiB.')
    if data.startswith(b'RIFF'):
        data = _unwrapRiff(data)
    if data.startswith(b'MThd'):
        notes, frames = _midiNotes(data, rate, limit)
    else:
        notes, frames = _rtttlNotes(data, rate, limit)
    if not notes or frames < 1:
        raise ValueError('No playable notes in this ringtone.')

    mix = array('i', [0]) * frames
    for note in notes:
        if note.program == DRUM_PROGRAM:
            _mixDrum(mix, note, rate)
        else:
            _mixTone(mix, note, rate)

    peak = max(max(mix), -min(mix))
    if peak > 12000:
        scale = 12000 / peak
        mono = array('h', (round(sample * scale) for sample in mix))
    else:
        mono = array('h', mix)
    return _stereoBytes(mono, 1)
