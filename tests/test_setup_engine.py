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
import tempfile
import unittest
import urllib.error
from unittest.mock import Mock, patch

import paramiko

import machine
import setup_engine as setup
from guest import legacy_container, mesa_runtime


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

    def test_fresh_setup_installs_graphics_and_agent_tools_without_phone_firmware(self):
        with patch.object(setup, 'download_base'), patch.object(setup, 'appliance') as vm, \
                patch.object(shutil, 'disk_usage', return_value=Mock(free=50 * 1024**3)), \
                patch.object(setup, 'send_graphics') as graphics, \
                patch.object(machine, 'execute', return_value=0) as execute, \
                patch.object(machine, 'prepare'):
            setup.provision()
        client = vm.return_value.__enter__.return_value
        sftp = client.open_sftp.return_value.__enter__.return_value
        graphics.assert_called_once_with(sftp)
        files = {call.args[1]: call.args[0].getvalue() for call in sftp.putfo.call_args_list}
        self.assertIn(b'python3 "$HOME/mesa_runtime.py"', files['bootstrap.sh'])
        self.assertLessEqual({'mesa_check.c', 'mesa_runtime.py'}, files.keys())
        self.assertIn(b'python3 "$HOME/build_icons.py" --prepare', files['bootstrap.sh'])
        self.assertIn(b'bash "$HOME/build.sh" agent', files['bootstrap.sh'])
        self.assertLessEqual({'build_icons.py', 'build.sh', 'open_package.cpp'}, files.keys())
        self.assertNotIn('install_sdk.py', files)
        self.assertFalse(any(b'\r\n' in data for data in files.values()))
        execute.assert_called_once_with(client, 'bash bootstrap.sh')
        self.assertTrue(self.vm.is_dir())

    def test_graphics_upgrade_uses_bundled_packages_once_without_network(self):
        test = self.temp / 'mesa' / 'renderer.deb'
        test.parent.mkdir()
        test.write_bytes(b'graphics')
        packages = {'m/test/renderer.deb': hashlib.sha256(test.read_bytes()).hexdigest()}
        sftp = Mock()
        sftp.stat.side_effect = [FileNotFoundError(), None, FileNotFoundError()]
        with patch.object(setup, 'GUEST', self.temp), patch.object(setup, 'download') as get, \
                patch.object(mesa_runtime, 'PACKAGES', packages):
            setup.send_graphics(sftp)
            setup.send_graphics(sftp)
            test.write_bytes(b'invalid')
            with self.assertRaisesRegex(RuntimeError, 'checksum mismatch'):
                setup.send_graphics(sftp)
        get.assert_not_called()
        sftp.put.assert_called_once()
        source, remote = sftp.put.call_args.args
        self.assertEqual(source, str(test))
        sftp.posix_rename.assert_called_once_with(remote, test.name)

    def test_source_graphics_download_is_checked_before_caching(self):
        packages = {'m/test/renderer.deb': hashlib.sha256(b'correct').hexdigest()}
        cache = self.temp / 'cache'
        with patch.object(setup, 'GUEST', self.temp), patch.object(mesa_runtime, 'PACKAGES', packages), \
                patch.object(setup, 'download') as download:
            download.side_effect = lambda url, dst: dst.write_bytes(b'invalid')
            with self.assertRaisesRegex(RuntimeError, 'checksum mismatch'):
                list(setup.graphics_packages(cache))
            self.assertFalse((cache / 'renderer.deb').exists())
            download.side_effect = lambda url, dst: dst.write_bytes(b'correct')
            for _ in range(2):
                self.assertEqual(list(setup.graphics_packages(cache)), [cache / 'renderer.deb'])
            self.assertEqual(download.call_count, 2)

    def test_graphics_environment_is_local_to_the_808_command(self):
        original = dict(os.environ)
        command = ['python3', 'sydb.py']
        with patch.object(mesa_runtime, 'install') as prepare:
            result = mesa_runtime.start_command(command)
        prepare.assert_called_once_with()
        self.assertEqual(result[0], 'env')
        self.assertEqual(result[-2:], command)
        self.assertTrue(result[1].startswith('LD_LIBRARY_PATH='))
        self.assertTrue(result[2].startswith('LIBGL_DRIVERS_PATH='))
        self.assertEqual(dict(os.environ), original)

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
