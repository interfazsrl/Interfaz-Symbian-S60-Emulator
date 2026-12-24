"""Phone Explorer operations in the Linux engine, using one active instance."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time

from studio_files import _parts
from studio_live import agent, request

TEXT_LIMIT = 1024 * 1024
LIVE_LIMIT = 64 * 1024 * 1024  # sydb buffers the entire transfer in the engine
PROTECTED = {'sys', 'resource', 'private'}
READ_ONLY = {'list', 'read', 'export'}
DRIVES = 'CDEYZ'
IMAGES = {'C': 'nvmemory.img', 'E': 'nvmemory2.img'}


def writable(letter, parts):
    return letter in ('C', 'D', 'E') and (not parts or parts[0].casefold() not in PROTECTED)


def remote(letter, parts, directory=False):
    if letter not in tuple(DRIVES):
        raise ValueError('Unknown drive.')
    if any('?' in p or re.fullmatch(r'-?\d+', p) for p in parts):
        raise ValueError('Stop the phone to transfer numeric or Unicode filenames.')
    path = letter + ':\\' + '\\'.join(_parts(list(parts)))
    if directory and parts:
        path += '\\'
    # sydb's 8-bit serial protocol would silently truncate other filenames.
    if not all(ord(c) < 256 for c in path):
        raise ValueError('Stop the phone to transfer Unicode filenames.')
    escaped = sum(1 if ' ' < c < '\x7f' and c not in '%=' else 3 for c in path)
    if len(path) > 255 or escaped > 512:
        raise ValueError('This path is too long for a live transfer.')
    return path


def entry_path(record):
    parts = _parts(record['path'])
    if len(parts) != 1:
        raise ValueError('Select a file in this folder.')
    return parts[0]


def staged(folder, token):
    if not isinstance(token, str) or not re.fullmatch('[0-9]{8}', token):
        raise ValueError('Invalid file transfer ID.')
    path = folder / token
    if path.is_symlink():
        raise ValueError('Unexpected linked file.')
    return path


def check_text(data, expected=None):
    if len(data) > TEXT_LIMIT:
        raise ValueError('The text editor supports files up to 1 MB.')
    if expected is not None and hashlib.sha256(data).hexdigest() != expected:
        raise ValueError('File changed on the phone. Reopen it before saving.')
    return dict(content=base64.b64encode(data).decode('ascii'))


def limit(size, maximum=LIVE_LIMIT):
    if type(size) is not int or size < 0 or size > maximum:
        if maximum == TEXT_LIMIT:
            raise ValueError('The text editor supports files up to 1 MB.')
        raise ValueError('Stop the phone for transfers larger than 64 MB per file.')


class LiveFiles:
    def __init__(self, client, letter):
        self.client, self.letter = client, letter
        self.helper = None

    def path(self, parts, folder=False):
        return remote(self.letter, parts, folder)

    def ls(self, folder):
        result = agent(self.client, 'ls', [self.path(folder, True)], timeout=40)
        entries = {}
        for item in result['items']:
            name = str(item['name'])
            if name in ('.', '..'):
                continue
            key = name.casefold()
            if key in entries or isinstance(item['name'], int):
                # Older agents coerce numeric names to integers (dropping zeros).
                # Keep these rows visible, but never let a truncated path be used.
                name = name + '?'
                while name.casefold() in entries:
                    name += '?'
                key = name.casefold()
            is_dir = item.get('type') == 'dir'
            stamp = item.get('mtime')
            try:
                # The ROM and some filesystems report unset timestamps.
                if stamp:
                    from datetime import datetime
                    if datetime.fromisoformat(stamp).year < 1970:
                        stamp = None
            except ValueError:
                stamp = None
            entries[key] = dict(name=name, dir=is_dir, size=None if is_dir else item.get('size'), modified=stamp)
        return entries

    def prepare_helper(self):
        if not self.helper:
            from studio_probe import _build, _deploy
            exe = Path('build/n95apps/ifzfiles.exe')
            exe_path = r'C:\sys\bin\ifzfiles.exe'
            _build(exe, 0xe0a70226, 'fileops', 'file_ops.cpp')
            _deploy(self.client, exe, 0xe0a70226, exe_path)
            self.helper = exe_path

    def execute(self, mode, src, dest=''):
        # The device agent unescapes %xx in raw command lines.
        payload = (mode + src + '|' + dest).replace('%', '%25')
        if len(payload) > 512:
            raise ValueError('This path is too long for a live operation.')
        self.prepare_helper()
        since = request(self.client, 'events', since=0)['last']
        pid = agent(self.client, 'run', [self.helper], raw=payload)['pid']
        end = time.monotonic() + 15
        while time.monotonic() < end:
            events = request(self.client, 'events', since=since, wait=.4, kinds=['agent.exit'])
            since = events['last']
            for row in events['events']:
                if row.get('pid') == pid:
                    if row.get('reason') != 0 or row.get('type') == 'panic':
                        raise OSError('Symbian file operation failed (error %s).' % row.get('reason'))
                    return
        raise TimeoutError('No confirmation from the phone. Refresh before retrying.')

    def read(self, folder, name, size):
        limit(size, TEXT_LIMIT)
        file = self.path(folder + (name,))
        result = request(self.client, 'get', 135, remote=file)
        return base64.b64decode(result['b64'], validate=True)

    def upload(self, parts, local, replace=False, expected=None):
        target = self.path(parts)
        # A short, unique sibling keeps the final rename on the same volume.
        temp = self.path(parts[:-1] + ('ifz-' + secrets.token_hex(10) + '.tmp',))
        size = local.stat().st_size
        limit(size)
        self.prepare_helper()
        try:
            ack = request(self.client, 'put', 90 + size / 20000, remote=temp, local=str(local.resolve()))
            if ack.get('size') != size:
                raise OSError('Incomplete phone upload.')
            if expected is not None:
                # Check immediately before replacing, including changes made
                # by an app while the edited data was in transit.
                item = self.ls(parts[:-1]).get(parts[-1].casefold())
                if not item or item['dir'] or item['name'] != parts[-1]:
                    raise ValueError('File is no longer available.')
                check_text(self.read(parts[:-1], parts[-1], item['size']), expected)
            self.execute('R' if replace else 'N', temp, target)
        except Exception:
            try:
                agent(self.client, 'rm', [temp], timeout=5)
            except (OSError, RuntimeError, ValueError):
                pass
            raise

    def export(self, folder, records, staging):
        manifest, pending = [], []
        listing = self.ls(folder)
        for record in records:
            name = entry_path(record)
            pending.append(((), listing[name.casefold()]))
        while pending:
            parent, item = pending.pop()
            relative = parent + (item['name'],)
            absolute = folder + relative
            entry = dict(path=list(relative))
            manifest.append(entry)
            if item['dir']:
                pending.extend((relative, child) for child in self.ls(absolute).values())
                continue
            limit(item['size'])
            entry['id'] = f'{len(manifest):08d}'
            dest = staged(staging, entry['id'])
            if dest.exists():
                raise FileExistsError('Duplicate download name.')
            request(self.client, 'get', 135, remote=self.path(absolute), local=str(dest.resolve()))
            if dest.stat().st_size != item['size']:
                raise OSError('File size changed during transfer.')
            if item.get('modified'):
                from datetime import datetime, timezone
                stamp = datetime.fromisoformat(item['modified']).replace(tzinfo=timezone.utc).timestamp()
                os.utime(dest, (stamp, stamp))
        return manifest

    def upload_batch(self, folder, data, staging):
        policy = data.get('conflict', 'ask')
        if policy not in ('ask', 'skip', 'replace'):
            raise ValueError('Invalid conflict action.')
        folders, actions, conflicts = {(): self.ls(folder)}, [], []
        seen = set()
        for row in data['records']:
            rel = _parts(row['path'])
            path = folder + rel
            key = tuple(x.casefold() for x in rel)
            if not rel or rel[:-1] not in folders or key in seen:
                raise ValueError('Invalid upload tree.')
            seen.add(key)
            self.path(path)
            item = folders[rel[:-1]].get(rel[-1].casefold())
            if 'id' not in row:
                if item and not item['dir']:
                    raise FileExistsError(rel[-1] + ' is a file.')
                if not item:
                    actions.append((path, None, False))
                folders[rel] = self.ls(path) if item else {}
                continue
            source = staged(staging, row['id'])
            if not source.is_file():
                raise ValueError('Missing upload file.')
            limit(source.stat().st_size)
            if item:
                if item['dir'] or item['name'].lower() != rel[-1].lower():
                    raise FileExistsError('A different item has this name.')
                conflicts.append([list(rel), item])
            actions.append((path, source, bool(item)))
        if policy == 'ask' and conflicts:
            return dict(conflicts=[rel for rel, item in conflicts], version=conflicts)
        if 'version' in data and data['version'] != conflicts:
            raise ValueError('Files changed during confirmation. Refresh and retry.')
        stats = dict(uploaded=0, replaced=0, skipped=0)
        for path, source, replace in actions:
            if source is None:
                agent(self.client, 'mkdir', [self.path(path, True)])
            elif replace and policy == 'skip':
                stats['skipped'] += 1
            else:
                self.upload(path, source, replace)
                stats['replaced' if replace else 'uploaded'] += 1
        return stats

    def manage(self, data, staging):
        folder = _parts(data['parts'])
        records = data['records']
        op = data['op']
        stats = {}
        if op == 'export':
            stats['manifest'] = self.export(folder, records, staging)
        elif op == 'upload':
            stats = self.upload_batch(folder, data, staging)
        elif op != 'list':
            current = self.ls(folder)
            for record in records:
                name = entry_path(record)
                parts = folder + (name,)
                item = current.get(name.casefold())
                if op == 'mkdir':
                    if item:
                        raise FileExistsError(name + ' already exists.')
                    agent(self.client, 'mkdir', [self.path(parts, True)])
                    continue
                if not item or item['name'] != name:
                    raise FileNotFoundError('File changed. Refresh and retry.')
                if op == 'read':
                    return check_text(self.read(folder, name, item['size']))
                if op == 'save':
                    self.upload(parts, staged(staging, record['id']), True, data['expected'])
                elif op == 'delete':
                    if item['dir']:
                        if self.ls(parts):
                            raise ValueError('Stop the phone to delete a non-empty folder.')
                        self.execute('D', self.path(parts, True))
                    else:
                        agent(self.client, 'rm', [self.path(parts)])
                elif op in ('rename', 'move'):
                    target = _parts(record['destination']) if op == 'move' else folder
                    new = name if op == 'move' else record['new']
                    if new.casefold() in self.ls(target):
                        raise FileExistsError(new + ' already exists.')
                    self.execute('N', self.path(parts, item['dir']), self.path(target + (new,), item['dir']))
                else:
                    raise ValueError('Unknown phone file command.')
        return dict(stats, entries=list(self.ls(folder).values()))


def live_drives(client):
    """Ask the running file server which roots it can actually open."""
    drives = []
    for letter in DRIVES:
        try:
            agent(client, 'ls', [remote(letter, ())], timeout=40)
        except RuntimeError as error:
            # A missing, locked or damaged volume must not hide the other
            # drives. A transport error still belongs to the whole request.
            if not re.fullmatch(r'ls: error -\d+ GetDir failed', str(error)):
                raise
        else:
            drives.append(letter)
    return drives


def has_image(image):
    return not image.parent.is_symlink() and not image.is_symlink() and image.is_file()


def validate(data, staging):
    op, drive, records = data['op'], data['drive'], data['records']
    parts = _parts(data['parts'])
    if drive == '' and op == 'list' and not parts and records == []:
        return
    if drive not in tuple(DRIVES) or op not in READ_ONLY | {'mkdir', 'upload', 'save', 'move', 'rename', 'delete'}:
        raise ValueError('Unknown drive or operation.')
    if op == 'list':
        if records:
            raise ValueError('Unexpected listing selection.')
        return
    if not isinstance(records, list) or not records:
        raise ValueError('Select a file first.')
    if op in ('read', 'save') and len(records) != 1:
        raise ValueError('Choose one text file.')
    if op == 'save':
        if not re.fullmatch('[a-f0-9]{64}', data['expected']) or records[0]['id'] != '00000000':
            raise ValueError('Invalid edit transaction.')
        limit(staged(staging, records[0]['id']).stat().st_size, TEXT_LIMIT)
    for record in records:
        relative = _parts(record['path'])
        if op != 'upload':
            entry_path(record)
        if op in READ_ONLY:
            continue
        paths = [parts + relative]
        if op == 'rename':
            paths.append(parts + _parts([record['new']]))
        elif op == 'move':
            paths.append(_parts(record['destination']) + relative)
        if not relative or not all(writable(drive, path) for path in paths):
            raise ValueError('This location is read-only.')


def offline(image, data, staging):
    from studio_card_ops import manage, fingerprint
    from studio_files import _listing
    if data['op'] not in ('read', 'save'):
        return manage(image, data, staging)
    before = list(fingerprint(image))
    name = entry_path(data['records'][0])
    entry = _listing(image, tuple(data['parts']))[0].get(name.casefold())
    if not entry or entry['name'] != name or entry['dir']:
        raise ValueError('File is no longer available.')
    limit(entry['size'], TEXT_LIMIT)
    original = dict(path=[name], id='00000001')
    manage(image, dict(op='download', parts=data['parts'], records=[original]), staging)
    raw = staged(staging, original['id']).read_bytes()
    if data['op'] == 'read':
        return check_text(raw)
    check_text(raw, data['expected'])
    return manage(image, dict(data, op='upload', conflict='replace', version=before), staging)


def dispatch(data):
    model, name, drive = data['engine'], data['instance'], data['drive']
    if not re.fullmatch('[a-z0-9._@-]+', model) or not re.fullmatch('s[a-z0-9]+', name):
        raise ValueError('Invalid phone profile.')
    staging = None
    if data['op'] != 'list':
        if not re.fullmatch('[a-f0-9]{32}', data['stage']):
            raise ValueError('Invalid transfer ID.')
        staging = Path.home() / ('card-' + data['stage'])
        if staging.is_symlink() or not staging.is_dir():
            raise ValueError('Invalid transfer folder.')
    validate(data, staging)
    side = Path.cwd() / 'build/instances' / name
    if side.is_symlink() or not (side/'instance.toml').is_file():
        raise ValueError('Start this phone once before opening its files.')
    sys.path[:0] = [str(Path.cwd() / d) for d in ('tools/sydb', 'tools')]
    saved = sys.argv
    sys.argv = ['studio', '--instance', name]
    try:
        import sydb
    finally:
        sys.argv = saved
        os.environ.pop('SYBORG_INSTANCE', None)
        os.environ.pop('SYBORG_DEVICE', None)
    import instance
    inst = instance.read(name)
    if instance.device_id(inst) != model or Path(inst['_dir']).resolve() != side.resolve():
        raise ValueError('This storage belongs to a different phone.')
    client = sydb.Client(str(side))
    if data['live']:
        status = request(client, 'status', 3)
        if not status.get('agent') or status.get('power') != 'on':
            raise ValueError('Wait for the phone to finish starting, then refresh.')
        if drive == '':
            return dict(drives=live_drives(client))
        return LiveFiles(client, drive).manage(data, staging)

    # Never fall back from a failed live request to writing a mounted image.
    if client.alive() or instance.running(inst):
        raise ValueError('Reopen File explorer after the phone has stopped.')
    folder = side / 'drives'
    if drive == '':
        # Selecting a storage size can create a volume. Discovery must not.
        return dict(drives=[letter for letter, file in IMAGES.items() if has_image(folder / file)])
    if drive not in IMAGES:
        raise ValueError('Start the phone to open this drive.')
    if drive == 'E':
        from studio_storage import select_volumes
        select_volumes(side, model, *data['storage'], external_only=True)
    image = folder / IMAGES[drive]
    if not has_image(image):
        raise ValueError('Start this phone once to initialize this drive.')
    if drive == 'C':
        # Do not initialize a blank internal drive or replace the firmware UDA.
        requested = data['storage'][0]
        default = image.parent / '.volumes' / image.name / 'default'
        if ((requested and image.stat().st_size != requested * 1048576)
                or (not requested and default.exists() and not image.samefile(default))):
            raise ValueError('Start the phone once to apply its storage settings.')
    return offline(image, data, staging)


if __name__ == '__main__':
    try:
        response = dispatch(json.loads(sys.stdin.buffer.readline()))
    except Exception as error:
        response = {'error': str(error) or 'Could not open the phone files.'}
    print(json.dumps(response, ensure_ascii=True))
