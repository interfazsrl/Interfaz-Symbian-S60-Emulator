"""Mutate direct children on a stopped phone's transactional FAT image."""
from pathlib import Path

import studio_files as fat


def _requests(operation, records):
    fields = {'rename': {'path', 'new'}, 'delete': {'path'}, 'move': {'path', 'destination'}}
    if (not isinstance(operation, str) or operation not in fields
            or not isinstance(records, list) or not records):
        raise ValueError('Invalid memory card action.')
    items = []
    destination = None
    sources, targets = set(), set()
    for record in records:
        if not isinstance(record, dict) or set(record) != fields[operation]:
            raise ValueError('Invalid memory card item.')
        path = fat._parts(record['path'])
        if len(path) != 1:
            raise ValueError('Select a direct child of the current folder.')
        name = path[0]
        if name.casefold() in sources:
            raise ValueError('The same item was selected twice.')
        sources.add(name.casefold())
        if operation == 'move':
            folder = fat._parts(record['destination'])
            if destination is not None and destination != folder:
                raise ValueError('Choose one destination folder for the selection.')
            destination = folder
        if operation == 'rename':
            new = fat._parts([record['new']])[0]
            if new.casefold() in targets:
                raise FileExistsError(f'The name {new} was requested twice.')
            targets.add(new.casefold())
        else:
            new = None
        items.append((name, new))
    return items, destination


def _lookup(entries, aliases, name):
    key = name.casefold()
    item = entries.get(key)
    if not item and key in aliases:
        raise FileExistsError(f'{name} is a short name for another item.')
    # A Unicode case fold can merge different spellings, such as ss and ß.
    if item and item['name'].lower() != name.lower():
        raise FileExistsError(f'{name} conflicts with a different spelling.')
    return item


def _signature(entries):
    # FAT may update timestamps on the destination and its parent.
    return {(entry['name'], entry['dir'], entry['size']) for entry in entries}


def _temporary_name(entries, aliases, planned):
    for i in range(1 << 20):
        key = f'ifz{i:05x}.tmp'
        if key not in entries and key not in aliases and key not in planned:
            return key.upper()
    raise OSError('Could not reserve a temporary name on the memory card.')


def execute(drive, operation, parts, records, staging, *, stats=None):
    """Validate all paths and collisions before the first write. The caller
    only commits its working copy after verification of both directories.
    """
    folder = fat._parts(parts)
    items, destination = _requests(operation, records)
    if Path(staging).is_symlink():
        raise ValueError('Invalid file staging folder.')
    cache = {}

    def contents(path):
        if path not in cache:
            entries, aliases, _ = fat._listing(drive, path)
            if entries and not aliases:
                raise OSError('Could not verify short names on the memory card.')
            cache[path] = entries, aliases
        return cache[path]

    def resolve(path):
        parent = ()
        for component in path:
            item = _lookup(*contents(parent), component)
            if not item or not item['dir']:
                raise NotADirectoryError(component)
            parent += fat._parts([item['name']])
        return parent

    root = resolve(folder)
    target = root if destination is None else resolve(destination)
    if operation == 'move' and root == target:
        raise ValueError('Choose a different destination folder.')
    source_entries, source_aliases = contents(root)
    target_entries, target_aliases = contents(target)
    remaining = source_entries.copy()
    expected = remaining if target == root else target_entries.copy()
    plan = []
    for requested, new in items:
        item = _lookup(source_entries, source_aliases, requested)
        if not item:
            raise FileNotFoundError(requested)
        name = item['name']
        src = root + fat._parts([name])
        if item['dir'] and target[:len(src)] == src:
            raise ValueError('A folder cannot be moved into itself or a subfolder.')
        del remaining[name.casefold()]
        if operation == 'delete':
            plan.append(('mdeltree' if item['dir'] else 'mdel', fat._remote(src)))
            continue
        new = new or name
        key = new.casefold()
        clash = _lookup(target_entries, target_aliases, new)
        if clash is not None and clash is not item:
            raise FileExistsError(f'{new} already exists in the destination folder.')
        expected[key] = dict(item, name=new)
        if clash is item:
            if name == new:
                continue
            # mtools may skip an in-place case change. Use a vacant 8.3
            # name on the working copy, then move it to the desired spelling.
            temp = root + (_temporary_name(source_entries, source_aliases, expected),)
            plan.append(('mren', '-D', 's', fat._remote(src), fat._remote(temp, literal=True)))
            src = temp
        plan.append(('mren' if target == root else 'mmove', '-D', 's',
                     fat._remote(src), fat._remote(target + (new,), literal=True)))

    for command in plan:
        fat._run(drive, *command)
    # A skipped name collision can return success. Check all siblings too,
    # including those whose names resemble a wildcard or DOS alias.
    if target != root and _signature(fat._listing(drive, target)[0].values()) != _signature(expected.values()):
        raise OSError('Could not verify the destination folder on the memory card.')
    result = fat.execute(drive, 'list', parts, [], staging, stats=stats)
    if _signature(result) != _signature(remaining.values()):
        raise OSError('Could not verify the changes on the memory card.')
    return result
