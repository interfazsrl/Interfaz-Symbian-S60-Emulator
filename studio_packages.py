"""Run one native, interactive installation in an existing phone session."""

import json
import re
import struct
import sys
import threading
import zlib
from pathlib import Path, PureWindowsPath

from studio_live import TOKEN, agent, install, request


def packageInfo(path):
    """Read the SIS UID and declared executables. Never extract or modify the payload."""
    limit = 4 * 1024 * 1024
    with path.open("rb") as sourceFile:
        head = sourceFile.read(24)
        if len(head) != 24 or int.from_bytes(head[:4], "little") != 0x10201A7A:
            return None, set()
        uid = int.from_bytes(head[8:12], "little") or None
        # The SISContents field starts with optional checksum fields and
        # the compressed controller. Bound both compressed and expanded size.
        if int.from_bytes(head[16:20], "little") != 12:
            return uid, set()
        for _ in range(3):
            field = sourceFile.read(8)
            if len(field) != 8:
                return uid, set()
            kind, size = struct.unpack("<II", field)
            if kind == 3:
                break
            if kind not in (33, 34) or size > 16:
                return uid, set()
            sourceFile.seek((size + 3) & ~3, 1)
        if kind != 3 or not 12 <= size <= limit:
            return uid, set()
        body = sourceFile.read(size)
        if len(body) != size:
            return uid, set()
        method, length = struct.unpack_from("<IQ", body)
        if method not in (0, 1) or length > limit:
            return uid, set()
        data = body[12:]
        if method:
            try:
                stream = zlib.decompressobj()
                data = stream.decompress(data, limit + 1)
                if not stream.eof:
                    return uid, set()
            except zlib.error:
                return uid, set()
        if len(data) != length:
            return uid, set()
        # A target is a UTF-16LE SISString. Inspect only complete fields.
        executables = set()
        for match in re.finditer(rb"\x01\x00\x00\x00", data):
            start = match.start()
            if start % 4:
                continue
            count = int.from_bytes(data[start + 4 : start + 8], "little")
            if not 30 <= count <= 512 or count % 2:
                continue
            target = data[start + 8 : start + 8 + count].decode("utf-16le", "replace").casefold()
            if re.fullmatch(r"[!ce]:\\sys\\bin\\[^\\/\x00]+\.exe", target):
                executables.add(PureWindowsPath(target).name)
        return uid, executables


def applications(client):
    apps = {}
    try:
        items = agent(client, "apps", timeout=18)["items"]
    except (RuntimeError, OSError, KeyError):
        # A missing snapshot must not block opening the native installer or
        # cause an already installed application to be classified as new.
        return None
    for item in items:
        uid = str(item.get("uid", ""))
        if re.fullmatch(r"(?:0x)?[0-9a-f]{1,8}", uid, re.I):
            apps[int(uid, 16)] = (item.get("path") or "").casefold()
    return apps


def registry(client, uid):
    """Compare registration metadata so a cancelled reinstall cannot start an old app."""
    if not uid:
        return None
    try:
        folder = "C:\\sys\\install\\sisregistry\\%08x" % uid
        files = agent(client, "ls", [folder], timeout=6)["items"]
    except (RuntimeError, OSError, KeyError) as errorDetail:
        if str(errorDetail).startswith(("ls: error -1 ", "ls: error -12 ")):
            return ()
        return None
    return tuple(
        sorted(
            (fileEntry["name"], fileEntry.get("size"), fileEntry.get("mtime"))
            for fileEntry in files
            if fileEntry.get("type") == "file"
        )
    )


def chooseApp(info, before, after, updated):
    """Do not launch a random new app, a theme or an ambiguous suite."""
    uid, targets = info
    if not after or (before is None and not updated):
        return None
    candidates = []
    for app, path in after.items():
        if not app or not re.fullmatch(r"[ce]:\\sys\\bin\\[^\\/]+\.exe", path):
            continue
        if not updated and before.get(app) == path:
            continue
        if targets and PureWindowsPath(path).name not in targets:
            continue
        if app == uid:
            return app
        if targets:
            candidates.append(app)
    if len(candidates) == 1:
        return candidates[0]
    else:
        return None


def perform(client, staged, run, done):
    info = packageInfo(staged)
    before = applications(client)
    stamp = registry(client, info[0])
    install(client, staged, done)
    # The installer closes both on approval and on rejection. Only an actual
    # registration is evidence of success. AppArc can lag the package registry.
    updated = False
    for _ in range(6):
        if done.wait(0.6):
            return "Interrupted"
        current = registry(client, info[0])
        updated = bool(current and stamp is not None and current != stamp)
        target = chooseApp(info, before, applications(client), updated)
        if target:
            if not run:
                return "Installed"
            try:
                launched = agent(client, "launch", [f"{target:08x}"], timeout=12)
            except (RuntimeError, OSError):
                return "Installed, launch failed"
            if int(str(launched.get("uid", "0")), 16) == target:
                return "Launched"
            else:
                return "Installed, launch unconfirmed"
        if updated and not run:
            return "Installed"
    if updated:
        return "Installed, no unique app"
    return "Installation not confirmed"


def main(instance, token, launch):
    if (
        not re.fullmatch("s[a-z0-9]+", instance)
        or not TOKEN.fullmatch(token)
        or launch not in ("0", "1")
    ):
        raise ValueError("Invalid package request.")
    side = Path.cwd() / "build/instances" / instance
    path = side / token
    if not path.is_file() or path.is_symlink() or not 0 < path.stat().st_size <= 268435456:
        raise ValueError("Invalid package file.")
    sys.path.insert(0, str(Path("tools/sydb").resolve()))
    sys.argv = ["studio", "--instance", instance]
    import sydb

    client = sydb.Client(str(side))
    status = request(client, "status", 3)
    if status.get("state") != "idle" or not status.get("agent"):
        raise RuntimeError("Phone disconnected.")
    return perform(client, path, launch == "1", threading.Event())


if __name__ == "__main__":
    try:
        result = main(*sys.argv[1:])
    except (OSError, KeyError, RuntimeError, TypeError, ValueError) as error:
        print(json.dumps({"error": str(error)[:200]}))
    else:
        print(json.dumps({"result": result}))
