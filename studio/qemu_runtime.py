"""Private, versioned host tools for the emulator. Never change a system QEMU install."""

import hashlib
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

QEMU_VERSION = "11.2.0"
QEMU_INSTALLER = "qemu-w64-setup-20261218.exe"
QEMU_URL = "https://qemu.weilnetz.de/w64/2026/" + QEMU_INSTALLER
QEMU_HASH = "43314f79211c787b33cbee2647fd7dadeb95d805643c34613279663177a1e64a"
ARCHIVE_URL = "https://github.com/ip7z/7zip/releases/download/26.06/"
EXTRACTORS = {
    "7zr.exe": "e80db2dad715a6c5adabe292d31ed54e11f4e9b99ca349827b50573b175891bc",
    "7z2606-x64.exe": "9b697f65ecc2d9b0152f5ee96d72dde522a7827690349d9307935dacf40f42ec",
}
ARCHIVE_TOOLS = {
    "7z.exe": "dc0493429fe28136fcb177a0e77c9875cbb3b0bff5f2f8eeba4df302e98cef76",
    "7z.dll": "500db9eb17f3c21b729ba41dd02ecfe1823da05028c7e4ba129084cc74cc364e",
}
# The installer contains many other machines, UI assets and disk images.
FILES = (
    "COPYING*",
    "README.rst",
    "VERSION",
    "qemu-system-x86_64.exe",
    "qemu-img.exe",
    "*.dll",
    r"share\bios*.bin",
    r"share\vgabios*.bin",
    r"share\*virtio*.rom",
    r"share\linuxboot*.bin",
    r"share\kvmvapic.bin",
    r"share\multiboot*.bin",
    r"share\keymaps\*",
    r"share\pvh*.bin",
    r"share\qboot.rom",
)
RUNTIME_HASH = "e60c9266fbd6799259c74495f19639f1b95981983f2222e41a1e19c7248f0589"


@lru_cache(maxsize=512)
def fileHash(path, identity):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checksum(path):
    info = path.stat()
    return fileHash(path, (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))


def runtimeHash(directory):
    digest = hashlib.sha256()
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or path.is_junction():
            raise RuntimeError("Unexpected link in the private QEMU directory.")
        if path.is_file():
            digest.update(path.relative_to(directory).as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(bytes.fromhex(checksum(path)))
    return digest.hexdigest()


def verify(directory):
    if not directory.is_dir():
        raise RuntimeError(f"Missing QEMU {QEMU_VERSION}. Run Setup Engine.cmd.")
    if directory.is_symlink() or directory.is_junction() or runtimeHash(directory) != RUNTIME_HASH:
        raise RuntimeError(f"QEMU {QEMU_VERSION} is incomplete or changed. Run Setup Engine.cmd.")


def obtain(url, expected, target, inputs, download):
    local = inputs / url.rsplit("/", 1)[-1]
    if local.is_file():
        print(f"Checking local copy of {local.name}...")
        shutil.copyfile(local, target)
    else:
        print(f"Downloading {target.name}...")
        try:
            download(url, target)
        except RuntimeError as error:
            raise RuntimeError(
                f"Cannot download {local.name}. Check HTTPS or place the verified file "
                "in .local/engine-inputs and retry setup."
            ) from error
    if checksum(target) != expected:
        raise RuntimeError(f"{local.name} checksum mismatch. Setup stopped.")


def extract(program, package, output, names):
    subprocess.run(
        [program, "x", "-y", "-o" + str(output), package, *names],
        cwd=program.parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=True,
        timeout=300,
    )


def unpack(work, inputs, download):
    installer = work / QEMU_INSTALLER
    obtain(QEMU_URL, QEMU_HASH, installer, inputs, download)
    for name, expected in EXTRACTORS.items():
        obtain(ARCHIVE_URL + name, expected, work / name, inputs, download)
    tools = work / "tools"
    extract(work / "7zr.exe", work / "7z2606-x64.exe", tools, ARCHIVE_TOOLS)
    for name, expected in ARCHIVE_TOOLS.items():
        if checksum(tools / name) != expected:
            raise RuntimeError(f"Invalid extraction tool: {name}.")
    staged = work / "runtime"
    extract(tools / "7z.exe", installer, staged, FILES)
    return staged


def install(directory, inputs, download):
    """Check all staged files before switching the private runtime."""
    parent = directory.parent
    if any(path.is_symlink() or path.is_junction() for path in (parent, directory)):
        raise RuntimeError("Cannot install QEMU through a linked folder.")
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="setup-", dir=parent) as temporary:
        work = Path(temporary)
        staged = unpack(work, inputs, download)
        verify(staged)
        previous = parent / (work.name + "-previous")
        if directory.exists():
            directory.rename(previous)
        try:
            staged.rename(directory)
        except OSError:
            if previous.exists():
                previous.rename(directory)
            raise
        if previous.exists():
            shutil.rmtree(previous)
