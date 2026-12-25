"""Build Qembian's i386 toolchain without network access inside its old image.

The Debian 6 package archive uses retired signing keys. Pin the base image
and both package indexes, resolve with the original apt in an offline
container, then fetch and verify each package on Debian 13.
"""

import bz2
import hashlib
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = (
    "docker.io/debian/eol@sha256:80ed3d6f933f102b35efaa1a9a7513e5ed9937c5a93c289dd6e2e1db51d6f331"
)
IMAGE = "localhost/qembian-legacy:squeeze-i386"
ORIGIN = "https://archive.debian.org/debian/"
INDEX = "dists/squeeze/main/binary-i386/Packages.bz2"
INDEX_SHA = "c08899011a7a2b0df4da08f91eef3a80d112a247df988b1c966c9fb64c812392"
# The image already has LTS libc and OpenSSL. Its development headers must match.
LTS_INDEX = "dists/squeeze-lts/main/binary-i386/Packages.bz2"
LTS_SHA = "b2be628d987a99024f97cc81fcfc8f989a8248bf5713b42e3f86d217534ee863"
MIRROR = Path.home() / "squeeze-mirror"
LOCAL_APT = (
    "printf 'deb file:/mirror ./\\n' > /etc/apt/sources.list && "
    "mkdir -p /tmp/empty-sources && "
    "echo 'Dir::Etc::sourceparts \"/tmp/empty-sources\";' > /etc/apt/apt.conf.d/99local && "
    "apt-get update -qq"
)


def verify(file, digest):
    if not file.is_file():
        return False
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def fetch(entry):
    name, digest = entry
    file = MIRROR / name
    if not verify(file, digest):
        file.parent.mkdir(parents=True, exist_ok=True)
        temporaryPath = file.with_suffix(file.suffix + ".partial")
        subprocess.run(
            [
                "curl",
                "-fsSL",
                "--proto",
                "=https",
                "--retry",
                "4",
                "--retry-all-errors",
                "-o",
                temporaryPath,
                ORIGIN + name,
            ],
            check=True,
        )
        if not verify(temporaryPath, digest):
            raise ValueError(f"Legacy package checksum mismatch: {name}")
        temporaryPath.replace(file)
    return file


def packages(index):
    packages = {}
    for block in index.strip().split("\n\n"):
        fields = dict(
            line.split(": ", 1)
            for line in block.splitlines()
            if line.startswith(("Package: ", "Version: ", "Filename: ", "SHA256: "))
        )
        packages[fields["Package"], fields["Version"]] = (fields["Filename"], fields["SHA256"])
    return packages


def recipe(source):
    install = re.search(
        r"apt-get install -y -qq --no-install-recommends\s+(.*?)\s+&& apt-get clean",
        source.replace("\\\n", " "),
    )
    if (
        not install
        or source.count("apt-get update -qq") != 1
        or source.count("FROM docker.io/debian/eol:squeeze") != 1
    ):
        raise ValueError("Unexpected Qembian container recipe.")
    adapted = source.replace("FROM docker.io/debian/eol:squeeze", "FROM " + BASE)
    return install[1].split(), adapted.replace("apt-get update -qq", LOCAL_APT)


def main():
    if subprocess.run(["podman", "image", "exists", IMAGE]).returncode == 0:
        return
    print("Preparing the offline Symbian build container...", flush=True)
    packageList, instructions = recipe(Path("container/Containerfile").read_text())
    index = (
        b"\n\n".join(
            bz2.decompress(fetch(entry).read_bytes()).rstrip()
            for entry in ((INDEX, INDEX_SHA), (LTS_INDEX, LTS_SHA))
        )
        + b"\n\n"
    )
    (MIRROR / "Packages").write_bytes(index)
    entries = packages(index.decode())
    mount = f"{MIRROR}:/mirror:ro"
    subprocess.run(["podman", "pull", "--arch", "386", BASE], check=True)
    result = subprocess.run(
        [
            "podman",
            "run",
            "--rm",
            "--network=none",
            "--arch",
            "386",
            "--pull=never",
            "--volume",
            mount,
            BASE,
            "/bin/sh",
            "-ec",
            LOCAL_APT + ' && apt-get -s install --no-install-recommends "$@"',
            "apt",
            *packageList,
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    if result.returncode:
        raise RuntimeError(f"Legacy package resolution failed.\n{result.stdout[-3000:]}")
    names = re.findall(r"^Inst (\S+) (?:\[\S+\] )?\((\S+)", result.stdout, re.M)
    if not names or len(names) != len(re.findall(r"^Inst ", result.stdout, re.M)):
        raise ValueError("Failed to resolve i386 build dependencies.")
    print(f"Verifying {len(names)} legacy packages...", flush=True)
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(fetch, (entries[name] for name in names)))
    dest = Path("container/Containerfile.offline")
    dest.write_text(instructions)
    subprocess.run(
        [
            "podman",
            "build",
            "--network=none",
            "--arch",
            "386",
            "--pull=never",
            "--volume",
            mount,
            "-t",
            IMAGE,
            "-f",
            dest,
            "container",
        ],
        check=True,
    )


if __name__ == "__main__":
    main()
