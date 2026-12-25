"""Extend the shared engine drive before boot. Never replace a phone volume."""

import json
import shutil
import subprocess
import threading

GIB = 1024**3
INITIAL_GIB = 128
_lock = threading.Lock()
_REQUEST = "grow-to-gib"


def _image(folder, tool, *args):
    result = subprocess.run(
        [tool, *args],
        cwd=folder,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        detail = result.stderr.decode(errors="replace").strip()
        raise RuntimeError("Cannot prepare the engine disk. " + detail[-300:])
    return result.stdout


def checkHost(folder, required=0):
    if shutil.disk_usage(folder).free < GIB + required:
        raise RuntimeError("Free space on the host drive containing the emulator and try again.")


def prepareDisk(folder, tool):
    """Run only before starting QEMU. An absolute target makes retries safe."""
    checkHost(folder)
    if (folder / "work.qcow2").is_symlink():
        raise RuntimeError("The engine disk must be a regular file.")
    info = json.loads(_image(folder, tool, "info", "-f", "qcow2", "--output=json", "work.qcow2"))
    size = info["virtual-size"]
    if info["format"] != "qcow2" or size <= 0:
        raise RuntimeError("Invalid engine disk.")
    request = folder / _REQUEST
    target = INITIAL_GIB
    if request.is_file():
        value = request.read_text(encoding="ascii").strip()
        if value.isdecimal() and len(value) <= 6 and int(value) <= (size + GIB - 1) // GIB + 32:
            target = max(target, int(value))
    if size < target * GIB:
        _image(folder, tool, "resize", "-f", "qcow2", "work.qcow2", f"{target}G")
    request.unlink(missing_ok=True)


# The Debian image normally grows both layers during boot. Check over SSH
# before creating even a temporary file. /run stays writable on a full root.
_SPACE = """
set -eu
disk=$(cat /sys/class/block/vda/size)
partition=/sys/class/block/vda1
start=$(cat "$partition/start")
length=$(cat "$partition/size")
set -- $(stat -fc '%b %S' .)
if [ "$((disk - start - length))" -gt 2048 ] || [ "$(($1 * $2))" -lt "$((length * 512 * 9 / 10))" ]; then
    test "$(findmnt -rn -o SOURCE,FSTYPE -T .)" = "/dev/vda1 ext4"
    if [ "$((disk - start - length))" -gt 2048 ]; then
        sudo -n env TMPDIR=/run growpart /dev/vda 1 >&2
    fi
    sudo -n resize2fs /dev/vda1 >&2
fi
set -- $(stat -fc '%a %S %b' .)
echo "$((disk * 512))" "$(($1 * $2))" "$(($3 * $2))"
"""


def verifySpace(client, folder, required=0):
    """Reserve working space before upload, including on an already running VM."""
    checkHost(folder, required)
    with _lock:
        stdin, out, standardError = client.exec_command(_SPACE, timeout=90)
        stdin.close()
        data = out.read()
        if out.channel.recv_exit_status():
            raise RuntimeError(
                "Cannot prepare the engine filesystem. "
                + standardError.read().decode(errors="replace").strip()[-300:]
            )
        size, free, capacity = map(int, data.split())
        if capacity < size * 9 // 10:
            raise RuntimeError(
                "The engine filesystem did not expand. Close the emulator and reopen it."
            )
        if free < required + 8 * GIB:
            # The next cold boot extends the disk offline. Never interrupt a
            # running session or add another increment for a repeated request.
            target = (size + GIB - 1) // GIB + 32
            (folder / _REQUEST).write_text(str(target), encoding="ascii")
        if free < required + GIB // 2:
            raise RuntimeError("Engine disk low. Close and reopen the emulator to expand it.")
