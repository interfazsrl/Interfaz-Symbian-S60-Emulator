"""On-demand Symbian resource samples via the existing phone agent."""
import base64
import hashlib
from pathlib import Path
import struct
import subprocess
import threading
import time

from studio_live import agent, request


_EXE = Path('build/n95apps/ifzstats.exe')
_REMOTE = r'C:\sys\bin\ifzstats.exe'
_SID = 0xe0a70223
_ROW = struct.Struct('<IQ')
_HEADER = struct.Struct('<4s6I')
_ERRORS = (OSError, RuntimeError, ValueError, TypeError, KeyError, subprocess.SubprocessError)


def _is_helper(data, sid):
    return (len(data) >= 0x84 and data[16:20] == b'EPOC'
            and struct.unpack_from('<I', data, 8)[0] == sid
            and struct.unpack_from('<I', data, 0x80)[0] == sid)


def _build(exe=_EXE, sid=_SID, mode='probe', filename='resource_probe.cpp'):
    source = Path('studio-guest')
    version = hashlib.sha256((source/filename).read_bytes() +
                             (source/'build.sh').read_bytes()).hexdigest()
    stamp = exe.with_suffix('.version')
    if not (exe.is_file() and stamp.is_file() and stamp.read_text() == version
            and _is_helper(exe.read_bytes(), sid)):
        # Bound child compilers as well as the shell, without a network fetch.
        subprocess.run(['timeout', '-k', '3', '40', 'bash', 'studio-guest/build.sh', mode],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=45, check=True)
        if not _is_helper(exe.read_bytes(), sid):
            raise RuntimeError('Invalid phone resource helper.')
        stamp.write_text(version)


def _deploy(client, exe=_EXE, sid=_SID, remote=_REMOTE):
    try:
        files = agent(client, 'ls', [remote], timeout=2)['items']
    except RuntimeError as error:
        if not str(error).startswith(('ls: error -1 ', 'ls: error -12 ')):
            raise
    else:
        if (len(files) != 1 or files[0]['name'].lower() != exe.name
                or not 0 < files[0]['size'] <= 1024*1024):
            raise RuntimeError('Unexpected resource helper path.')
        old = base64.b64decode(request(client, 'get', 6, remote=remote)['b64'], validate=True)
        if old == exe.read_bytes():
            return
        if not _is_helper(old, sid):
            raise RuntimeError('Another application owns this path.')
    request(client, 'put', 8, local=str(exe.resolve()), remote=remote)


def deploy_gravity(client):
    exe = _EXE.with_name('ifzgravity.exe')
    remote = r'C:\sys\bin\ifzgravity.exe'
    _build(exe, 0xe0a70224, 'gravity', 'gravity.cpp')
    _deploy(client, exe, 0xe0a70224, remote)
    return remote


def _page(client, key):
    # devagent escapes binary fields on the wire and sydb decodes as Latin-1.
    value = agent(client, 'pget', [format(_SID, 'x'), format(key, 'x')], timeout=2)['bytes']
    if not isinstance(value, str) or len(value) > 256:
        raise ValueError('Invalid resource sample.')
    return value.encode('latin-1')


def _sample(client):
    pid = int(str(agent(client, 'run', [_REMOTE], timeout=2)['pid']), 0)
    if not 0 < pid < 2**32:
        raise ValueError('Invalid resource helper PID.')
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        time.sleep(.075)
        try:
            data = _page(client, 0)
        except RuntimeError as error:
            if str(error).startswith('pget: error -1 '):
                continue
            raise
        if len(data) == _HEADER.size and data[:8] == struct.pack('<4sI', b'IFZ1', pid):
            break
    else:
        raise RuntimeError('Phone resource sample timed out.')
    _, _, count, c_total, c_free, e_total, e_free = _HEADER.unpack(data)
    if count > 320:
        raise ValueError('Invalid process count.')
    result = {}
    for drive, total, free in (('c', c_total, c_free), ('e', e_total, e_free)):
        if total and free <= total:
            result[drive + '_total_kb'] = total
            result[drive + '_free_kb'] = free
    processes = {}
    for offset in range(0, count, 20):
        page = _page(client, 1 + offset//20)
        if page[:8] != data[:8] or len(page) != 8 + _ROW.size * min(20, count-offset):
            return result
        for owner, cpu in _ROW.iter_unpack(page[8:]):
            processes[owner] = {'cpu_us': cpu}
    if processes:
        result['processes'] = processes
    return result


class Probe:
    """One per phone. Never delay startup or run the toolchain on the monitor thread."""
    def __init__(self):
        self.compiler = None
        self.built = False
        self.deployed = False
        self.retry = 0

    def _prepare(self):
        try:
            _build()
            self.built = True
        except _ERRORS:
            pass  # The agent can still supply memory and process names.

    def __call__(self, client):
        if self.compiler is None:
            self.compiler = threading.Thread(target=self._prepare, daemon=True)
            self.compiler.start()
        if not self.built or time.monotonic() < self.retry:
            return {}
        try:
            if not self.deployed:
                _deploy(client)
                self.deployed = True
            return _sample(client)
        except _ERRORS:
            self.retry = time.monotonic() + 30
            return {}
