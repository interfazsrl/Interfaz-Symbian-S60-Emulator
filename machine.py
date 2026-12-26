"""Local build appliance. No services exposed outside loopback, no shared host disks."""

import io
import socket
import subprocess
import sys
import time
from pathlib import Path

import paramiko

from studio import engine_disk, host_check
from studio.qemu_runtime import QEMU_VERSION

ROOT = Path(__file__).resolve().parent
ENGINE_DIRECTORY = ROOT / ".local" / "vm"
STAGING = ENGINE_DIRECTORY.with_name("engine-setup")
QEMU_PROGRAMS = ("qemu-img.exe", "qemu-system-x86_64.exe")


def qemuFolder():
    return ROOT / ".local/qemu" / QEMU_VERSION


QEMU_DIRECTORY = qemuFolder()
PORT = 29135


def ready():
    return all(
        (ENGINE_DIRECTORY / name).is_file()
        for name in ("work.qcow2", "debian.qcow2", "seed.iso", "studio", "known_hosts")
    )


def prepare(folder):
    """Create a new installation's private keys, first-boot seed and writable disk."""
    import pycdlib
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    def key(name):
        keyPath = folder / name
        if not keyPath.exists():
            keyPath.write_bytes(
                Ed25519PrivateKey.generate().private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.OpenSSH,
                    serialization.NoEncryption(),
                )
            )
        privateKey = serialization.load_ssh_private_key(keyPath.read_bytes(), None)
        return (
            privateKey.public_key()
            .public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
            .decode()
        )

    public = key("studio")
    host = key("host")
    (folder / "known_hosts").write_text(f"[127.0.0.1]:{PORT} {host}\n")
    user = (
        "#cloud-config\nhostname: s60-lab\nusers:\n  - name: builder\n    shell: /bin/bash\n    lock_passwd: true\n"
        '    sudo: ["ALL=(ALL) NOPASSWD:ALL"]\n    ssh_authorized_keys:\n      - '
        + public
        + "\nssh_pwauth: false\ndisable_root: true\nssh_keys:\n  ed25519_private: |\n    "
        + (folder / "host").read_text().strip().replace("\n", "\n    ")
        + "\n  ed25519_public: "
        + host
        + "\n"
    )
    iso = pycdlib.PyCdlib()
    iso.new(interchange_level=3, joliet=3, rock_ridge="1.09", vol_ident="CIDATA")
    for fileName, data in [
        ("user-data", user),
        ("meta-data", "instance-id: s60lab-01\nlocal-hostname: s60-lab\n"),
    ]:
        encodedData = data.encode()
        iso.add_fp(
            io.BytesIO(encodedData),
            len(encodedData),
            iso_path="/" + fileName.replace("-", "_").upper() + ";1",
            rr_name=fileName,
            joliet_path="/" + fileName,
        )
    iso.write(str(folder / "seed.iso"))
    iso.close()
    if not (folder / "work.qcow2").exists():
        subprocess.run(
            [
                QEMU_DIRECTORY / "qemu-img.exe",
                "create",
                "-f",
                "qcow2",
                "-b",
                "debian.qcow2",
                "-F",
                "qcow2",
                "work.qcow2",
                f"{engine_disk.INITIAL_GIB}G",
            ],
            check=True,
            cwd=folder,
        )


def startEngine():
    if not (ENGINE_DIRECTORY / "work.qcow2").is_file():
        raise RuntimeError("Run Setup Engine.cmd before importing firmware. See docs/engine.md.")
    with socket.socket() as sock:
        if sock.connect_ex(("127.0.0.1", PORT)) == 0:
            return
    from studio.memory import ENGINE_DEFAULT, engineMb

    engine_disk.prepareDisk(ENGINE_DIRECTORY, QEMU_DIRECTORY / "qemu-img.exe")
    launch(ENGINE_DIRECTORY, engineMb() or ENGINE_DEFAULT)


def whpxStartupFailure(detail):
    # Only the final QEMU error can justify a retry. The launch marker always names WHPX.
    message = detail.strip().rpartition("\n")[2].lower()
    if any(
        reason in message
        for reason in (
            "failed to initialize whpx",
            "invalid accelerator whpx",
            "whpx: no accelerator found",
            "whpx: failed to",
            "whpx: could not",
            "whpx: cannot",
            "whpx is not available",
        )
    ):
        return True
    if "whpx" in message and "kernel-irqchip" in message:
        return any(reason in message for reason in ("not found", "unsupported", "not supported"))
    return False


def launch(folder, memory, *, provision=False):
    # Only the empty staging appliance may download build dependencies.
    if provision and (
        folder != STAGING
        or ENGINE_DIRECTORY.exists()
        or folder.is_symlink()
        or folder.is_junction()
    ):
        raise RuntimeError("Online setup requires a separate staging folder.")
    if provision:
        restrict = "off"
    else:
        restrict = "on"
    # Let WHPX deliver the guest's timer interrupts. With userspace APIC,
    # 1 ms sleeps can stretch to a full Windows timer tick (about 16 ms).
    # Retain the compatible WHPX and software paths on older hosts.
    accelerators = ["tcg,thread=multi"]
    if host_check.hasWhpx(QEMU_DIRECTORY):
        accelerators = ["whpx,kernel-irqchip=on", "whpx,kernel-irqchip=off", *accelerators]
    machineType = host_check.selectMachine(QEMU_DIRECTORY)
    options = [
        "-m",
        str(memory),
        "-smp",
        "4",
        "-display",
        "none",
        "-monitor",
        "none",
        "-serial",
        "file:serial.log",
        "-no-reboot",
        "-drive",
        "file=work.qcow2,if=virtio,format=qcow2,discard=unmap",
        "-drive",
        "file=seed.iso,format=raw,media=cdrom,readonly=on",
        "-nic",
        f"user,restrict={restrict},model=virtio-net-pci,hostfwd=tcp:127.0.0.1:{PORT}-:22",
    ]
    log = folder / "vm.log"
    for accelerator in accelerators:
        commandArguments = [
            QEMU_DIRECTORY / "qemu-system-x86_64.exe",
            "-name",
            "Interfaz-Symbian-S60-Emulator",
            "-machine",
            machineType,
            "-accel",
            accelerator,
            *options,
        ]
        with log.open("wb") as out:
            out.write(f"Interfaz accelerator: {accelerator}\n".encode("ascii"))
            out.flush()
            process = subprocess.Popen(
                commandArguments,
                cwd=folder,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=out,
                creationflags=subprocess.CREATE_NO_WINDOW
                | subprocess.CREATE_NEW_PROCESS_GROUP
                | subprocess.NORMAL_PRIORITY_CLASS,
            )
        (folder / "pid").write_text(str(process.pid))
        time.sleep(2)
        status = process.poll()
        if status is None:
            print("VM", process.pid)
            return process
        detail = log.read_text(errors="replace")[-500:]
        if status == 0 or not accelerator.startswith("whpx,") or not whpxStartupFailure(detail):
            raise RuntimeError(detail)


def connect(folder=None):
    if folder is None:
        folder = ENGINE_DIRECTORY
    sshClient = paramiko.SSHClient()
    sshClient.load_host_keys(str(folder / "known_hosts"))
    sshClient.connect(
        "127.0.0.1",
        PORT,
        username="builder",
        pkey=paramiko.Ed25519Key.from_private_key_file(str(folder / "studio")),
        allow_agent=False,
        look_for_keys=False,
        timeout=6,
        banner_timeout=10,
    )
    sshClient.get_transport().sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sshClient.get_transport().set_keepalive(10)
    return sshClient


def execute(sshClient, shellCommand):
    stdin, out, standardError = sshClient.exec_command(shellCommand)
    stdin.close()
    out.channel.set_combine_stderr(True)
    while True:
        chunk = out.channel.recv(8192)
        if not chunk:
            break
        sys.stdout.buffer.write(chunk)
        sys.stdout.buffer.flush()
    return out.channel.recv_exit_status()


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["up"]:
        startEngine()
    else:
        with connect() as sshClient:
            if args[0] == "send":
                with sshClient.open_sftp() as sftp:
                    sftp.put(args[1], args[2])
            else:
                sys.exit(execute(sshClient, args[0]))


def __getattr__(name):
    """Allow updaters bundled with previous releases to verify the new engine."""
    if name == "Q":
        return QEMU_DIRECTORY
    raise AttributeError(name)
