"""Identify a stopped EKA1 phone's private files without changing them."""

import hashlib
import json
import os
import re
import socket
from pathlib import Path

PROFILE_IDS = {
    "ngage": "snem4",
    "ngageqd": "srh29",
    "nokia3650": "snhl8",
    "nokia6600": "snhl10",
    "nokia7650": "snhl2na",
    "nokian70": "srm84",
    "nokia6630": "srm1",
}
CARD_MODELS = {"ngage", "ngageqd", "nokia3650", "nokia6600"}
PROC = Path("/proc")


def _checkPath(path):
    if path.is_symlink() or path.is_junction() or path.resolve() != path or path.is_mount():
        raise ValueError("Unsafe phone storage path.")


def _checkTree(folder):
    _checkPath(folder)
    if not folder.is_dir():
        raise ValueError("Invalid phone folder.")
    for item in folder.iterdir():
        if item.is_dir():
            _checkTree(item)
        else:
            _checkPath(item)
            if not item.is_file() and not item.is_socket():
                raise ValueError("Unexpected phone file.")


def _checkStopped(session):
    # A stale control socket can survive a crash. A live daemon accepts status requests.
    control = session / "ctl"
    if control.exists():
        if not control.is_socket():
            raise ValueError("Invalid phone control socket.")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(2)
            try:
                client.connect(str(control))
            except ConnectionRefusedError:
                pass
            else:
                client.sendall(b'{"op":"status"}\n')
                client.recv(4096)
                raise ValueError("Stop the virtual phone before deleting it.")

    # QEMU starts before the control socket opens. Match the session as well as
    # the PID because an unrelated process can reuse an old phone's PID.
    marker = session / "qemu.pid"
    if not marker.exists():
        return
    if not marker.is_file():
        raise ValueError("Invalid phone process marker.")
    processId = marker.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[1-9][0-9]{0,8}", processId):
        raise ValueError("Invalid phone process marker.")
    try:
        arguments = (PROC / processId / "cmdline").read_bytes().split(b"\0")
    except FileNotFoundError:
        return
    sessionPath = os.fsencode(session) + os.fsencode(os.sep)
    if any(sessionPath in argument for argument in arguments):
        raise ValueError("Stop the virtual phone before deleting it.")


def _phoneVolumes(folder, model, name):
    _checkPath(folder)
    if not folder.exists():
        return []
    targets = []
    for path in folder.iterdir():
        if path.name != name + ".flash":
            if model not in CARD_MODELS:
                continue
            match = re.fullmatch(re.escape(name) + r"(?:\.([1-9][0-9]{1,3}))?\.mmc\.img", path.name)
            if not match:
                continue
            if match[1] and not 16 <= int(match[1]) <= 1024:
                continue
        _checkPath(path)
        if not path.is_file():
            raise ValueError("Invalid phone storage file.")
        targets.append(path)
    return targets


def _verifyVariant(folder, model, version, customCode):
    """Rebuild studio.variants.variantId from the guest's saved import manifest."""
    if not isinstance(version, str) or len(version) > 42:
        raise ValueError("Invalid EKA1 firmware version.")
    if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,10}){0,6}", version):
        raise ValueError("Invalid EKA1 firmware version.")
    manifest = folder / "variant.json"
    if not manifest.is_file() or manifest.stat().st_size > 65536:
        raise ValueError("Missing or invalid EKA1 firmware manifest.")
    details = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(details, dict) or details.get("model") != model:
        raise ValueError("The firmware belongs to a different phone.")
    files = details.get("files")
    hashes = details.get("hashes")
    if not isinstance(files, list) or len(files) != 2:
        raise ValueError("Expected a core and a language pack.")
    if not isinstance(hashes, list) or len(hashes) != 2:
        raise ValueError("Missing EKA1 firmware checksums.")

    identity = hashlib.sha256()
    identity.update(model.encode("utf-8") + b"\0")
    identity.update(version.encode("utf-8") + b"\0")
    if customCode:
        identity.update(customCode.encode("utf-8") + b"\0")
    for filename, checksum in zip(files, hashes, strict=True):
        if not isinstance(filename, str) or not re.fullmatch(r"[\w][\w .()+-]{0,229}", filename):
            raise ValueError("Invalid EKA1 firmware filename.")
        if not isinstance(checksum, str) or not re.fullmatch(r"[a-f0-9]{64}", checksum):
            raise ValueError("Invalid EKA1 firmware checksum.")
        identity.update(filename.encode("utf-8") + b"\0")
        identity.update(bytes.fromhex(checksum))
    expectedName = PROFILE_IDS[model] + "v" + identity.hexdigest()[:12]
    if folder.name != expectedName or files[0].casefold() == files[1].casefold():
        raise ValueError("The saved firmware does not match this phone profile.")


def legacyTargets(engineRoot, model, name, *, version="", customCode=""):
    """Return exact targets for one validated firmware instance under the caller's lock."""
    if not isinstance(model, str) or not isinstance(name, str):
        raise ValueError("Invalid EKA1 phone identifiers.")
    prefix = PROFILE_IDS.get(model)
    if not prefix or not re.fullmatch(prefix + r"(?:v[0-9a-f]{12})?", name):
        raise ValueError("The selected phone does not match the EKA1 instance.")
    if not isinstance(customCode, str) or not re.fullmatch(r"[A-Z0-9-]{0,14}", customCode):
        raise ValueError("Invalid EKA1 product code.")
    if customCode and name == prefix:
        raise ValueError("Custom profiles cannot own stock phone files.")
    engineRoot = Path(engineRoot).absolute()
    build = engineRoot / "build"
    legacy = build / "ngage"
    session = legacy / ("sess-phone-" + name)
    try:
        for folder in (engineRoot, build, legacy, session):
            _checkPath(folder)
        targets = _phoneVolumes(legacy / "phones", model, name)
        if session.exists():
            _checkTree(session)
            owner = session / "model"
            if not owner.is_file() or owner.read_text(encoding="utf-8").strip() != model:
                raise ValueError("Cannot verify the owner of the saved phone session.")
            _checkStopped(session)
            targets.append(session)

        # Stock ROM extractions live under eka1/ and are never private targets.
        if name != prefix:
            variants = build / "legacy-variants"
            _checkPath(variants)
            variant = variants / name
            _checkTree(variant)
            _verifyVariant(variant, model, version, customCode)
            targets.append(variant)
        return targets
    except (OSError, RuntimeError) as errorDetails:
        raise ValueError("Cannot verify the phone files or running state.") from errorDetails
