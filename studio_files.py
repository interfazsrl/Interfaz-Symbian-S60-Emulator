"""Browse and transfer FAT files with mtools while the phone is stopped."""

import os
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path


def _parts(items):
    if not isinstance(items, list):
        raise ValueError("Expected a list of folder or file names.")
    for item in items:
        if (
            not isinstance(item, str)
            or not item
            or item.endswith((" ", "."))
            or not item.isprintable()
            or any(character in item for character in '\\/:*?"<>|')
            or len(item.encode("utf-16-le")) > 510
        ):
            raise ValueError("Invalid FAT file or folder name.")
    return tuple(items)


def _remote(parts, *, literal=False):
    # mtools resolves all parent components as patterns, including on writes.
    # Only the new file or folder's final name is a literal.
    names = [name.replace("[", "[[]") for name in parts]
    if literal and names:
        names[-1] = parts[-1]
    return "::/" + "/".join(names)


def _run(drive, command, *args):
    result = subprocess.run(
        [command, "-i", str(drive), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=600,
        env=dict(os.environ, LC_ALL="C.UTF-8", TZ="UTC"),
    )
    if result.returncode:
        reason = result.stderr.decode("utf-8", "replace").strip()[-400:]
        raise OSError(f"{command} failed on the memory card. {reason}")
    return result.stdout.decode("utf-8")


# The 8.3 name is followed by a size or <DIR>, a date, and a time. Use the
# separate bare listing for actual Unicode names, spaces and long extensions.
_ROW = re.compile(
    r"^(.+?)\s+(<DIR>|\d+)\s+(\d{1,4}[-./]\d{1,2}[-./]\d{1,4})"
    r"\s+(\d{1,2}):(\d{2})([ap]m?)?",
    re.I,
)


def _modified(date, hour, minute, suffix):
    firstDatePart, middleDatePart, lastDatePart = re.split("[-./]", date)
    if len(firstDatePart) == 4:
        year, month, day = int(firstDatePart), int(middleDatePart), int(lastDatePart)
    else:
        month, day, year = int(firstDatePart), int(middleDatePart), int(lastDatePart)
        if month > 12 or "." in date:
            day, month = month, day
        if len(lastDatePart) == 2:
            if year >= 80:
                century = 1900
            else:
                century = 2000
            year = year + century
    hourValue = int(hour)
    if suffix:
        if suffix.lower().startswith("p"):
            afternoonOffset = 12
        else:
            afternoonOffset = 0
        hourValue = hourValue % 12 + afternoonOffset
    try:
        return datetime(year, month, day, hourValue, int(minute)).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return None  # some old cards have unset dates


def _listing(drive, parts):
    # A name with an escaped '[' is still a pattern to mdir. A trailing
    # slash makes it enumerate the contents instead of the directory itself.
    if parts:
        directorySeparator = "/"
    else:
        directorySeparator = ""
    path = _remote(parts) + directorySeparator
    bare = _run(drive, "mdir", "-a", "-b", path)
    details = _run(drive, "mdir", "-a", path)
    names = []
    for line in bare.splitlines():
        name = line.rstrip("/").rsplit("/", 1)[-1]
        if name and name not in (".", ".."):
            names.append((name, line.endswith("/")))
    rows = []
    for line in details.splitlines():
        match = _ROW.match(line)
        if match and match[1].strip() not in (".", ".."):
            rows.append(match.groups())
    entries, aliases = {}, set()
    for index, (name, folder) in enumerate(names):
        size = modified = None
        if len(rows) == len(names):
            short, field, *stamp = rows[index]
            modified = _modified(*stamp)
            folder = field.upper() == "<DIR>"
            if not folder:
                size = int(field)
            aliases.add(".".join(short.split()).casefold())
        if name.casefold() in entries:
            raise ValueError(f"The card contains ambiguous names for {name}.")
        entries[name.casefold()] = dict(name=name, dir=folder, size=size)
        if modified is not None:
            entries[name.casefold()]["modified"] = modified
    available = re.search(r"(?m)^\s*([\d ]+) bytes free\s*$", details)
    if available:
        return entries, aliases, int(available[1].replace(" ", ""))
    else:
        return entries, aliases, None


def execute(drive, operation, parts, records, staging, *, stats=None, conflict="error"):
    """Run a batch relative to parts, then return that directory's direct children."""
    root = _parts(parts)
    if operation not in ("list", "mkdir", "upload", "download", "export") or not isinstance(
        records, list
    ):
        raise ValueError("Invalid file manager request.")
    if conflict not in ("error", "ask", "replace", "skip"):
        raise ValueError("Invalid file conflict action.")
    if bool(records) != (operation != "list"):
        raise ValueError("Invalid number of memory card items.")
    # Phone Explorer lists a stopped drive without opening a transfer session.
    if operation != "list":
        if staging is None:
            raise ValueError("Missing file staging folder.")
        staging = Path(staging)
        if staging.is_symlink():
            raise ValueError("Invalid file staging folder.")

    cache = {}

    def contents(folder):
        if folder not in cache:
            cache[folder] = _listing(drive, folder)
        return cache[folder]

    def lookup(folder, component):
        entries, aliases, _ = contents(folder)
        key = component.casefold()
        if key not in entries and key in aliases:
            raise FileExistsError(f"{component} is a short name for another item.")
        return entries.get(key)

    def listing():
        entries, _, free = contents(root)
        if stats is not None:
            stats["free"] = free

        def directoryEntrySortKey(directoryEntry):
            return (not directoryEntry["dir"], directoryEntry["name"].casefold())

        return sorted(entries.values(), key=directoryEntrySortKey)

    for componentIndex, component in enumerate(root):
        if not (lookup(root[:componentIndex], component) or {}).get("dir"):
            raise NotADirectoryError(component)

    if operation == "export":
        if stats is None:
            raise ValueError("Export requires a manifest destination.")
        pending = []
        seen = set()
        for record in records:
            if not isinstance(record, dict) or set(record) != {"path"}:
                raise ValueError("Invalid export selection.")
            selection = _parts(record["path"])
            if len(selection) != 1 or selection[0].casefold() in seen:
                raise ValueError("Choose distinct items in the current folder.")
            seen.add(selection[0].casefold())
            pending.append(selection)
        pending.reverse()
        records = []
        count = 0
        while pending:
            selection = pending.pop()
            parent = root + selection[:-1]
            entry = lookup(parent, selection[-1])
            if entry is None:
                raise FileNotFoundError(selection[-1])
            relative = selection[:-1] + _parts([entry["name"]])
            record = {"path": list(relative)}
            if entry.get("modified"):
                record["modified"] = entry["modified"]
            records.append(record)
            if entry["dir"]:
                children = contents(root + relative)[0]
                pending.extend(relative + (child["name"],) for child in reversed(children.values()))
            else:
                count = count + 1
                record["id"] = f"{count:08d}"

    # Check the whole batch before writing. Parents can be implicit, including
    # empty subdirectories sent before or after their contents.
    required = {}
    ids = set()
    created = set()
    for record in records:
        if not isinstance(record, dict) or not record.get("path"):
            raise ValueError("Missing relative path.")
        relative = _parts(record["path"])
        isFile = "id" in record
        if (operation == "mkdir" and isFile) or (operation == "download" and not isFile):
            raise ValueError("Invalid item type.")
        if operation == "mkdir":
            created.add(root + relative)
        local = None
        if isFile:
            token = record["id"]
            if not isinstance(token, str) or not re.fullmatch("[0-9]{8}", token) or token in ids:
                raise ValueError("Invalid or repeated file ID.")
            ids.add(token)
            local = staging / token
            if local.is_symlink() or (operation == "upload" and not local.is_file()):
                raise ValueError("Missing or invalid staged file.")
            if operation in ("download", "export") and local.exists():
                raise FileExistsError(token)
        for index in range(1, len(relative) + 1):
            path = root + relative[:index]
            key = tuple(part.casefold() for part in path)
            if index == len(relative):
                source = local
            else:
                source = None
            if key in required and (source is not None or required[key] != (path, None)):
                raise FileExistsError(path[-1])
            required[key] = (path, source)

    missing, transfers = set(), []
    conflicts, skipped, replacements = [], set(), {}
    for path, local in required.values():
        if path[:-1] in skipped:
            skipped.add(path)
            continue
        if path[:-1] in missing:
            current = None
        else:
            current = lookup(path[:-1], path[-1])
        if operation in ("download", "export"):
            if not current or current["dir"] != (local is None):
                raise FileNotFoundError(path[-1])
        elif current:
            if local is None and current["dir"] and path not in created:
                continue
            if operation != "upload" or conflict == "error":
                raise FileExistsError(f"{path[-1]} already exists on the card.")
            if conflict in ("ask", "skip"):
                conflicts.append(list(path[len(root) :]))
                skipped.add(path)
                continue
            if current["dir"] or local is None:
                raise FileExistsError(f"{path[-1]} cannot replace a different kind of item.")
            # Only actual file collisions qualify for -o. Never upgrade a
            # short alias or a broader Unicode case-fold match to overwrite.
            if current["name"].lower() != path[-1].lower():
                raise FileExistsError(f"{path[-1]} conflicts with a different spelling.")
            replacements[path] = current
        elif local is None:
            missing.add(path)
        if local is not None:
            transfers.append((path, local))

    if operation == "upload":
        if stats is not None:
            stats.update(conflicts=[], skipped=0, replaced=0, uploaded=0)
        if conflict == "ask" and conflicts:
            if stats is not None:
                stats["conflicts"] = conflicts
            return listing()

        def growth(item):
            path, local = item
            return local.stat().st_size - (replacements.get(path, {}).get("size") or 0)

        free = contents(root)[2]
        if free is not None and sum(map(growth, transfers)) > free:
            raise ValueError(
                "Not enough free space on the card. Choose fewer files or a larger card."
            )
        if replacements:
            transfers.sort(key=growth)  # replace shrinking files before adding larger ones
    for folder in sorted(missing, key=len):
        _run(drive, "mmd", _remote(folder, literal=True))
    if operation in ("download", "export"):
        staging.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=staging) as temporaryPath:
            for path, local in transfers:
                fresh = Path(temporaryPath) / local.name
                _run(drive, "mcopy", "-m", _remote(path), str(fresh))
                expected = lookup(path[:-1], path[-1])["size"]
                if expected is not None and fresh.stat().st_size != expected:
                    raise OSError(f"Incomplete download of {path[-1]}.")
                os.link(fresh, local)
        if operation == "export":
            stats["manifest"] = records
    elif operation == "upload":
        for path, local in transfers:
            if path in replacements:
                target = path[:-1] + (replacements[path]["name"],)
                _run(
                    drive, "mcopy", "-m", "-o", str(local.absolute()), _remote(target, literal=True)
                )
            else:
                _run(
                    drive,
                    "mcopy",
                    "-m",
                    "-D",
                    "s",
                    str(local.absolute()),
                    _remote(path, literal=True),
                )
    if operation in ("mkdir", "upload"):
        cache.clear()
        for path, local in required.values():
            if path in skipped:
                continue
            saved = lookup(path[:-1], path[-1])
            if (
                not saved
                or saved["dir"] != (local is None)
                or local is not None
                and saved["size"] not in (None, local.stat().st_size)
            ):
                raise OSError(f"Could not verify {path[-1]} on the memory card.")
    if operation == "upload" and stats is not None:
        stats.update(
            skipped=len(ids) - len(transfers),
            replaced=len(replacements),
            uploaded=len(transfers) - len(replacements),
        )
    return listing()
