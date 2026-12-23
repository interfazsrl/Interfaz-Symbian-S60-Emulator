"""File manager transport to a stopped virtual phone. No paths in shell arguments."""
import json
import io
from functools import lru_cache
import os
from pathlib import Path, PureWindowsPath
import secrets
import shlex
import shutil
import stat
import re
import threading
import zipfile
from tempfile import TemporaryDirectory
from PySide6.QtCore import QThread, Signal

from .devices import ROOT
from .runner import Runner, connect, publish_helper


@lru_cache(maxsize=1)
def _browser_bundle():
    """Ship the listing code once per request, without any individual SFTP calls."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(ROOT / 'bridge.py', '__main__.py')
        for module in ('studio_files.py', 'studio_card.py', 'studio_storage.py'):
            archive.write(ROOT / module, module)
    return data.getvalue()


_LIST_BOOTSTRAP = """
import runpy, sys, tempfile
with tempfile.NamedTemporaryFile(suffix='.pyz') as bundle:
    size = int(sys.stdin.buffer.readline())
    bundle.write(sys.stdin.buffer.read(size))
    bundle.flush()
    runpy.run_path(bundle.name, run_name='__main__')
"""


def _read_folder(ssh, runner, parts):
    # Keep local paths and arbitrary FAT names out of the command. The first
    # bytes are the known application scripts. The remaining line is JSON.
    command = ['python3', '-B', '-c', _LIST_BOOTSTRAP, 'list', runner.engine,
               runner.instance, '0', *map(str, runner.storage)]
    bundle = _browser_bundle()
    data = str(len(bundle)).encode() + b'\n' + bundle + json.dumps(parts).encode('ascii') + b'\n'
    stdin, out, err = ssh.exec_command('cd engine && ' + shlex.join(command), timeout=30)
    stdin.write(data)
    stdin.channel.shutdown_write()
    result = out.read()
    if out.channel.recv_exit_status():
        lines = err.read().decode(errors='replace').strip().splitlines()
        raise RuntimeError(lines[-1].partition(': ')[-1] if lines else 'Cannot open the memory card.')
    return json.loads(result)


def host_name(name):
    reserved = os.path.isreserved(name) if hasattr(os.path, 'isreserved') else PureWindowsPath(name).is_reserved()
    if (not name or name in ('.', '..') or name.endswith(('.', ' ')) or
            not name.isprintable() or any(ch in name for ch in '\\/:*?"<>|') or
            reserved or PureWindowsPath(name).name != name):
        raise ValueError(f'This name cannot be saved on the host: {name}')
    return name


def batch(operation, paths):
    records, files = [], {}
    def add(parts, source=None):
        record = {'path': list(parts)}
        if source is not None:
            token = f'{len(files):08d}'
            files[token] = source
            record['id'] = token
        records.append(record)

    for path in paths:
        if operation == 'upload':
            path = Path(path)
            if not path.name:
                raise ValueError('Choose files or folders inside the drive.')
            stack = [(path, [path.name])]
            while stack:
                item, parts = stack.pop()
                if item.is_symlink() or item.is_junction():
                    raise ValueError(f'Select the original item instead of a link: {item.name}')
                if item.is_file():
                    add(parts, item)
                elif item.is_dir():
                    add(parts)
                    for child in sorted(item.iterdir(), reverse=True):
                        stack.append((child, parts + [child.name]))
                else:
                    raise ValueError(f'Cannot read {item.name}.')
        elif operation == 'rename':
            records.append({'path':[path[0]], 'new':path[1]})
        elif operation == 'move':
            records.append({'path':[path[0]], 'destination':list(path[1])})
        elif operation in ('mkdir', 'delete', 'export'):
            add([path])
        elif operation == 'download':
            add([host_name(path)], path)
    return records, files


def download(sftp, folder, staging, files):
    folder = Path(folder)
    for name in files.values():
        dest = folder / host_name(name)
        if dest.exists() or dest.is_symlink():
            raise FileExistsError(f'{name} already exists. Choose another destination.')
    with TemporaryDirectory(dir=folder) as temp:
        for token, name in files.items():
            source = Path(temp) / token
            sftp.get(staging + '/' + token, str(source))
            # Create an exclusive destination, including on FAT/exFAT hosts.
            with source.open('rb') as src, (folder / name).open('xb') as dest:
                shutil.copyfileobj(src, dest)


class CardJob(QThread):
    progress = Signal(str)
    conflicts = Signal(object)
    def __init__(self, phone, operation, parts=(), paths=(), destination=None):
        super().__init__()
        self.phone, self.operation = phone, operation
        self.parts, self.paths = list(parts), list(paths)
        self.destination = destination
        self.result = None
        self.free = None
        self.error = ''
        self.stats = {}
        self.answer = 'cancel'
        self.answered = threading.Event()
        self.ask_user = False

    def decide(self, names):
        if not self.ask_user:
            raise FileExistsError('An item already exists at the destination.')
        self.conflicts.emit(names)
        self.answered.wait()
        return self.answer

    def export(self, sftp, staging, manifest):
        folder = Path(self.destination)
        targets, conflicts, seen = [], [], set()
        directories, identifiers = {folder}, set()
        for item in manifest:
            parts = [host_name(name) for name in item['path']]
            if not parts:
                raise ValueError('Missing file name.')
            dest = folder.joinpath(*parts)
            if dest.parent not in directories:
                raise ValueError('Missing parent folder in the transfer.')
            if dest in seen:
                raise ValueError(f'Duplicate download name: {dest.name}')
            seen.add(dest)
            token = item.get('id')
            if token is None:
                directories.add(dest)
            elif not isinstance(token,str) or not re.fullmatch('[0-9]{8}',token) or token in identifiers:
                raise ValueError('Invalid download ID.')
            else:
                identifiers.add(token)
            if dest.is_symlink() or dest.is_junction():
                raise ValueError(f'Cannot write through a link: {dest.name}')
            if dest.exists():
                if dest.is_dir() != (token is None):
                    raise ValueError(f'A file and a folder have the same name: {dest.name}')
                if token:
                    conflicts.append(parts)
            targets.append((parts, dest, token))
        policy = self.decide(conflicts) if conflicts else 'skip'
        if policy == 'cancel':
            self.stats['cancelled'] = True
            return
        replace = {folder.joinpath(*p) for p in conflicts} if policy == 'replace' else set()
        with TemporaryDirectory(dir=folder) as temp:
            for index, (_, dest, token) in enumerate(targets, 1):
                if dest.parent.resolve() != folder.resolve().joinpath(*dest.relative_to(folder).parts[:-1]):
                    raise ValueError('The destination folder changed during transfer.')
                if dest.is_symlink() or dest.is_junction():
                    raise ValueError(f'Cannot write through a link: {dest.name}')
                if token is None:
                    dest.mkdir(exist_ok=True)
                    continue
                if dest.exists() and dest not in replace:
                    self.stats['skipped'] = self.stats.get('skipped', 0) + 1
                    continue
                self.progress.emit(f'Downloading {index} of {len(targets)}   /   {dest.name}')
                fresh = Path(temp) / token
                remote = staging + '/' + token
                sftp.get(remote, str(fresh))
                info = sftp.stat(remote)
                if info.st_size != fresh.stat().st_size:
                    raise OSError('Incomplete download of ' + dest.name)
                os.utime(fresh, (info.st_mtime, info.st_mtime))
                if dest in replace:
                    os.replace(fresh, dest)
                else:
                    # Windows rename fails safely when the destination has appeared.
                    if os.name == 'nt':
                        fresh.rename(dest)
                    else:
                        os.link(fresh,dest)

    def transfer(self, ssh, runner):
        if self.operation == 'list':
            self.stats = _read_folder(ssh, runner, self.parts)
            self.free = self.stats.get('free')
            return self.stats['entries']
        if self.operation == 'upload':
            self.progress.emit('Scanning all selected folders...')
        records, files = batch(self.operation, self.paths)
        request = dict(op=self.operation, parts=self.parts, records=records)
        if self.operation == 'upload':
            request['conflict'] = 'ask'
        runner.upload(ssh)
        token = secrets.token_hex(16)
        staging = 'card-' + token
        command = ['python3', 'studio-bridge.py', 'files', runner.engine, runner.instance,
                   '0', *map(str, runner.storage), token]
        with ssh.open_sftp() as sftp:
            sftp.get_channel().settimeout(120)
            for module in ('studio_files.py','studio_card_ops.py','studio_file_actions.py'):
                publish_helper(sftp, ROOT / module, 'engine/' + module)
            sftp.mkdir(staging, 0o700)
            try:
                if self.operation == 'upload':
                    for n, (key, source) in enumerate(files.items(), 1):
                        if n == 1 or n == len(files) or n % 10 == 0:
                            self.progress.emit(f'Uploading {n} of {len(files)}   /   {source.name}')
                        sftp.put(str(source), staging + '/' + key)
                        modified = int(source.stat().st_mtime)
                        sftp.utime(staging + '/' + key, (modified, modified))
                self.progress.emit('Checking files on the card...')
                while True:
                    with sftp.open(staging + '/request.json', 'wb') as stream:
                        stream.write(json.dumps(request).encode('ascii'))
                    _, out, err = ssh.exec_command('cd engine && ' + shlex.join(command), timeout=3600)
                    raw = out.read()
                    if out.channel.recv_exit_status():
                        lines = err.read().decode(errors='replace').strip().splitlines()
                        raise RuntimeError(lines[-1].partition(': ')[-1] if lines else 'Cannot open the memory card.')
                    result = json.loads(raw)
                    if 'error' in result:
                        raise ValueError(result['error'])
                    if not result.get('conflicts'):
                        break
                    policy = self.decide(result['conflicts'])
                    if policy not in ('replace','skip'):
                        result['cancelled'] = True
                        break
                    request.update(conflict=policy,version=result['version'])
                    self.progress.emit('Copying files to the card...')
                self.free = result.get('free')
                self.stats = result
                if self.operation == 'export':
                    self.export(sftp, staging, result['manifest'])
                if self.operation == 'download':
                    self.progress.emit('Saving files on this PC...')
                    download(sftp, self.destination, staging, files)
                return result['entries']
            finally:
                # Only this job owns these numeric staging files and its manifest.
                for item in sftp.listdir_attr(staging):
                    if stat.S_ISREG(item.st_mode) and (item.filename == 'request.json' or re.fullmatch('[0-9]{8}',item.filename)):
                        sftp.remove(staging + '/' + item.filename)
                sftp.rmdir(staging)

    def run(self):
        try:
            if self.operation != 'list':
                self.progress.emit('Opening the virtual card...')
            with connect(self.isInterruptionRequested) as ssh:
                if not self.isInterruptionRequested():
                    self.result = self.transfer(ssh, Runner(self.phone, 'files'))
        except Exception as exc:
            self.error = str(exc) or 'Could not access the virtual card.'
