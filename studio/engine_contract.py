"""Verify the import toolchain inside an installed engine without network access."""

import hashlib
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Only immutable Qembian inputs. Setup customizes in-container.sh and build-elf2e32.sh.
# Phone profiles, generated files, firmware and owner-managed features are out of scope.
REVISION = "debcf0e8758983bef07d370a21ce4217b33b131b"
TOOL_HASHES = {
    "personalities/registry.toml": "7915524706e7eb0c6d76079eeefa23b953e1d42d7a80c232f5d145626e074a03",
    "scripts/build-standins.sh": "d253e6fcabc7bf60094c5de9096876918993ccc6cb65841edc50aeb52b49898a",
    "scripts/build-syborg.sh": "2f75ce8c24756adcc7afced337d3735839a65b33ab6caca4fad2f1cc68d65979",
    "sources.lock": "93849628aadbc3f974e50c8c5462f6d2283c8605b5cdc3ba19a0a5ba56770d25",
    "tools/device.py": "f6fda92ca1d644ce84d1986f814bf284d05d5012d188b466e90697ebb90a5376",
    "tools/dtb_set.py": "10f5227623a0921d763b9b8dfc897e59c3e371db5acc2898bba8e2c51ce241b8",
    "tools/fiasco.py": "a3dbd9b29081e05084591b6445e8c0a06d9abf416aecb81a89ac7f33eb95e1a5",
    "tools/fw/identify.py": "9a86fc5ad582ca71b7b0da0834d0597c4cd6445324d092be22b83cdf60ae91b0",
    "tools/fw/identity.py": "9eafd4a533a45b4f66b2b9b67ccec267bc4909c76279ae8a8dc4c8280fab3c7a",
    "tools/fw/inventory.py": "9172228ee419e04fecce8feac9eeacc6cab7aad6f4d21724793f247a6a681659",
    "tools/fw/layout.py": "a475a86472f22292644dbd58f20e648cfc3dd4212df97ebd91f6116a22ee00aa",
    "tools/fw/store.py": "31ca9f6c26cc747def82acb4b99c30293818bfb7b88b15576be312d426d446ad",
    "tools/fw/unpack.py": "be12e783828d914ed910460e9bd1cfdf4b801176afda186a0beb24717d937013",
    "tools/instance.py": "f8a2120f59d97a0a7b2e4d4dc3b37c303874f9bf79b7364e849ef786b9bb9344",
    "tools/personality/gen_exec_map.py": "4e1c1b29b1418391f10e3ff2ceb706a206ae373b01e3b67f5660998808577d6d",
    "tools/rom_unpage.py": "d826a8da009aee0e3ad0781d00341f46ac50df6d916691d677b38654becd5fdf",
    "tools/romcompose.py": "7245306af9d5efc29ed7da04f7356db00f67ffd88364112120e8717e07e8d23f",
    "tools/romimg.py": "3f911a6639e906afc7a784c416fad9c0546dcdb40b27a5f2213b2639ddb4a492",
}
EXECUTABLES = {"scripts/build-standins.sh", "scripts/build-syborg.sh", "tools/fw/inventory.py"}
TOOL_LIMIT = 1024 * 1024
CHECK_TIMEOUT = 30


def fingerprint():
    manifest = json.dumps(TOOL_HASHES, sort_keys=True).encode("ascii")
    return REVISION[:12] + "/" + hashlib.sha256(manifest).hexdigest()[:16]


def localGit(root, *arguments):
    return subprocess.run(
        ["git", "--git-dir=.git", "--no-replace-objects", "-c", "protocol.allow=never", *arguments],
        cwd=root,
        env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0"),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=True,
    ).stdout


def requestPackage(missing):
    print("REQUEST " + " ".join(missing), flush=True)
    recovered = {}
    for name in missing:
        header = sys.stdin.buffer.readline(12)
        if not header.endswith(b"\n") or not header[:-1].isdigit():
            raise RuntimeError(f"No valid package data for {name}.")
        length = int(header)
        if not 0 < length <= TOOL_LIMIT:
            raise RuntimeError(f"Invalid package size for {name}.")
        content = sys.stdin.buffer.read(length)
        if len(content) != length or hashlib.sha256(content).hexdigest() != TOOL_HASHES[name]:
            raise RuntimeError(f"The packaged copy of {name} failed verification.")
        recovered[name] = content
    return recovered


def missingTools(root, missing):
    """Validate all requested objects before creating any files."""
    recovered = {}
    try:
        if localGit(root, "rev-parse", "--verify", "HEAD").strip() != REVISION.encode("ascii"):
            raise RuntimeError(f"Cannot restore {missing[0]} from a different engine revision.")
        for name in missing:
            content = localGit(root, "cat-file", "blob", REVISION + ":" + name)
            if hashlib.sha256(content).hexdigest() != TOOL_HASHES[name]:
                raise RuntimeError(f"The local engine copy of {name} failed verification.")
            recovered[name] = content
    except (OSError, subprocess.SubprocessError):
        # Older appliances can have the correct tools but no Git object store.
        return requestPackage(missing)
    return recovered


def restoreMissing(path, content, executable):
    # A hard link publishes a complete file and cannot replace a concurrent edit.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete_on_close=False) as output:
        temporary = Path(output.name)
        output.write(content)
        output.close()
        if executable:
            temporary.chmod(0o755)
        else:
            temporary.chmod(0o644)
        os.link(temporary, path)


def verifyTools(root):
    missing = []
    for name, expected in TOOL_HASHES.items():
        path = root / name
        if not path.parent.is_dir() or path.parent.resolve() != path.parent:
            raise RuntimeError(f"Invalid engine folder for {name}.")
        try:
            info = path.lstat()
        except FileNotFoundError:
            missing.append(name)
            continue
        if not stat.S_ISREG(info.st_mode):
            raise RuntimeError(f"Invalid engine tool {name}.")
        with path.open("rb") as source:
            actual = hashlib.file_digest(source, "sha256").hexdigest()
        if actual != expected:
            raise RuntimeError(
                f"Engine mismatch in {name}. Expected {expected[:12]}, found {actual[:12]}. "
                "Local changes were kept."
            )
        if name in EXECUTABLES and not os.access(path, os.X_OK):
            raise RuntimeError(f"Engine tool {name} is not executable.")
    if missing:
        for name, content in missingTools(root, missing).items():
            restoreMissing(root / name, content, name in EXECUTABLES)
    return fingerprint()


def sendPackage(request, inputStream):
    names = request.removeprefix("REQUEST ").split(" ")
    if len(set(names)) != len(names) or not set(names).issubset(TOOL_HASHES):
        raise RuntimeError("Invalid engine tool request.")
    root = Path(__file__).resolve().parents[1] / "vendor/qembian"
    for name in names:
        path = root / name
        try:
            if path.resolve() != path or not path.is_file():
                raise RuntimeError(f"Missing packaged tool {name}. Extract the full release.")
            with path.open("rb") as source:
                content = source.read(TOOL_LIMIT + 1)
        except OSError as error:
            raise RuntimeError(f"Could not read packaged tool {name}.") from error
        if len(content) > TOOL_LIMIT or hashlib.sha256(content).hexdigest() != TOOL_HASHES[name]:
            raise RuntimeError(f"Packaged tool {name} failed verification.")
        inputStream.write(str(len(content)).encode("ascii") + b"\n" + content)
    inputStream.flush()


def responseLine(outputStream):
    line = outputStream.readline(1024)
    if not line.endswith("\n") or not line[:-1].isprintable():
        raise RuntimeError("Invalid engine verification response.")
    return line[:-1]


def ensureImportTools(sshClient):
    """Run this check once per import on the local appliance before uploading inputs."""
    source = Path(__file__).read_text(encoding="utf-8")
    command = shlex.join(["python3", "-I", "-B", "-c", source, "--check-import-tools"])
    deadline = time.monotonic() + CHECK_TIMEOUT
    inputStream, outputStream, _ = sshClient.exec_command(command, timeout=CHECK_TIMEOUT)
    channel = outputStream.channel
    try:
        response = responseLine(outputStream)
        if response.startswith("REQUEST "):
            sendPackage(response, inputStream)
            response = responseLine(outputStream)
        while not channel.exit_status_ready():
            if time.monotonic() >= deadline:
                raise TimeoutError
            time.sleep(0.02)
        if channel.recv_exit_status() or response != fingerprint():
            if response.startswith("Import stopped. "):
                raise RuntimeError(response)
            raise RuntimeError("The engine could not verify its import tools.")
        return response
    except TimeoutError as error:
        raise RuntimeError("Engine tool verification timed out.") from error
    finally:
        channel.close()


if __name__ == "__main__" and sys.argv[1:] == ["--check-import-tools"]:
    try:
        print(verifyTools(Path.home() / "engine"))
    except RuntimeError as error:
        print(f"Import stopped. {error}")
        raise SystemExit(1) from error
    except OSError as error:
        print(f"Import stopped. Engine tool access failed (OS error {error.errno}).")
        raise SystemExit(1) from error
