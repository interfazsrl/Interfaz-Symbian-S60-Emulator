"""Build a new, private Qembian appliance. Run before the first ROM import."""
import argparse
from contextlib import contextmanager
import hashlib
import http.client
import io
import logging
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

import paramiko

import machine

# QEMU 11.2.0 for Windows x64, pinned to the Windows Package Manager manifest.
QEMU_URL = 'https://qemu.weilnetz.de/w64/2026/qemu-w64-setup-20261218.exe'
QEMU_HASH = '43314f79211c787b33cbee2647fd7dadeb95d805643c34613279663177a1e64a'
# Independent transport for the unmodified 11.1.0 x64 installer. Both SHA-256
# values come from microsoft/winget-pkgs, manifests/s/SoftwareFreedomConservancy/QEMU.
QEMU_BACKUP_URL = ('https://github.com/dextoros/qemu-runtime/releases/download/'
                   'qemu-11.1.0-20260811/qemu-w64-setup-20260811.exe')
QEMU_BACKUP_HASH = 'f98a8aeb5f7faea9765b6dee28316c266cd179d80354a2fed8e50176f9a2e59f'

DEBIAN_URL = ('https://cloud.debian.org/images/cloud/trixie/20261217-2695/'
              'debian-13-genericcloud-amd64-20261217-2695.qcow2')
DEBIAN_HASH = ('95353a3ba8480eb3560ccbb6cff82738d9d0fb066cc30fff9ce8d6978468f8cb'
               '82d5b935b8f150d3f481f33dba62be6b2236e7a79111e33569762269867a2e42')
INPUTS = machine.ROOT / '.local' / 'engine-inputs'
ARCHIVES = ('PDK_4_0a.zip', 'arm-2009q3-63-arm-none-symbianelf-i686-pc-linux-gnu.tar.bz2')
GUEST = machine.ROOT / 'guest'
SCRIPTS = ('bootstrap.sh', 'legacy_container.py', 'install_sdk.py')


class DownloadError(RuntimeError):
    """Network failure eligible for a retry. Validation errors are final."""


def download(url, destination):
    # The embedded Python runtime and the system TLS client can build
    # different certificate chains. Both must validate the server.
    try:
        with urllib.request.urlopen(url, timeout=120) as src, destination.open('wb') as out:
            if hasattr(src, 'geturl') and not src.geturl().startswith('https://'):
                raise RuntimeError('The download was redirected outside HTTPS.')
            shutil.copyfileobj(src, out, length=1024 * 1024)
        return
    except (urllib.error.URLError, http.client.HTTPException, ssl.SSLError,
            ConnectionError, TimeoutError) as error:
        reason = str(error)
    root = os.environ.get('SystemRoot')
    curl = Path(root) / 'System32/curl.exe' if root else None
    if curl and curl.is_file():
        print('Retrying with the system HTTPS client...')
        try:
            result = subprocess.run(
                [curl, '--disable', '--proto', '=https', '--proto-redir', '=https', '--location',
                 '--fail', '--silent', '--show-error', '--connect-timeout', '30',
                 '--speed-limit', '1', '--speed-time', '120', '--output', destination, url],
                stdin=subprocess.DEVNULL, timeout=1800)
            if result.returncode == 0:
                return
        except (OSError, subprocess.TimeoutExpired):
            pass
    raise DownloadError(reason)


def prepare_qemu(installer):
    sources = ((QEMU_URL, QEMU_HASH), (QEMU_BACKUP_URL, QEMU_BACKUP_HASH))
    for url, expected in sources:
        local = INPUTS / url.rsplit('/', 1)[1]
        if local.is_file():
            print(f'Checking local installer {local.name}...')
            shutil.copyfile(local, installer)
            break
    else:
        for url, expected in sources:
            print('Downloading QEMU 11.2.0...' if url == QEMU_URL else
                  'Trying the backup download for QEMU 11.1.0...')
            try:
                download(url, installer)
                break
            except DownloadError as error:
                print(f'Download failed: {error}')
        else:
            raise RuntimeError(
                'Cannot download QEMU. Check the system date and HTTPS connection. '
                f'You can also put {QEMU_URL.rsplit("/", 1)[1]} in .local/engine-inputs '
                'and run Setup Engine.cmd again.')
    with installer.open('rb') as src:
        if hashlib.file_digest(src, 'sha256').hexdigest() != expected:
            raise RuntimeError('QEMU checksum mismatch. The installer was not run.')


def install_qemu():
    with tempfile.TemporaryDirectory(prefix='Interfaz-') as folder:
        installer = Path(folder) / 'qemu-setup.exe'
        prepare_qemu(installer)
        print('Installing QEMU. Approve the installation prompt to continue.')
        # Only the verified Windows installer needs elevation. Keep the emulator
        # and the appliance build in the current user's session.
        shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        command = ("$ErrorActionPreference='Stop'; "
                   "$p=Start-Process -FilePath '.\\qemu-setup.exe' -ArgumentList '/S' "
                   "-WindowStyle Hidden -PassThru -Wait; exit $p.ExitCode")
        status = subprocess.run([shell, '-NoProfile', '-NonInteractive', '-Command', command],
                                cwd=folder).returncode
        if status:
            raise RuntimeError('QEMU installation was cancelled or failed. Run Setup Engine.cmd again.')
    machine.Q = machine.qemu_folder()


def check(*, install=False):
    if sys.version_info < (3, 12):
        raise RuntimeError('Use the packaged runtime or Python 3.12 or later.')
    import pycdlib  # Needed to create the first-boot seed.
    for file in SCRIPTS:
        if not (GUEST / file).is_file():
            raise RuntimeError(f'Missing guest/{file}. Extract the entire release first.')
    space = shutil.disk_usage(machine.ROOT).free / (1024 ** 3)
    print(f'{space:.1f} GiB free on the application drive.')
    if not machine.ready() and not (machine.STAGING / 'work.qcow2').exists():
        if space < 40:
            raise RuntimeError('Extract the application on a drive with at least 40 GiB free.')
        if machine.VM.exists():
            raise RuntimeError('An existing engine cannot be replaced. Use a clean extraction.')
    files = [machine.Q / name for name in machine.QEMU_PROGRAMS]
    if install and not any(file.exists() for file in files):
        install_qemu()
    for name in machine.QEMU_PROGRAMS:
        if not (machine.Q / name).is_file():
            if not install:
                raise RuntimeError(f'Missing {name}. Run Setup Engine.cmd to install QEMU.')
            raise RuntimeError(f'Incomplete QEMU installation. Missing {name}. See docs/engine.md.')
    print('Host dependencies found. Engine:', 'installed' if machine.ready() else 'not installed')


def verify(path):
    with path.open('rb') as f:
        if hashlib.file_digest(f, 'sha512').hexdigest() != DEBIAN_HASH:
            raise RuntimeError(f'Invalid Debian image checksum. Check {path.name} before retrying.')


def download_base(folder):
    image = folder / 'debian.qcow2'
    if image.exists():
        verify(image)
        return
    print('Downloading the Debian 13 base image...')
    tmp = image.with_suffix('.partial')
    try:
        download(DEBIAN_URL, tmp)
    except DownloadError as error:
        raise RuntimeError('Cannot download Debian. Check the system date and HTTPS '
                           f'connection, then run Setup Engine.cmd again. {error}') from error
    verify(tmp)
    tmp.replace(image)


def sdk_archive(root):
    """Only import development headers and import libraries from the selected SDK."""
    stream = io.BytesIO()
    names = set()
    with tarfile.open(fileobj=stream, mode='w:gz') as archive:
        for folder, extensions in (('include', {'.h', '.inl', '.hrh', '.rh'}),
                                   ('release/armv5/lib', {'.dso'})):
            for path in (root / folder).rglob('*'):
                if not path.is_file() or path.suffix.lower() not in extensions:
                    continue
                if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
                    raise ValueError(f'Unexpected link in SDK: {path.name}')
                name = path.relative_to(root).as_posix().lower()
                if name in names:
                    raise ValueError(f'Duplicate SDK file: {name}')
                names.add(name)
                archive.add(path, arcname=name, recursive=False)
    if not {'include/variant/symbian_os_v9.2.hrh', 'include/e32base.h',
            'release/armv5/lib/euser.dso'} <= names:
        raise ValueError('Select the Epoc32 folder of the S60 3rd Edition FP1 SDK.')
    stream.seek(0)
    return stream


def wait_for_boot(folder, process):
    # QEMU opens its forwarding socket before sshd starts. Paramiko logs the
    # handshake traceback for each failed probe, even though we handle retries.
    logger = logging.getLogger('paramiko.transport')
    previous_level = logger.level
    logger.setLevel(logging.CRITICAL)
    end = time.monotonic() + 300
    problem = 'QEMU stopped'
    try:
        while time.monotonic() < end and process.poll() is None:
            try:
                return machine.connect(folder)
            except (paramiko.BadHostKeyException, paramiko.AuthenticationException):
                raise
            except (EOFError, OSError, paramiko.SSHException) as exc:
                problem = str(exc) or 'SSH connection closed'
                time.sleep(2)
    finally:
        logger.setLevel(previous_level)
    raise RuntimeError(f'Engine startup failed ({problem}). See {folder.name}/vm.log and serial.log.')


@contextmanager
def appliance(folder, *, online):
    # Never attach to a guest launched by another application or installation.
    with socket.socket() as sock:
        if sock.connect_ex(('127.0.0.1', machine.PORT)) == 0:
            raise RuntimeError('Close the emulator and wait for its engine to shut down first.')
    process = machine.launch(folder, 5120, provision=online)
    try:
        with wait_for_boot(folder, process) as client:
            try:
                yield client
            finally:
                try:
                    _, out, _ = client.exec_command('sudo /usr/bin/systemctl poweroff', timeout=10)
                    out.channel.recv_exit_status()
                except (OSError, EOFError, paramiko.SSHException):
                    pass  # Shutdown can disconnect the SSH client first.
    finally:
        try:
            process.wait(timeout=90)
        except subprocess.TimeoutExpired:
            if online:
                # A failed installer must not leave the staging guest online.
                process.terminate()
                process.wait(timeout=15)
            raise RuntimeError('Engine shutdown timed out. Check the VM log before retrying.')
    if process.returncode:
        raise RuntimeError('The engine stopped unexpectedly. Check the VM log.')


def send_script(sftp, name):
    # Source checkouts on Windows may use CRLF.
    data = (GUEST / name).read_bytes().replace(b'\r\n', b'\n')
    sftp.putfo(io.BytesIO(data), name)


def provision():
    folder = machine.STAGING
    folder.mkdir(exist_ok=True, parents=True)
    if folder.is_symlink() or folder.is_junction() or machine.VM.exists():
        raise RuntimeError('An existing engine cannot be replaced. Use a clean extraction.')
    if not (folder / 'work.qcow2').exists() and shutil.disk_usage(folder).free < 40 * 1024**3:
        raise RuntimeError('Extract the application on a drive with at least 40 GiB free.')
    download_base(folder)
    if not (folder / 'work.qcow2').exists():
        machine.prepare(folder)
    print('Starting a new appliance with temporary network access for build dependencies.')
    with appliance(folder, online=True) as client:
        with client.open_sftp() as sftp:
            send_script(sftp, 'bootstrap.sh')
            send_script(sftp, 'legacy_container.py')
            for name in ARCHIVES:
                path = INPUTS / name
                if path.is_file():
                    print(f'Copying {name} to the engine for checksum verification...')
                    sftp.put(str(path), name)
        if machine.execute(client, 'bash bootstrap.sh'):
            raise RuntimeError('Engine setup failed. Correct the reported error and rerun setup.')
    folder.rename(machine.VM)
    print('Engine installed. Normal startup uses an offline appliance.')


def install_sdk(archive):
    print('Installing the optional SDK in offline mode...')
    with appliance(machine.VM, online=False) as client:
        with client.open_sftp() as sftp:
            send_script(sftp, 'install_sdk.py')
            sftp.putfo(archive, 'fp1-input.tar.gz')
        if machine.execute(client, 'python3 install_sdk.py'):
            raise RuntimeError('Cannot install the optional SDK. Check the selected Epoc32 folder.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Check host prerequisites without starting a VM.')
    parser.add_argument('--sdk', type=Path, help='Optional path to the S60 3rd Edition FP1 Epoc32 folder.')
    options = parser.parse_args()
    check(install=not options.check)
    sdk = sdk_archive(options.sdk) if options.sdk else None
    if options.check:
        return
    if not machine.ready():
        provision()
    if sdk:
        install_sdk(sdk)
    else:
        print('For N95 8GB animated icons, see docs/engine.md.')
    print('You can now open Interfaz Symbian S60 Emulator.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, ValueError, ImportError, paramiko.SSHException,
            subprocess.SubprocessError) as error:
        sys.exit(f'Setup failed: {error}')
