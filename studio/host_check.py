"""Read-only checks for the Windows runtime and local engine prerequisites."""

import platform
import re
import struct
import subprocess
import sys
from functools import lru_cache
from importlib import import_module
from pathlib import Path

from .qemu_runtime import QEMU_VERSION

SYSTEM = "qemu-system-x86_64.exe"
IMAGE = "qemu-img.exe"
REFERENCE_MACHINE = "pc-i440fx-11.2"
ACCELERATOR_MARKERS = {
    b"interfaz accelerator: whpx,kernel-irqchip=on": ("WHPX", "Hypervisor"),
    b"interfaz accelerator: whpx,kernel-irqchip=off": ("WHPX", "Userspace"),
    b"interfaz accelerator: tcg,thread=multi": ("TCG", "Unknown"),
}
REPAIR_RUNTIME = "Extract the full release again and keep your .local folder."
REPAIR_ENGINE = "Restore the complete .local/vm folder from the same backup."


def verifyRuntime(root):
    if sys.version_info < (3, 12) or sys.maxsize <= 2**32:
        raise RuntimeError("Use the bundled 64-bit Python runtime or 64-bit Python 3.13.")
    runtime = root / "runtime"
    launcher = root / "Interfaz Symbian S60 Emulator.exe"
    portable = not (root / ".git").exists() and (runtime.is_dir() or launcher.is_file())
    if portable:
        files = ("python.exe", "pythonw.exe", "python313.dll", "python313.zip", "python313._pth")
        for name in files:
            if not (runtime / name).is_file():
                raise RuntimeError(f"Missing runtime/{name}. {REPAIR_RUNTIME}")
        packages = runtime / "Lib/site-packages"
        try:
            requirements = (root / "requirements-windows.txt").read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            raise RuntimeError(f"Cannot read the runtime package list. {REPAIR_RUNTIME}") from error
        required = set()
        for line in requirements.splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            spec = re.fullmatch(r"([a-zA-Z0-9_]+)==([0-9.]+)", line.split()[0])
            if not spec:
                raise RuntimeError(f"Invalid runtime package list. {REPAIR_RUNTIME}")
            package, version = spec.groups()
            required.add(package.lower())
            metadata = packages / f"{package}-{version}.dist-info/METADATA"
            if not metadata.is_file():
                raise RuntimeError(f"Missing {package} {version}. {REPAIR_RUNTIME}")
        if not {"paramiko", "pycdlib", "pyside6"} <= required:
            raise RuntimeError(f"Incomplete runtime package list. {REPAIR_RUNTIME}")
    for name in ("ssl", "paramiko", "pycdlib", "PySide6.QtWidgets"):
        try:
            module = import_module(name)
        except Exception as error:
            remedy = "Install the packages in requirements-windows.txt."
            if portable:
                remedy = REPAIR_RUNTIME
            raise RuntimeError(f"Cannot load {name}. {remedy}") from error
        if portable and name != "ssl" and not Path(module.__file__).is_relative_to(packages):
            raise RuntimeError(f"{name} loaded outside the release. Use the bundled runtime.")


def binaryIdentity(path):
    if not path.is_file():
        raise RuntimeError(f"Missing {path.name}. Run Setup Engine.cmd or repair QEMU.")
    info = path.stat()
    return path, info.st_size, info.st_mtime_ns


def probe(program, *arguments):
    try:
        result = subprocess.run(
            [program, *arguments],
            cwd=program.parent,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"Cannot run {program.name}. Repair QEMU and try again.") from error
    return result.stdout


def toolVersion(program):
    text = probe(program, "--version")
    if program.name == SYSTEM:
        prefix = "QEMU emulator"
    else:
        prefix = "qemu-img"
    version = r"([0-9]{1,6}\.[0-9]{1,6}(?:\.[0-9]{1,6})?)(?=\s|$)"
    match = re.search(r"^" + prefix + " version " + version, text, re.I | re.M)
    if not match:
        raise RuntimeError(f"Cannot identify {program.name}. Repair QEMU and try again.")
    return match[1]


@lru_cache(maxsize=16)
def binaryVersion(identity):
    # The cache key includes each executable's size and modification time.
    return toolVersion(identity[0])


@lru_cache(maxsize=8)
def supportedMachine(identity):
    listing = probe(identity[0], "-machine", "help")
    models = {line.split()[0] for line in listing.splitlines() if line.strip()}
    if REFERENCE_MACHINE not in models:
        message = f"Missing virtual machine type {REFERENCE_MACHINE}. Run Setup Engine.cmd."
        raise RuntimeError(message)
    return REFERENCE_MACHINE


def selectMachine(qemuDirectory):
    """Keep the virtual hardware stable when the host QEMU version changes."""
    program = Path(qemuDirectory).absolute() / SYSTEM
    return supportedMachine(binaryIdentity(program))


@lru_cache(maxsize=8)
def supportedAccelerators(system):
    accelerators = probe(system[0], "-accel", "help").lower().split()
    if "tcg" not in accelerators:
        raise RuntimeError("Install a QEMU build with TCG software emulation.")
    return frozenset(accelerators)


def hasWhpx(qemuDirectory):
    program = Path(qemuDirectory).absolute() / SYSTEM
    return "whpx" in supportedAccelerators(binaryIdentity(program))


@lru_cache(maxsize=8)
def verifyQemu(system, image):
    emulatorVersion = binaryVersion(system)
    imageVersion = binaryVersion(image)
    if emulatorVersion != QEMU_VERSION or imageVersion != QEMU_VERSION:
        raise RuntimeError(
            f"Found QEMU {emulatorVersion} and qemu-img {imageVersion}. "
            f"Run Setup Engine.cmd to install both at version {QEMU_VERSION}."
        )
    supportedAccelerators(system)
    supportedMachine(system)
    return f"QEMU {emulatorVersion}, qemu-img {imageVersion}, TCG available"


def activeAcceleration(root):
    """Only the current VM's startup output identifies the accelerator in use."""
    location = Path(root)
    try:
        for part in (".local", "vm", "vm.log"):
            location = location / part
            if location.is_symlink() or location.is_junction():
                return "Unknown", "Unknown"
        with location.open("rb") as source:
            lines = source.read(65536).lower().splitlines()
    except OSError:
        return "Unknown", "Unknown"
    if lines and lines[0] in ACCELERATOR_MARKERS:
        return ACCELERATOR_MARKERS[lines[0]]
    acceleration = "Unknown"
    apic = "Unknown"
    for line in lines:
        line = line.strip().rstrip(b".!")
        if line.endswith(b"whpx: setting apic emulation mode in the hypervisor"):
            apic = "Hypervisor"
        elif re.search(rb"whpx: setting apic emulation mode in user ?space$", line):
            apic = "Userspace"
        elif line.endswith(b"windows hypervisor platform accelerator is operational"):
            acceleration = "WHPX"
        elif line == b"interfaz: tcg only" or re.search(rb"(?:^|:\s*)falling back to tcg$", line):
            acceleration = "TCG"
            apic = "Unknown"
    if acceleration != "WHPX":
        apic = "Unknown"
    return acceleration, apic


def readHostFacts(root, qemuDirectory, *, connected=False) -> dict[str, str]:
    """Report each observed value independently, even if a prerequisite is missing."""
    facts = {
        "hostQemu": "Unknown",
        "hostImage": "Unknown",
        "hostPython": sys.version.split()[0],
        "machine": "Unknown",
        "acceleration": "Pending",
        "apic": "Pending",
        "platform": "Unknown",
        "architecture": "Unknown",
    }
    if connected:
        facts["acceleration"], facts["apic"] = activeAcceleration(root)
    try:
        facts["machine"] = selectMachine(qemuDirectory)
    except (OSError, RuntimeError):
        pass
    for key, name in (("hostQemu", SYSTEM), ("hostImage", IMAGE)):
        try:
            program = Path(qemuDirectory).absolute() / name
            facts[key] = binaryVersion(binaryIdentity(program))
        except (OSError, RuntimeError):
            continue
    try:
        major, minor, build = sys.getwindowsversion().platform_version
        facts["platform"] = f"Windows {major}.{minor}.{build}"
    except (AttributeError, OSError):
        pass
    try:
        architecture = platform.machine().upper()
        if architecture == "X86_64":
            architecture = "AMD64"
        if architecture == "AARCH64":
            architecture = "ARM64"
        facts["architecture"] = architecture or "Unknown"
    except OSError:
        pass
    return facts


def imageSize(path, backing):
    # Inspect only the fixed QCOW2 fields and relative name written by machine.prepare.
    # Never follow a filename from the disk or request exclusive access to a running VM.
    invalid = f"Invalid {path.name} or backing image. {REPAIR_ENGINE}"
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(invalid)
    with path.open("rb", buffering=0) as source:
        header = source.read(32)
        if len(header) != 32:
            raise RuntimeError(invalid)
        magic, version, offset, length, clusterBits, size = struct.unpack(">4sIQIIQ", header)
        if magic != b"QFI\xfb" or version not in (2, 3) or not 9 <= clusterBits <= 21:
            raise RuntimeError(invalid)
        clusterSize = 1 << clusterBits
        if not size or path.stat().st_size < clusterSize or length != len(backing):
            raise RuntimeError(invalid)
        if backing:
            if offset < 72 or offset + length > clusterSize:
                raise RuntimeError(invalid)
            source.seek(offset)
            if source.read(length) != backing:
                raise RuntimeError(invalid)
        elif offset:
            raise RuntimeError(invalid)
    return size


def verifyEngine(folder):
    if not folder.exists():
        raise RuntimeError("Run Setup Engine.cmd before importing firmware.")
    for name in ("seed.iso", "studio", "known_hosts"):
        path = folder / name
        if not path.is_file() or not path.stat().st_size:
            raise RuntimeError(f"Missing or empty {name}. {REPAIR_ENGINE}")
    base = imageSize(folder / "debian.qcow2", b"")
    work = imageSize(folder / "work.qcow2", b"debian.qcow2")
    if work < base:
        raise RuntimeError(f"The engine disk is smaller than its base. {REPAIR_ENGINE}")


def verifyHost(root, qemuDirectory, *, requireEngine=True):
    """Check the selected installation without launching a VM or changing any files."""
    try:
        root = Path(root).absolute()
        qemuDirectory = Path(qemuDirectory).absolute()
        verifyRuntime(root)
        signature = verifyQemu(
            binaryIdentity(qemuDirectory / SYSTEM), binaryIdentity(qemuDirectory / IMAGE)
        )
        if requireEngine:
            verifyEngine(root / ".local/vm")
    except OSError as error:
        message = "Cannot read the emulator or QEMU files. Check folder access."
        raise RuntimeError(message) from error
    return f"Python {sys.version.split()[0]} x64, {signature}"
