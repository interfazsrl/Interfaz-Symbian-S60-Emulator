"""Local Qembian integration for opening packages in the running phone."""
import hashlib
import json
from queue import Empty
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import time

OPENER = r'C:\sys\bin\ifzopen.exe'
TOKEN = re.compile(r'ifz_[a-f0-9]{20}\.sisx?')


def notify(event, message=''):
    print('STUDIO '+json.dumps([event, message]), file=sys.stderr, flush=True)


def prepare(side, run, *, fresh=False, agent_flags=None):
    """Build the guest tools locally. Only provision a stopped, private emulator."""
    flags = prepare_agent(side, run, fresh=fresh) if agent_flags is None else agent_flags
    source = Path('studio-guest')
    out = Path('build/n95apps')
    version = hashlib.sha256((source/'open_package.cpp').read_bytes() + (source/'build.sh').read_bytes()).hexdigest()
    stamp = out/'ifzopen.version'
    if not (out/'ifzopen.exe').exists() or not stamp.exists() or stamp.read_text() != version:
        run('bash', str(source/'build.sh'))
        stamp.write_text(version)
    return flags


def prepare_agent(side, run, *, fresh=False):
    """Provision the shared device agent without depending on the package opener."""
    out = Path('build/n95apps')
    if not all((out / (name+'.exe')).exists() for name in ('devagent','boothook','dafs')):
        run('bash', 'src/n95apps/devagent/build-clang.sh')
    image = side/'drives/nvmemory.img'
    if fresh or not image.exists():
        return ['--install']
    # Preserve a re-usable copy before integrating with a pre-existing drive.
    # Do not replace a profile's independently installed system components.
    def present(name):
        return sp.run(['mdir','-i',image,'::/sys/bin/'+name+'.exe'], capture_output=True,
                      stdin=sp.DEVNULL, timeout=6).returncode == 0
    files = [present(n) for n in ('devagent','dafs','HALSettings','LanguageSelection')]
    if files[0] and files[1] and any(files[2:]):
        return []
    if any(files) or present('ifzopen'):
        raise RuntimeError('Conflicting phone components on drive C.')
    recovery = side/'recovery'
    recovery.mkdir(exist_ok=True)
    backup = recovery/'before-installer.img'
    if not backup.exists():
        staged = backup.with_suffix('.partial')
        shutil.copyfile(image, staged)
        if staged.stat().st_size != image.stat().st_size:
            raise OSError('Incomplete drive backup')
        staged.replace(backup)
    return ['--install']


def request(client, op, timeout=10, **payload):
    response = client.call(dict(op=op, **payload), timeout)
    if not response.get('ok'):
        raise RuntimeError(response.get('error', 'Phone did not respond'))
    return response


def agent(client, cmd, args=(), **kw):
    return request(client, 'agent', cmd=cmd, args=list(args), **kw)


def installer_active(client):
    return any('|101f875a|' in item.get('name','').lower()
               for item in agent(client, 'wg')['items'])


def install(client, path, done):
    """Run the interactive document handler, never the unattended installer."""
    remote = 'E:\\Install\\' + path.name
    if not TOKEN.fullmatch(path.name) or path.is_symlink() or not path.is_file():
        raise ValueError('Invalid staging file')
    try:
        if installer_active(client):
            raise RuntimeError('Finish the open installer on the phone first.')
        request(client, 'put', 90 + path.stat().st_size / 20000, local=str(path), remote=remote)
        if done.is_set():
            return
        since = request(client, 'events', since=0)['last']
        process = agent(client, 'run', [OPENER], raw=remote)
        end = time.monotonic() + 15
        while not done.is_set():
            events = request(client, 'events', since=since, wait=0.5, kinds=['agent.exit'])
            since = events['last']
            exit_event = next((e for e in events['events'] if e.get('pid') == process['pid']), None)
            if exit_event:
                if exit_event.get('reason') != 0:
                    raise RuntimeError('Symbian could not open this package (error %s).' % exit_event.get('reason'))
                break
            if time.monotonic() >= end:
                raise RuntimeError('The phone did not confirm opening the file.')
        if done.is_set():
            return
        notify('message', 'Package sent. Review the installer prompts on the phone.')
        # Keep the file available until the installer has actually closed.
        for _ in range(24):
            if done.wait(.35):
                return
            if installer_active(client):
                while not done.wait(1):
                    if not installer_active(client):
                        agent(client, 'rm', [remote])
                        notify('message', 'Installer closed.')
                        return
                return
        notify('message', 'Sent to E:\\Install. Check the phone for a prompt or an error.')
    finally:
        path.unlink(missing_ok=True)


def service(client, side, queue, done, log, *, bluetooth_808=False):
    prepared = False
    previous = False
    awake = False
    retry = 0
    while not done.is_set():
        try:
            state = request(client, 'status', 3)
            connected = bool(state.get('agent') and state.get('power') == 'on')
            # Belle can stay in "booting" during setup even with an active
            # screen. Its Bluetooth confirmation temporarily overrides keyguard
            # but the Received dialog does not. Reset inactivity only, so the
            # physical lock switch still works. This expires with the session.
            if not connected:
                awake = False
                retry = 0
            elif bluetooth_808 and not awake and time.monotonic() >= retry:
                try:
                    agent(client, 'keepawake', ['on'], timeout=4)
                    awake = True
                except (OSError, RuntimeError, ValueError, KeyError) as exc:
                    print('808 inactivity timer:', exc, file=log, flush=True)
                    retry = time.monotonic() + 5
            ready = connected and state.get('state') == 'idle'
            if ready and not previous:
                # The agent starts before the GUI and application services.
                groups = agent(client, 'wg')['items']
                ready = bool(groups)
                if ready and not prepared:
                    request(client, 'put', 30, local=str(Path('build/n95apps/ifzopen.exe').resolve()), remote=OPENER)
                    prepared = True
            if previous != ready:
                notify('ready',ready)
                previous = ready
            if not ready:
                done.wait(1)
                continue
            try:
                token = queue.get(timeout=1)
            except TimeoutError:
                continue
            except Empty:
                continue
            if not TOKEN.fullmatch(token):
                continue
            notify('ready',False)
            previous = False
            try:
                install(client, side/token, done)
            except (OSError, RuntimeError, ValueError, KeyError) as exc:
                print('Package error:', exc, file=log, flush=True)
                if not done.is_set():
                    notify('error',str(exc)[:280])
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            if previous:
                notify('ready',False)
                previous = False
            if done.wait(2):
                break
            print('Installer connection:', exc, file=log, flush=True)
