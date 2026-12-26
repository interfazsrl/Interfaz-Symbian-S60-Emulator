"""Read the selected phone startup trace without starting or changing the phone."""

import configparser
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime

import machine
import studio
from studio import devices, profiles, variants

# The portable launcher lives in docs/support. Standalone copies live beside the app.
root = devices.ROOT
local = devices.DATA
limit = 2 * 1024 * 1024
states = {
    "201": "Starter",
    "202": "Critical apps starting",
    "211": "Critical phase passed",
    "213": "Phone ready",
    "212": "Startup UI finished",
    "203": "Standby",
    "252": "Fatal startup state",
}


def acceleration():
    try:
        with (local / "vm/vm.log").open("rb") as source:
            data = source.read(65536).decode("ascii", errors="replace")
    except OSError:
        return "Unavailable"
    result = "Unknown"
    for line in data.lower().splitlines():
        if "windows hypervisor platform accelerator is operational" in line:
            result = "WHPX"
        elif "falling back to tcg" in line:
            result = "TCG (software)"
    return result


@dataclass(frozen=True)
class Session:
    phone: devices.Phone
    version: str
    variant: str
    instance: str
    serialPath: str
    running: bool


def runningPhone(connection, directory, legacy):
    """Match both the PID and the actual session path. PID files survive some exits."""
    if legacy:
        pidFile = "qemu.pid"
    else:
        pidFile = "daemon.pid"
    try:
        with connection.open(directory + "/" + pidFile, "rb") as stream:
            processId = stream.read(24).strip()
        if not re.fullmatch(rb"[1-9][0-9]{0,8}", processId):
            return False
        path = "/proc/" + processId.decode("ascii") + "/cmdline"
        with connection.open(path, "rb") as stream:
            arguments = stream.read(16384).split(b"\0")
    except OSError:
        return False
    suffix = b"/" + directory.encode("ascii")
    if legacy:
        return any(argument.endswith(suffix + b"/serial") for argument in arguments)
    return b"_daemon" in arguments and any(argument.endswith(suffix) for argument in arguments)


def phoneSessions(connection):
    available = []
    for phone in devices.PHONES:
        if not phone.engine or not phone.state.is_file():
            continue
        try:
            profile = json.loads(phone.state.read_text(encoding="utf-8-sig"))
            if not isinstance(profile, dict) or profile.get("model") != phone.engine:
                continue
            version = profile["firmware"]
            variant = profile.get("variant") or ""
            if not re.fullmatch(r"[0-9.]{1,42}", version):
                continue
            if not re.fullmatch(r"(?:[a-f0-9]{12})?", variant):
                continue
            _, instance = variants.route(phone, version, variant)
            if not re.fullmatch(r"[a-z0-9]+", instance):
                continue
            if phone.legacy:
                directory = "engine/build/ngage/sess-phone-" + instance
                serial = directory + "/serial"
            else:
                directory = "engine/build/instances/" + instance
                serial = directory + "/serial.log"
            connection.stat(serial)
        except (OSError, KeyError, TypeError, ValueError):
            continue
        running = runningPhone(connection, directory, bool(phone.legacy))
        available.append(Session(phone, version, variant, instance, serial, running))
    return available


def chooseSession(sessions):
    candidates = [item for item in sessions if item.running]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        if not sessions:
            print("No phone logs found. Start a phone and try again.")
            return None
        print("No active phone detected. Choose a saved log.")
        candidates = sessions
    for index, item in enumerate(candidates, 1):
        print(f"{index}  {item.phone.displayName}  /  {item.phone.code}  /  {item.version}")
    choice = input("Select phone or press Enter to cancel: ").strip()
    if choice.isdecimal() and len(choice) <= 5 and 1 <= int(choice) <= len(candidates):
        return candidates[int(choice) - 1]
    return None


def actualMemory(connection, session):
    if session.phone.legacy:
        return None
    directory = session.serialPath.rpartition("/")[0]
    try:
        with connection.open(directory + "/qemu.err", "rb") as stream:
            firstLine = stream.read(8192).split(b"\n", 1)[0]
    except OSError:
        return None
    memory = re.search(rb"\s-m\s+([0-9]{1,5})M(?:\s|$)", firstLine)
    if memory:
        return int(memory[1])
    return None


def settings(report, profileId):
    layout = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        layout.read(local / "layout.ini", encoding="utf-8-sig")
        report(
            "Virtual SIM enabled in settings: "
            + str(layout.getboolean("General", "virtualSIM", fallback=False))
        )
        report(
            "Bluetooth enabled in settings: "
            + str(layout.getboolean("bluetooth", profileId, fallback=False))
        )
    except (OSError, configparser.Error, ValueError):
        report("Layout settings unavailable")
    try:
        saved = json.loads((local / "memory.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return
    if not isinstance(saved, dict):
        return
    resources = saved.get(profileId + ".resources", {})
    if isinstance(resources, dict):
        graphics = resources.get("graphics")
        if graphics in ("auto", "soft", "host"):
            report("Graphics setting: " + graphics)
        cpu = resources.get("cpu")
        if type(cpu) is int and 0 <= cpu <= 100:
            report(f"CPU setting: {cpu}")
    for key in ("engine", profileId, profileId + ".internal", profileId + ".external"):
        size = saved.get(key)
        if type(size) is int and 0 < size <= 65536:
            report(f"{key} override: {size} MiB")


def label(value):
    safe = re.sub(r"[^a-zA-Z0-9_.!:# -]", "?", value)
    return re.sub(r"\d{7,}", "[number]", safe[:96])


def parseEvent(line):
    state = re.fullmatch(
        r"SYBPROP: (.{1,120}) sets 101f8766/(41|42|421|4|11|12|301) = (-?\d{1,9})\s*", line
    )
    if state:
        writer, key, value = state.groups()
        event = f"{label(writer)} 101f8766/{key} = {value}"
        if key == "41" and value in states:
            event = event + "  " + states[value]
        return event
    killed = re.fullmatch(r"Thread (.{1,120}?) (Killed|Terminated) (-?\d{1,10})", line)
    if killed and killed[3] != "0":
        return f"Thread {label(killed[1])} {killed[2]} {killed[3]}"
    if "EPOC Monitor Server started succes" in line:
        return "EPOC Monitor started"
    if "CSysApAppUi::ConstructL: Start listening" in line:
        return "SysAp started"
    panic = re.fullmatch(r"Thread (.{1,120}?) Panic (.{1,100}?)\s+(-?\d{1,10})\s*", line)
    if panic:
        return f"Thread {label(panic[1])} Panic {label(panic[2])} {panic[3]}"
    fallback = re.match(r"Thread (\S{1,100}) Panic (\S{1,60})", line)
    if fallback:
        return f"Thread {label(fallback[1])} Panic {label(fallback[2])}"
    exited = re.search(
        r"thread (.{1,120}?) exited \(type (-?\d+) reason (-?\d{1,10})\)", line, re.I
    )
    if exited:
        return f"Exit {label(exited[1])} type {exited[2]} reason {exited[3]}"
    critical = re.search(r"exception in system-(critical|permanent) thread (\S{1,96})", line, re.I)
    if critical:
        return "Critical exception " + label(critical[2])
    if line.startswith("Thread full name="):
        return "Exception context " + label(line.split("=", 1)[1])
    missing = re.search(r"no reply for resource ([0-9a-f]{2}) msg ([0-9a-f]{2})", line, re.I)
    if missing:
        return "No reply: resource " + missing[1] + " message " + missing[2]
    fault = re.match(r"FAULT[: ]+([\w.-]{1,40})(?:\s+(-?\d{1,10}))?", line)
    if fault:
        return "Kernel fault " + label(fault[1]) + " " + (fault[2] or "")
    if line.startswith("DEVAGENT: Start -> 0"):
        return "Device agent ready"
    if "DisplayDriver open unit" in line:
        return "Display opened"
    return ""


def events(data, legacy=False):
    for raw in data.splitlines():
        line = raw[:512].decode("ascii", errors="replace").strip()
        match = re.match(r"^(\d{1,7}\.\d{1,5})\s+(.+)$", line)
        if match:
            event = parseEvent(match[2])
            if event:
                yield match[1], event
        elif legacy:
            event = parseEvent(line)
            if event:
                yield "", event


def readWindow(connection, session, report):
    legacy = bool(session.phone.legacy)
    serial = session.serialPath
    data = bytearray()
    lastSize = 0
    fatal = []
    for attempt in range(25):
        fileInfo = connection.stat(serial)
        size = min(fileInfo.st_size, limit)
        if size < lastSize:
            report("Session restarted. Run the report again.")
            return
        if size > len(data):
            with connection.open(serial, "rb") as stream:
                stream.seek(len(data))
                data.extend(stream.read(size - len(data)))
        lastSize = size
        entries = list(events(data, legacy))
        finished = any(event.endswith("  Standby") for stamp, event in entries)
        if fatal:
            break
        fatal = [
            float(stamp)
            for stamp, event in entries
            if stamp and event.endswith("  Fatal startup state")
        ]
        if finished or legacy or not session.running or size >= limit or attempt == 24:
            break
        if attempt == 0:
            print("Reading startup. Leave the emulator open.")
        time.sleep(2)

    report("Log bytes read: " + str(len(data)))
    if fileInfo.st_mtime:
        report(
            "Log last written near "
            + datetime.fromtimestamp(fileInfo.st_mtime).isoformat(timespec="seconds")
        )
    if not entries:
        report("No startup markers found.")
        return
    seen = set()
    for stamp, event in entries:
        if (
            event.startswith(("Exception context ", "No reply:"))
            or event == "Display opened"
            or " Killed " in event
        ):
            if event in seen:
                continue
        if fatal and stamp and float(stamp) > fatal[0] + 8:
            break
        seen.add(event)
        if stamp:
            report(stamp + " s  " + event)
        else:
            report(event)
        if event.endswith("  Standby"):
            break
    if not legacy and not fatal and not finished:
        report("Standby not observed in this log segment.")


def writeReport(connection, session):
    phone = session.phone
    if session.running:
        source = "Active phone"
    else:
        source = "Saved log"
    print(f"{source}: {phone.displayName} / {phone.code} / {session.version}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    output = root / f"Startup-{phone.code}-{stamp}.txt"
    with output.open("x", encoding="utf-8") as destination:

        def report(message):
            print(message)
            print(message, file=destination, flush=True)

        report(
            f"Interfaz {studio.__version__} / {phone.displayName} / {phone.code} / startup report 3"
        )
        report("Source: " + source)
        report("Firmware " + session.version)
        if session.variant:
            report("Firmware variant " + session.variant)
        report("Current engine acceleration: " + acceleration())
        settings(report, phone.profileId)
        memory = actualMemory(connection, session)
        if memory:
            report(f"Phone RAM at startup: {memory} MiB")
        readWindow(connection, session, report)
    print("Saved " + output.name)
    return output


def main():
    logging.disable(logging.CRITICAL)
    try:
        profiles.loadProfiles()
    except (OSError, ValueError):
        print("Custom profiles unavailable.")
    try:
        with machine.connect() as engine, engine.open_sftp() as connection:
            connection.get_channel().settimeout(12)
            session = chooseSession(phoneSessions(connection))
            if session:
                writeReport(connection, session)
    except (KeyboardInterrupt, EOFError):
        print("Report cancelled.")
    except Exception as error:
        print("Cannot complete report (" + type(error).__name__ + "). Run with the emulator open.")


if __name__ == "__main__":
    main()
