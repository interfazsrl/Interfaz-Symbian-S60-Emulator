"""Remove only the selected, stopped phone's private files inside the engine."""

import json
import shutil
import sys
import tempfile
from pathlib import Path

from studio_delete_legacy import PROFILE_IDS, legacyTargets
from studio_delete_modern import modernTargets


def transferTargets(engineRoot, name):
    """Only per-instance transfer copies are disposable. Keep shared firmware stores."""
    home = engineRoot.parent
    targets = []
    for folder in (
        home / "incoming" / name,
        home / "packages" / name,
        engineRoot / "build" / "studio-bt" / (name + "-files"),
    ):
        if folder.is_symlink() or folder.resolve() != folder:
            raise ValueError("Invalid transfer folder.")
        if not folder.exists():
            continue
        if not folder.is_dir() or folder.is_mount():
            raise ValueError("Invalid transfer folder.")
        for item in folder.iterdir():
            if item.is_symlink() or not item.is_file():
                raise ValueError("Unexpected transfer file.")
        targets.append(folder)
    log = home / (name + ".log")
    if log.is_symlink() or log.resolve() != log:
        raise ValueError("Invalid phone log.")
    if log.exists():
        if not log.is_file():
            raise ValueError("Invalid phone log.")
        targets.append(log)
    return targets


def removePhone(engineRoot, model, name, *, version="", customCode=""):
    """Validate all paths before moving any data. Restore earlier moves on failure."""
    engineRoot = Path(engineRoot).absolute()
    build = engineRoot / "build"
    if engineRoot.resolve() != engineRoot or build.resolve() != build or not build.is_dir():
        raise ValueError("Invalid engine directory.")
    if model in PROFILE_IDS:
        targets = legacyTargets(engineRoot, model, name, version=version, customCode=customCode)
    else:
        targets = modernTargets(engineRoot, model, name)
    targets.extend(transferTargets(engineRoot, name))
    if not targets:
        # An imported phone may have no writable storage until its first start.
        return

    staging = Path(tempfile.mkdtemp(prefix=".remove-phone-", dir=build))
    moved = []
    try:
        for index, source in enumerate(targets):
            destination = staging / str(index)
            source.rename(destination)
            moved.append((source, destination))
    except OSError:
        for source, destination in reversed(moved):
            destination.rename(source)
        staging.rmdir()
        raise
    shutil.rmtree(staging)


def main():
    engineRoot = Path.cwd()
    sys.path.insert(0, str(engineRoot / "tools"))
    request = json.loads(sys.stdin.buffer.readline())
    model = request["model"]
    name = request["instance"]
    try:
        removePhone(
            engineRoot,
            model,
            name,
            version=request.get("version", ""),
            customCode=request.get("customCode", ""),
        )
    except ValueError as error:
        print(json.dumps({"error": str(error)}))
    except OSError:
        print(json.dumps({"error": "Could not remove the phone files. Check the engine disk."}))
    else:
        print(json.dumps({"removed": name, "model": model}))


if __name__ == "__main__":
    main()
