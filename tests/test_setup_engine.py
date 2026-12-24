"""Offline tests. Never boot, stop or modify an installed appliance."""
import hashlib
import io
import logging
import os
import shutil
import ssl
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
import urllib.error
from unittest.mock import Mock, patch

import paramiko

import machine
import setup_engine as setup
from guest import install_sdk, legacy_container


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.vm = self.temp / 'vm'
        self.stage = self.temp / 'engine-setup'
        self.enterContext(patch.object(machine, 'VM', self.vm))
        self.enterContext(patch.object(machine, 'STAGING', self.stage))
        self.enterContext(patch.object(setup, 'INPUTS', self.temp / 'inputs'))
        self.enterContext(patch.object(machine.time, 'sleep'))
        self.popen = self.enterContext(patch.object(machine.sp, 'Popen'))
        self.popen.return_value.poll.return_value = None
        self.popen.return_value.pid = 1

    def test_setup_only_network_and_unchanged_runtime(self):
        self.stage.mkdir()
        machine.launch(self.stage, 5120, provision=True)
        setup_args = self.popen.call_args.args[0]
        self.assertIn('restrict=off', setup_args[-1])
        self.assertIn('hostfwd=tcp:127.0.0.1:', setup_args[-1])
        self.vm.mkdir()
        machine.launch(self.vm, 5120)
        self.assertIn('restrict=on', self.popen.call_args.args[0][-1])
        for path in (self.stage, self.vm):
            with self.assertRaises(RuntimeError):
                machine.launch(path, 5120, provision=True)
        self.assertEqual(self.popen.call_count, 2)

    def test_existing_install_preserved(self):
        self.vm.mkdir()
        for file in ('work.qcow2', 'debian.qcow2', 'seed.iso', 'studio', 'known_hosts'):
            (self.vm / file).touch()
        self.assertTrue(machine.ready())
        with patch.object(setup, 'check'), patch.object(sys, 'argv', ['setup_engine.py']), \
                patch.object(setup, 'provision') as bootstrap:
            setup.main()
            bootstrap.assert_not_called()
        self.popen.assert_not_called()

    def test_missing_install_explains_next_step(self):
        self.assertFalse(machine.ready())
        with self.assertRaisesRegex(RuntimeError, 'Setup Engine'):
            machine.up()
        self.popen.assert_not_called()

    def test_qemu_download_verified_before_install_and_existing_tools_reused(self):
        data = b'installer fixture'
        qemu = self.temp / 'tools'
        qemu.mkdir()

        def fake_setup(args, cwd):
            self.assertEqual((Path(cwd) / 'qemu-setup.exe').read_bytes(), data)
            self.assertIn('Start-Process', args[-1])
            self.assertIn('-Wait', args[-1])
            for name in machine.QEMU_PROGRAMS:
                (qemu / name).touch()
            return subprocess.CompletedProcess(args, 0)

        with patch.object(machine, 'Q', qemu), patch.object(machine, 'qemu_folder', return_value=qemu), \
                patch.object(shutil, 'disk_usage', return_value=Mock(free=50*1024**3)), \
                patch.object(setup, 'QEMU_HASH', hashlib.sha256(data).hexdigest()), \
                patch('urllib.request.urlopen', side_effect=[io.BytesIO(b'invalid'), io.BytesIO(data)]) as get, \
                patch.object(subprocess, 'run', side_effect=fake_setup) as launch:
            with self.assertRaisesRegex(RuntimeError, 'Setup Engine.cmd'):
                setup.check()
            get.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, 'checksum mismatch'):
                setup.check(install=True)
            launch.assert_not_called()
            setup.check(install=True)
            setup.check(install=True)
            launch.assert_called_once()
            self.assertEqual(get.call_count, 2)

    def test_expired_certificate_retries_with_verified_system_https(self):
        curl = self.temp / 'System32/curl.exe'
        curl.parent.mkdir()
        curl.touch()
        installer = self.temp / 'install.exe'
        data = b'official installer'

        def retry(args, **kwargs):
            self.assertEqual(args[0], curl)
            self.assertEqual(args[-1], setup.QEMU_URL)
            self.assertEqual(args[args.index('--proto-redir') + 1], '=https')
            self.assertNotIn('--insecure', args)
            self.assertIn('--disable', args)
            Path(args[args.index('--output') + 1]).write_bytes(data)
            return subprocess.CompletedProcess(args, 0)

        expired = urllib.error.URLError(ssl.SSLCertVerificationError('certificate has expired'))
        with patch.dict(os.environ, SystemRoot=str(self.temp)), \
                patch.object(setup, 'QEMU_HASH', hashlib.sha256(data).hexdigest()), \
                patch('urllib.request.urlopen', side_effect=expired), \
                patch.object(subprocess, 'run', side_effect=retry) as client:
            setup.prepare_qemu(installer)
            client.assert_called_once()
            self.assertEqual(installer.read_bytes(), data)

    def test_backup_download_must_match_its_own_hash(self):
        data = b'backup installer'
        installer = self.temp / 'install.exe'
        with patch.dict(os.environ, SystemRoot=str(self.temp)), \
                patch.object(setup, 'QEMU_BACKUP_HASH', hashlib.sha256(data).hexdigest()), \
                patch('urllib.request.urlopen', side_effect=[
                    TimeoutError(), io.BytesIO(data), TimeoutError(), io.BytesIO(b'invalid')]) as get:
            setup.prepare_qemu(installer)
            self.assertEqual(installer.read_bytes(), data)
            self.assertEqual(get.call_args.args[0], setup.QEMU_BACKUP_URL)
            with self.assertRaisesRegex(RuntimeError, 'checksum mismatch'):
                setup.install_qemu()
        self.popen.assert_not_called()

    def test_local_qemu_is_verified_without_network(self):
        setup.INPUTS.mkdir()
        local = setup.INPUTS / setup.QEMU_URL.rsplit('/', 1)[1]
        data = b'local installer'
        installer = self.temp / 'install.exe'
        with patch.object(setup, 'QEMU_HASH', hashlib.sha256(data).hexdigest()), \
                patch.object(setup, 'download') as get:
            local.write_bytes(data)
            setup.prepare_qemu(installer)
            self.assertEqual(installer.read_bytes(), data)
            local.write_bytes(b'wrong version')
            with self.assertRaisesRegex(RuntimeError, 'checksum mismatch'):
                setup.install_qemu()
            get.assert_not_called()
        self.popen.assert_not_called()

    def test_network_failure_explains_local_qemu_recovery(self):
        with patch.object(setup, 'download', side_effect=setup.DownloadError('connection failed')):
            with self.assertRaisesRegex(RuntimeError, 'engine-inputs'):
                setup.install_qemu()
        self.popen.assert_not_called()

    def test_check_only_and_partial_install_never_install(self):
        with patch.object(machine, 'Q', self.temp), patch.object(setup, 'install_qemu') as launch, \
                patch.object(shutil, 'disk_usage', return_value=Mock(free=50*1024**3)), \
                patch.object(sys, 'argv', ['setup_engine.py','--check']):
            with self.assertRaisesRegex(RuntimeError, 'Missing'):
                setup.main()
            (self.temp / machine.QEMU_PROGRAMS[0]).touch()
            with self.assertRaisesRegex(RuntimeError, 'Incomplete'):
                setup.check(install=True)
            launch.assert_not_called()

    def test_mismatched_download_never_activated(self):
        original = b'base'
        with patch.object(setup, 'DEBIAN_HASH', hashlib.sha512(original).hexdigest()), \
                patch('urllib.request.urlopen', side_effect=[io.BytesIO(b'corrupt'), io.BytesIO(original)]) as request:
            with self.assertRaisesRegex(RuntimeError, 'checksum'):
                setup.download_base(self.temp)
            self.assertFalse((self.temp / 'debian.qcow2').exists())
            setup.download_base(self.temp)
            setup.download_base(self.temp)
            self.assertEqual(request.call_count, 2)
            self.assertEqual((self.temp / 'debian.qcow2').read_bytes(), original)

    def test_failed_build_does_not_replace_an_engine(self):
        self.stage.mkdir()
        (self.stage / 'work.qcow2').touch()
        with patch.object(setup, 'download_base'), patch.object(setup, 'appliance') as vm, \
                patch.object(machine, 'execute', return_value=1):
            with self.assertRaisesRegex(RuntimeError, 'setup failed'):
                setup.provision()
            vm.assert_called_once_with(self.stage, online=True)
        self.assertTrue(self.stage.exists())
        self.assertFalse(self.vm.exists())

    def test_quiet_boot_retry_reports_fatal_errors(self):
        logger = logging.getLogger('paramiko.transport')
        level = logger.level
        process = Mock()
        process.poll.return_value = None
        with patch.object(machine, 'connect', side_effect=[paramiko.SSHException('banner'), 'ok']):
            self.assertEqual(setup.wait_for_boot(self.stage, process), 'ok')
        with patch.object(machine, 'connect', side_effect=paramiko.AuthenticationException('wrong key')):
            with self.assertRaisesRegex(paramiko.AuthenticationException, 'wrong key'):
                setup.wait_for_boot(self.stage, process)
        self.assertEqual(logger.level, level)

    def test_sdk_filters_and_normalizes_files(self):
        sdk = self.temp / 'Epoc32'
        expected = ['Include/Variant/Symbian_OS_v9.2.hrh', 'Include/e32base.h', 'Release/armv5/lib/EUser.dso']
        with self.assertRaises(ValueError):
            setup.sdk_archive(sdk)
        for file in expected + ['Include/test.img', 'Release/armv5/lib/test.exe', 'project.txt']:
            dst = sdk / file
            dst.parent.mkdir(exist_ok=True, parents=True)
            dst.write_bytes(b'test')
        archive = self.temp / 'sdk.tar.gz'
        archive.write_bytes(setup.sdk_archive(sdk).read())
        out = self.temp / 'offline'
        install_sdk.unpack(archive, out)
        files = [p.relative_to(out).as_posix() for p in out.rglob('*') if p.is_file()]
        self.assertCountEqual(files, [f.lower() for f in expected])

    def test_unexpected_sdk_content_rejected(self):
        archive = self.temp / 'sdk.tar.gz'
        with tarfile.open(archive, 'w:gz') as package:
            package.addfile(tarfile.TarInfo('include/../outside.h'))
        with self.assertRaisesRegex(ValueError, 'Unexpected SDK'):
            install_sdk.unpack(archive, self.temp / 'out')
        self.assertFalse((self.temp / 'out' / 'outside.h').exists())

    def test_legacy_mirror_preserves_both_stable_and_lts_versions(self):
        indexes = '\n\n'.join(
            f'Package: libc6-dev\nVersion: {version}\nFilename: pool/{file}.deb\nSHA256: {file}'
            for version, file in [('2.11.3-4', 'stable'), ('2.11.3-4+deb6u11', 'lts')])
        packages = legacy_container.packages(indexes)
        self.assertEqual(packages['libc6-dev', '2.11.3-4'], ('pool/stable.deb', 'stable'))
        self.assertEqual(packages['libc6-dev', '2.11.3-4+deb6u11'], ('pool/lts.deb', 'lts'))

    def test_legacy_container_uses_verified_local_mirror(self):
        original = ('FROM docker.io/debian/eol:squeeze\n'
                    'RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends '
                    'gcc make && apt-get clean\n')
        packages, text = legacy_container.recipe(original)
        self.assertEqual(packages, ['gcc', 'make'])
        self.assertIn('file:/mirror', text)
        self.assertIn(legacy_container.BASE, text)
        with patch.object(legacy_container, 'MIRROR', self.temp), \
                patch.object(subprocess, 'run', side_effect=lambda command, **_: Path(command[-2]).write_bytes(b'bad')):
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                legacy_container.fetch(('pool/test.deb', '0' * 64))
        self.assertFalse((self.temp / 'pool/test.deb').exists())


if __name__ == '__main__':
    unittest.main()
