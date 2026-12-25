"""Run card edits on a private copy and publish only verified results."""

import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from studio_files import execute as files


def fingerprint(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def change(drive, request, staging):
    operation = request["op"]
    result = {}
    if operation in ("rename", "delete", "move"):
        from studio_file_actions import execute

        items = execute(
            drive, operation, request["parts"], request["records"], staging, stats=result
        )
    else:
        items = files(
            drive,
            operation,
            request["parts"],
            request["records"],
            staging,
            stats=result,
            conflict=request.get("conflict", "error"),
        )
    return dict(result, entries=items)


def manage(drive, request, staging):
    if request["op"] in ("list", "download", "export"):
        return change(drive, request, staging)
    base, _, offset = str(drive).partition("@@")
    image = Path(base)
    if image.is_symlink() or not image.is_file():
        raise ValueError("Invalid card file.")
    before = fingerprint(image)
    if "version" in request and request["version"] != list(before):
        raise ValueError("The card changed during confirmation. Refresh and retry.")
    library = image.parent / ".volumes" / image.name
    aliases = []
    if library.is_dir() and not offset:
        if library.is_symlink() or library.parent.is_symlink():
            raise ValueError("Invalid card library.")
        aliases = [
            candidatePath
            for candidatePath in library.iterdir()
            if not candidatePath.is_symlink() and candidatePath.samefile(image)
        ]
    if len(aliases) > 1 or image.stat().st_nlink != len(aliases) + 1:
        raise ValueError("Unexpected links to the memory card. The card was left untouched.")
    with TemporaryDirectory(prefix=".card-edit-", dir=image.parent) as temp:
        work = Path(temp) / "new"
        subprocess.run(
            ["cp", "--reflink=auto", "--sparse=always", "--", image, work],
            capture_output=True,
            check=True,
            timeout=300,
        )
        if offset:
            offsetSuffix = "@@" + offset
        else:
            offsetSuffix = ""
        spec = str(work) + offsetSuffix
        result = change(spec, request, staging)
        if result.get("conflicts"):
            result["version"] = list(before)
            return result
        if fingerprint(image) != before or work.stat().st_size != before[2]:
            raise OSError("The card changed. Refresh and try again.")
        with work.open("rb") as data:
            os.fsync(data.fileno())
        if aliases:
            # The active E: volume and its stored capacity must stay hard-linked.
            original = Path(temp) / "original"
            updated = Path(temp) / "updated"
            os.link(image, original)
            os.link(work, updated)
            os.replace(updated, aliases[0])
            try:
                os.replace(work, image)
            except OSError:
                os.replace(original, aliases[0])
                raise
        else:
            os.replace(work, image)
    return result
