"""Check the installed phone runtime without launching a phone or fetching tools."""

import re
import time

import paramiko

# Keep the probe independent of uploaded helpers so it also works during setup.
# Only the fixed error keys and a numeric QEMU version may cross this boundary.
_PROBE = r"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def fail(component):
    print(component)
    raise SystemExit(1)


def requireFiles(folder, names, component):
    for name in names:
        path = folder / name
        if not path.is_file() or not path.stat().st_size:
            fail(component)


def requireTools(names, component):
    for name in names:
        if not shutil.which(name):
            fail(component)


def run(command, component):
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=40,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        fail(component)
    return result.stdout.decode("ascii", errors="replace")


def checkCompiler():
    requireTools(("clang", "ld.lld", "llvm-readelf", "llvm-nm", "llvm-objcopy"), "llvm")
    requireTools(("build/tools/elf2e32/elf2e32_next",), "elf2e32")
    epoc = Path("build/epocroot/epoc32")
    archive = Path("cache/pdk4.0a/binaries_armv5_lib.7z.zip")
    if archive.is_file() and archive.stat().st_size and (epoc / "include/e32base.h").is_file():
        requireFiles(epoc, ("include/e32base.h", "include/variant/Symbian_OS.hrh"), "pdk")
    else:
        sdk = Path(os.environ.get("S60SDK", Path.home() / "work/S60_3rd_FP1/Epoc32"))
        requireFiles(sdk, ("include/e32base.h", "include/variant/symbian_os_v9.2.hrh"), "pdk")
        libraries = sdk / "release/armv5/lib"
        if not libraries.is_dir() or not any(
            item.name.lower() == "euser.dso" and item.is_file() and item.stat().st_size
            for item in libraries.iterdir()
        ):
            fail("pdk")
    release = epoc / "release/armv5/udeb"
    requireFiles(release, ("efile.exe", "euser_v5.dll", "efsrv.dll"), "kernel")
    # Older installations already built the Syborg target and can lack the generic template.
    kernels = (release / "_template_ekern.exe", release / "_syborg_ekern.exe")
    if not any(path.is_file() and path.stat().st_size for path in kernels):
        fail("kernel")
    requireTools(("podman",), "podman")
    # The upstream wrapper builds an image if absent. Probe it directly instead.
    image = "localhost/qembian-legacy:squeeze-i386"
    run(["podman", "image", "exists", image], "image")
    # The bootstrap creates some links in the container's /work namespace.
    # Expose only compiler folders, read-only, under their actual build paths.
    build = Path.cwd() / "build"
    run(
        [
            "podman", "run", "--rm", "--pull=never", "--network=none",
            "--userns=keep-id", "--arch", "386", "--ulimit", "nofile=4096:4096",
            "-v", f"{build}/epocroot:/work/build/epocroot:ro",
            "-v", f"{build}/toolchains:/work/build/toolchains:ro",
            "--read-only", image, "sh", "-ec",
            "export PATH=/work/build/epocroot/linux_build/sbsv2/raptor/bin:"
            "/work/build/epocroot/epoc32/tools:/work/build/toolchains/arm-2009q3/bin:$PATH\n"
            "command -v 7z >/dev/null\n"
            "command -v sbs >/dev/null\n"
            "command -v rombuild >/dev/null\n"
            "arm-none-symbianelf-gcc --version\n"
            "python2.6 -V",
        ],
        "container",
    )


def checkGuest():
    family, action = sys.argv[1:]
    if sys.version_info < (3, 11):
        fail("python")
    try:
        from PyQt6 import QtCore, QtGui
    except (ImportError, OSError):
        fail("qt")
    requireTools(("mcopy", "mmd", "mdir"), "mtools")
    if family == "EKA1":
        emulator = "build/qemu-ngage/build/qemu-system-arm"
        expected = {"ngage", "ngageqd", "nokia6600", "nokia3650", "nokia7650", "nokia6630", "nokian70"}
        requireTools(("ninja", "cc"), "ninja")
        requireFiles(Path("build/qemu-ngage/build"), ("build.ninja",), "ninja")
    else:
        emulator = "build/qemu-modern/install/bin/qemu-system-arm"
        expected = {"syborg"}
    version = run([emulator, "--version"], "qemu")
    match = re.search(r"\bversion (\d{1,4}\.\d{1,4}(?:\.\d{1,4})?)\b", version)
    if not match:
        fail("qemu")
    listing = run([emulator, "-machine", "help"], "qemu")
    boards = {line.split()[0] for line in listing.splitlines() if line.strip()}
    if not expected.issubset(boards):
        fail("boards")
    if family == "EKA2" and action == "build":
        checkCompiler()
    print(match.group(1))


checkGuest()
"""

_COMPONENTS = {
    "python": "Python 3.11 or later",
    "qt": "PyQt6 Core and GUI",
    "mtools": "mtools",
    "ninja": "Ninja, C compiler or EKA1 build files",
    "qemu": "ARM QEMU executable or shared libraries",
    "llvm": "Clang, LLD or LLVM tools",
    "elf2e32": "elf2e32_next",
    "pdk": "Symbian development headers or import libraries",
    "kernel": "Symbian kernel build",
    "podman": "Podman",
    "image": "local qembian-legacy image",
    "container": "offline i386 build container, Raptor, ROM builder and GCCE",
}


def verifyGuest(sshClient, *, legacy, building):
    """Check one family on the local appliance, with a bounded offline build probe."""
    family = "EKA2"
    boards = "Syborg board"
    if legacy:
        family = "EKA1"
        boards = "N-Gage and Nokia boards"
    action = "run"
    if building:
        action = "build"
    command = (
        "cd engine && timeout -k 3s 55s python3 -I -B - "
        f"{family} {action} 2>/dev/null <<'IFZ_CHECK'\n{_PROBE}\nIFZ_CHECK\n"
    )
    try:
        inputStream, output, _ = sshClient.exec_command(command, timeout=65)
        inputStream.close()
        try:
            response = output.read(96).decode("ascii", errors="replace").strip()
            deadline = time.monotonic() + 5
            while not output.channel.exit_status_ready():
                if time.monotonic() >= deadline:
                    raise TimeoutError
                time.sleep(0.05)
            status = output.channel.recv_exit_status()
        finally:
            output.channel.close()
    except (OSError, EOFError, paramiko.SSHException) as error:
        raise RuntimeError(
            f"{family} engine check interrupted. Reconnect and try again."
        ) from error
    if status == 0 and re.fullmatch(r"\d{1,4}\.\d{1,4}(?:\.\d{1,4})?", response):
        return f"{family} QEMU {response}"
    if status in (124, 137):
        raise RuntimeError(f"{family} engine check timed out. Retry when the engine is idle.")
    if response == "boards":
        component = boards
    else:
        component = _COMPONENTS.get(response, "engine folder or Python runtime")
    raise RuntimeError(f"{family} engine check failed. Check {component}.")


# Read the binaries the two launchers use, without invoking setup, a container,
# or the compiler. A failed component must not hide the rest of the inventory.
_FACTS = r"""
cd engine && timeout -k 2s 15s python3 -I -B -u - 2>/dev/null <<'IFZ_FACTS'
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path


def versionOf(program):
    try:
        result = subprocess.run(
            [program, "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return "Unknown"
    text = result.stdout[:512].decode("ascii", errors="replace")
    match = re.search(r"\b(?:version|LLD)\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)\b", text)
    if match:
        return match.group(1)
    return "Unknown"


def digestOf(program):
    path = Path(program)
    try:
        if path.is_file() and 0 < path.stat().st_size <= 512 * 1024**2:
            with path.open("rb") as source:
                return hashlib.file_digest(source, "sha256").hexdigest()
    except (OSError, AttributeError):
        pass
    return "Unknown"


def installedSdk():
    try:
        include = Path("build/epocroot/epoc32/include")
        archive = Path("cache/pdk4.0a/binaries_armv5_lib.7z.zip")
        if archive.is_file() and archive.stat().st_size and (include / "e32base.h").is_file():
            headers = (include / "e32base.h", include / "variant/Symbian_OS.hrh")
            if all(path.is_file() and path.stat().st_size for path in headers):
                return "PDK"
            return "Unknown"
        sdk = Path(os.environ.get("S60SDK", Path.home() / "work/S60_3rd_FP1/Epoc32"))
        headers = (sdk / "include/e32base.h", sdk / "include/variant/symbian_os_v9.2.hrh")
        if all(path.is_file() and path.stat().st_size for path in headers):
            for item in (sdk / "release/armv5/lib").iterdir():
                if item.name.lower() == "euser.dso" and item.is_file() and item.stat().st_size:
                    return "FP1"
    except OSError:
        return "Unknown"
    return "Unknown"


legacy = "build/qemu-ngage/build/qemu-system-arm"
modern = "build/qemu-modern/install/bin/qemu-system-arm"
try:
    with Path("/etc/debian_version").open("r", encoding="ascii") as source:
        print("guestOS=" + source.read(32).strip())
except (OSError, UnicodeError):
    pass
print("guestPython=" + ".".join(map(str, sys.version_info[:3])))
print("guestKernel=" + os.uname().release)
print("guestCpus=" + str(os.cpu_count()))
print("guestLegacy=" + versionOf(legacy))
print("guestModern=" + versionOf(modern))
print("guestLLVM=" + versionOf("ld.lld"))
print("guestPodman=" + versionOf("podman"))
print("guestSdk=" + installedSdk())
print("guestLegacySha256=" + digestOf(legacy))
print("guestModernSha256=" + digestOf(modern))
print("guestElf2e32Sha256=" + digestOf("build/tools/elf2e32/elf2e32_next"))
IFZ_FACTS
"""

_VERSION = r"[0-9]{1,4}\.[0-9]{1,4}(?:\.[0-9]{1,5})?"
_DIGEST = r"[0-9a-f]{64}"
_FIELDS = {
    "guestCpus": r"[1-9][0-9]{0,3}",
    "guestOS": _VERSION,
    "guestPython": _VERSION,
    "guestLegacy": _VERSION,
    "guestModern": _VERSION,
    "guestLLVM": _VERSION,
    "guestPodman": _VERSION,
    "guestKernel": _VERSION + r"(?:\+deb[0-9]{1,3}|-[0-9]{1,5})?(?:-cloud|-rt)?(?:-amd64|-x86_64)?",
    "guestSdk": r"PDK|FP1",
    "guestLegacySha256": _DIGEST,
    "guestModernSha256": _DIGEST,
    "guestElf2e32Sha256": _DIGEST,
}


def readGuestFacts(sshClient) -> dict[str, str]:
    """Return bounded, non-identifying facts for the installation comparison."""
    facts = dict.fromkeys(_FIELDS, "Unknown")
    try:
        inputStream, output, _ = sshClient.exec_command(_FACTS, timeout=20)
        inputStream.close()
        try:
            # A cold read may time out on the final hash. Each completed line
            # stands on its own, even when the probe exits unsuccessfully.
            data = output.read(1025)
            if len(data) > 1024:
                return facts
        finally:
            output.channel.close()
    except (OSError, EOFError, paramiko.SSHException):
        return facts
    seen = set()
    completed = data.rpartition(b"\n")[0]
    for line in completed.decode("ascii", errors="replace").split("\n"):
        key, _, value = line.partition("=")
        if key not in _FIELDS:
            continue
        if key in seen or not re.fullmatch(_FIELDS[key], value):
            facts[key] = "Unknown"
        else:
            facts[key] = value
        seen.add(key)
    return facts
