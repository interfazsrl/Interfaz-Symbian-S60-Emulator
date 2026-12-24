"""Per-phone rendering choices and display sampling in the local engine."""
import json
import threading


N95_8GB = 'nokia-n95-8gb-rm320'
PUREVIEW = 'nokia-808-rm807'


def settings(raw):
    try:
        value = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def renderer(model, preference='auto'):
    """Return a backend supported by the installed phone graphics stack."""
    board = model.partition('@')[0]
    if board == PUREVIEW:
        # Belle uses GL for display composition. Turning it off boot-loops.
        return 'host'
    if board == N95_8GB:
        return 'soft' if preference == 'soft' else 'host'
    return 'soft'


def frame_limit(value):
    return value if type(value) is int and 10 <= value <= 60 else 0


def intervals(legacy, fps):
    """Active and idle Qt polling periods. Round up to respect the FPS ceiling."""
    cap = frame_limit(fps)
    minimum = (1000 + cap - 1) // cap if cap else 0
    active, idle = (20, 65) if legacy else (16, 33)
    return max(active, minimum), max(idle, minimum)


class LiveGraphics(threading.Thread):
    """Coalesce 808 OpenVG changes off the input and frame threads."""

    def __init__(self, client, done, notify):
        super().__init__(daemon=True, name='phone-graphics')
        self.client = client
        self.done = done
        self.notify = notify
        self.changed = threading.Event()
        self.applied = {'msaa': 4, 'filter': 'auto'}
        self.requested = self.applied.copy()

    def configure(self, options):
        values = self.requested.copy()
        samples = options.get('msaa')
        if type(samples) is int and samples in (0, 2, 4):
            values['msaa'] = samples
        filtering = options.get('filter')
        if filtering in ('auto', 'nearest', 'linear'):
            values['filter'] = filtering
        self.requested = values
        self.changed.set()

    def _qom(self, command, prop, **kwargs):
        args = dict(path='/machine/gl', property=prop, **kwargs)
        reply = self.client.call({'op': 'qmp', 'cmd': command, 'args': args}, 2)
        if not reply.get('ok'):
            raise RuntimeError('GL request rejected')
        return reply.get('return')

    def run(self):
        while self.changed.wait():
            self.changed.clear()
            for prop, value in self.requested.items():
                if self.done.is_set():
                    return
                if self.applied.get(prop) == value:
                    continue
                try:
                    self._qom('qom-set', prop, value=value)
                    if self._qom('qom-get', prop) != value:
                        raise RuntimeError('Unexpected GL setting')
                    self.applied[prop] = value
                except (OSError, RuntimeError, ValueError, AttributeError):
                    # A timed-out setter may have succeeded. Verify again on retry.
                    self.applied.pop(prop, None)
                    if not self.done.is_set():
                        title = 'MSAA' if prop == 'msaa' else 'image filtering'
                        self.notify('resource-message', f'Could not verify {title}.')
