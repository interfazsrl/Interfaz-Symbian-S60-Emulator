"""Read the latest composer failure from an already running local engine."""

import re
import stat
from datetime import datetime, timezone

import machine
import studio

COMPOSE_LOG = "engine/build/logs/device-compose.txt"
TAIL_LIMIT = 32768
BUILD_COMMAND = re.compile(r"python3 tools/device\.py build ([a-z0-9.@-]{1,120}) --kernel$")


def buildTarget(logText):
    for line in reversed(logText.splitlines()):
        match = BUILD_COMMAND.search(line.strip())
        if match:
            return match.group(1)
    return ""


def diagnosticLines(content):
    lines = []
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith(("override ", "omit ", "name clashes (ours used)")):
            continue
        if re.match(r"^patch [0-9a-f]{8}:", line):
            if " -> " in line:
                continue
            line = re.sub(r": expected .*", ": original bytes differ", line)
        if re.search(r"(?i)password|authorization|token|private key|secret|credential", line):
            continue
        if re.search(r"(?i)[a-z]:[\\/]|\\\\|/users/|://|[\w.]+@[\w.-]+\.[a-z]", line):
            continue
        line = line.replace("/home/builder/engine/", "")
        line = re.sub(r"/home/[^/\s]+/", "~/", line)
        line = re.sub(r"[\x00-\x1f\x7f]", " ", line)
        lines.append(line[:800])
    return lines[-24:]


def readComposer(connection):
    connection.get_channel().settimeout(10)
    info = connection.lstat(COMPOSE_LOG)
    if not stat.S_ISREG(info.st_mode) or not info.st_size:
        raise ValueError("No complete composition log.")
    with connection.open(COMPOSE_LOG, "rb") as stream:
        offset = max(0, info.st_size - TAIL_LIMIT)
        stream.seek(offset)
        content = stream.read(TAIL_LIMIT)
        if len(content) != info.st_size - offset:
            raise ValueError("Incomplete composition log.")
        if offset:
            content = content.partition(b"\n")[2]
    final = connection.lstat(COMPOSE_LOG)
    if (info.st_size, info.st_mtime) != (final.st_size, final.st_mtime):
        raise ValueError("The engine is writing the composition log.")
    return info.st_mtime, diagnosticLines(content.decode("utf-8", errors="replace"))


def lastTarget(root):
    try:
        with (root / ".local" / "last-error.txt").open("rb") as stream:
            length = stream.seek(0, 2)
            stream.seek(max(0, length - TAIL_LIMIT))
            return buildTarget(stream.read(TAIL_LIMIT).decode("utf-8", errors="replace"))
    except OSError:
        return ""


def main():
    try:
        with machine.connect() as engine, engine.open_sftp() as connection:
            modified, lines = readComposer(connection)
    except FileNotFoundError:
        print("No composition log found. Check the emulator folder and engine setup.")
        return 1
    except Exception as error:
        print(f"Cannot read the engine log ({type(error).__name__}).")
        print("Keep the emulator open, wait for the local engine and try again.")
        return 1
    if not lines:
        print("No diagnostic lines found.")
        return 1
    timestamp = datetime.fromtimestamp(modified, timezone.utc).isoformat()
    report = [f"Interfaz v{studio.__version__}"]
    target = lastTarget(machine.ROOT)
    if target:
        report.append(f"Last failed build on host: {target}")
    report.extend([f"Latest device-compose.txt (shared) | {timestamp}", "", *lines, ""])
    destination = machine.ROOT / datetime.now().strftime("Import-report-%Y%m%d-%H%M%S-%f.txt")
    try:
        with destination.open("x", encoding="utf-8") as output:
            output.write("\n".join(report))
    except OSError:
        print("Could not save the report. Check folder permissions and free space.")
        return 1
    print(f"Saved {destination.name} next to the emulator.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
