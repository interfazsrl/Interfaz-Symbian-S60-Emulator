"""Identify the private directory of a stopped Syborg phone without changing it."""

import os
import re
from pathlib import Path

PROC = Path("/proc")
BOARDS = {
    "nokia-3250-rm38",
    "nokia-n93-rm55",
    "nokia-n73-rm132",
    "nokia-n95-rm159",
    "nokia-n95-8gb-rm320",
    "nokia-e71-rm346",
    "nokia-5800-rm356",
    "nokia-e72-rm530",
    "nokia-808-rm807",
}


def _validateRoute(model, name):
    if not isinstance(model, str) or not isinstance(name, str):
        raise ValueError("Invalid phone selection.")
    board, separator, firmware = model.partition("@")
    if board not in BOARDS or not re.fullmatch(r"s[a-z0-9]{1,63}", name):
        raise ValueError("Unknown phone profile.")
    profileId = "s" + board.rsplit("-", 1)[1]
    if separator:
        variant = re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,10}){0,6}-ifz-([a-f0-9]{12})", firmware)
        if not variant or not name.endswith("v" + variant[1]):
            raise ValueError("The firmware does not match the selected phone.")
        profileIdFromName = name.removesuffix("v" + variant[1])
        if re.fullmatch(r"su[a-z0-9]{1,14}", profileIdFromName):
            return
    else:
        profileIdFromName = name
    if profileIdFromName != profileId:
        raise ValueError("The selected phone does not match its board.")


def _checkContents(folder):
    for entry in folder.iterdir():
        if entry.is_symlink() or entry.is_mount():
            raise ValueError("The phone contains a linked or mounted path.")
        if entry.is_dir():
            _checkContents(entry)


def _checkProcess(folder, processId):
    # A previous boot can leave a PID that now belongs to a different process.
    if not PROC.is_dir():
        raise ValueError("Could not verify the phone process.")
    process = PROC / processId
    try:
        command = (process / "cmdline").read_bytes()
    except FileNotFoundError:
        if process.exists():
            raise ValueError("Could not verify the phone process.") from None
        return
    if not command.endswith(b"\0") or command.startswith(b"\0"):
        raise ValueError("Could not verify the phone process.")
    arguments = command[:-1].split(b"\0")
    session = os.fsencode(folder)
    if b"_daemon" in arguments:
        if arguments.count(b"--session") != 1:
            raise ValueError("Could not verify the phone session.")
        position = arguments.index(b"--session") + 1
        if position >= len(arguments) or not os.path.isabs(arguments[position]):
            raise ValueError("Could not verify the phone session.")
        if os.path.normpath(arguments[position]) == session:
            raise ValueError("Stop the phone before deleting it.")

    # QEMU embeds the session path inside socket and drive arguments.
    prefix = session + os.fsencode(os.sep)
    for argument in arguments:
        if argument == session or prefix in argument:
            raise ValueError("Stop the phone before deleting it.")


def _checkStopped(folder):
    # A daemon can exit before its QEMU child. Check both endpoints without
    # connecting to them or sending commands to the running phone.
    pidFile = folder / "daemon.pid"
    if pidFile.exists():
        if not pidFile.is_file():
            raise ValueError("Could not verify the phone process.")
        processId = pidFile.read_text(encoding="ascii").strip()
        if not re.fullmatch(r"[1-9][0-9]{0,8}", processId):
            raise ValueError("Could not verify the phone process.")
        _checkProcess(folder, processId)
    endpoints = {folder / "ctl.sock", folder / "qmp.sock"}
    for endpoint in endpoints:
        if endpoint.exists() and not endpoint.is_socket():
            raise ValueError("Could not verify the phone session.")
    if any(endpoint.exists() for endpoint in endpoints):
        with (PROC / "net/unix").open(encoding="utf-8", errors="replace") as sockets:
            for line in sockets:
                fields = line.rstrip().split(maxsplit=7)
                if len(fields) != 8:
                    continue
                socketPath = Path(fields[7])
                if socketPath.parent.name == folder.name and socketPath.name in (
                    "ctl.sock",
                    "qmp.sock",
                ):
                    raise ValueError("Stop the phone before deleting it.")


def modernTargets(engineRoot, model, name):
    """Keep the shared ROM, firmware store and all other phone instances intact."""
    _validateRoute(model, name)
    root = Path(engineRoot).absolute()
    folder = root / "build" / "instances" / name
    try:
        if folder.is_symlink() or folder.resolve() != folder:
            raise ValueError("Invalid phone storage path.")
        if not folder.exists():
            return []
        manifest = folder / "instance.toml"
        if not folder.is_dir() or folder.is_mount() or not manifest.is_file():
            raise ValueError("The phone has no valid instance settings.")
        _checkContents(folder)
        import instance

        if Path(instance.idir(name)).absolute() != folder:
            raise ValueError("The engine uses a different phone storage directory.")
        try:
            settings = instance.read(instance.valid_name(name))
            owner = instance.device_id(settings)
        except (
            instance.InstanceError,
            instance.devmodel.DeviceError,
            KeyError,
            TypeError,
        ) as error:
            raise ValueError("Could not verify the owner of the saved phone.") from error
        if (
            settings.get("schema") != 1
            or settings.get("name") != name
            or Path(settings["_dir"]) != folder
            or owner != model
        ):
            raise ValueError("The saved instance belongs to a different phone.")
        marker = folder / "device"
        if marker.exists():
            if not marker.is_file() or marker.read_text(encoding="utf-8").strip() != model:
                raise ValueError("The saved drives belong to a different phone.")
        _checkStopped(folder)
    except (OSError, RuntimeError) as error:
        raise ValueError("Could not verify the phone's storage or session.") from error
    return [folder]
