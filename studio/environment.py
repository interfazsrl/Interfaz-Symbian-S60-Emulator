"""Compare the active local engine with the tested configuration."""

from dataclasses import dataclass

from . import engine_contract, host_check, installation
from .guest_check import readGuestFacts
from .memory import ENGINE_DEFAULT, engineMb
from .qemu_runtime import QEMU_VERSION

# Only values that affect the desktop, virtual hardware and build tools belong here.
# The executable hashes describe the tested build, not a requirement for local builds.
REFERENCE = {
    "acceleration": ("Acceleration", "WHPX"),
    "apic": ("APIC", "Hypervisor"),
    "machine": ("Virtual chipset", host_check.REFERENCE_MACHINE),
    "guestCpus": ("Virtual CPUs", "4"),
    "engineMemory": ("Configured RAM", "5120 MB"),
    "hostQemu": ("Host QEMU", QEMU_VERSION),
    "hostImage": ("Host qemu-img", QEMU_VERSION),
    "platform": ("Host OS build", "Windows 10.0.26100"),
    "architecture": ("Host architecture", "AMD64"),
    "hostPython": ("Host Python", "3.13.11"),
    "guestOS": ("Debian", "13.8"),
    "guestKernel": ("Kernel", "6.12.122+deb13-cloud-amd64"),
    "guestPython": ("Engine Python", "3.13.5"),
    "guestLegacy": ("EKA1 QEMU", "11.1.3"),
    "guestModern": ("EKA2 QEMU", "11.1.3"),
    "guestLLVM": ("LLD", "19.1.7"),
    "guestPodman": ("Podman", "5.4.2"),
    "guestSdk": ("Symbian SDK", "PDK"),
    "guestLegacySha256": (
        "EKA1 SHA-256",
        "8393a5b174839b620a163ad7d9bc598aa0a37e1f81ce0ce7eb126000df92c822",
    ),
    "guestModernSha256": (
        "EKA2 SHA-256",
        "4186cda55f36951bb8eb91bb4979ebbe3fd17f32236f5381e1a68e459da7aa9c",
    ),
    "guestElf2e32Sha256": (
        "elf2e32 SHA-256",
        "21fc448952f5fea432cb8a868a7c79a36dc9cd10a6ebc7d2970ae0bb3ea8ef76",
    ),
    "tools": ("Qembian inputs", engine_contract.fingerprint()),
    "local": ("App and VM files", "Passed"),
    "space": ("Engine connection and disk", "Passed"),
    "legacy": ("EKA1 runtime", "Passed"),
    "modern": ("EKA2 runtime", "Passed"),
    "compiler": ("ROM build tools", "Passed"),
}


@dataclass(frozen=True)
class Comparison:
    name: str
    reference: str
    actual: str
    state: str


def compare(facts):
    rows = []
    for key, (name, reference) in REFERENCE.items():
        actual = facts.get(key, "Pending")
        if actual == reference:
            state = "OK"
        elif actual in ("Pending", "Unknown", "Failed"):
            state = actual
        else:
            state = "Different"
        rows.append(Comparison(name, reference, actual, state))
    return rows


def requiredCheck(*, legacy, building):
    if legacy:
        return "legacy"
    if building:
        return "compiler"
    return "modern"


def hostFacts(root, qemuDirectory, *, connected=False):
    facts = host_check.readHostFacts(root, qemuDirectory, connected=connected)
    memory = engineMb() or ENGINE_DEFAULT
    facts["engineMemory"] = f"{memory} MB"
    return facts


def verifyFamily(sshClient, facts, *, legacy, building):
    key = requiredCheck(legacy=legacy, building=building)
    try:
        results = installation.verifyEngine(sshClient, legacy=legacy, building=building)
    except Exception:
        facts[key] = "Failed"
        raise
    facts[key] = "Passed"
    if not legacy:
        facts["modern"] = "Passed"
        facts["tools"] = results[0].removeprefix("Qembian tools: ")
    return results


def checkAll(sshClient, facts):
    """Check both families independently. No phone or firmware is needed."""
    errors = {}
    facts.update(readGuestFacts(sshClient))
    for legacy, name in ((True, "legacy"), (False, "compiler")):
        try:
            verifyFamily(sshClient, facts, legacy=legacy, building=True)
        except RuntimeError as error:
            errors[name] = str(error)
    return errors
