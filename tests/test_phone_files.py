"""Synthetic phone file server, FAT access and Qt coverage. No phone or VM required."""
import base64
import codecs
from contextlib import chdir
import hashlib
from io import BytesIO
import json
from pathlib import Path
import subprocess
import struct
import sys
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

from studio import devices
from studio.card_transfer import _LIST_BOOTSTRAP
from studio.phone_files import PhoneExplorer, TextEditor, _bundle, decode_text, invoke
import studio_phone_files as files


class PhoneOperations(TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.temp/'00000000'
        self.source.write_bytes(b'new')
        self.device = files.LiveFiles(Mock(), 'C')
        self.rows = {'sample.txt': dict(name='sample.txt', dir=False, size=3, modified=None)}
        self.device.ls = Mock(return_value=self.rows)
        self.device.execute = Mock()
        self.device.prepare_helper = Mock()
        self.upload = dict(op='upload', drive='C', parts=[], records=[dict(path=['sample.txt'], id='00000000')],
                           conflict='ask')
        self.save = dict(self.upload, op='save', expected=hashlib.sha256(b'old').hexdigest())

    def test_validate_write_scope(self):
        files.validate(self.save, self.temp)
        for request in (dict(self.upload, drive='Z'), dict(self.upload, parts=['..']),
                        dict(self.upload, parts=['Sys', 'bin']), dict(self.upload, parts=['a/b']),
                        dict(self.upload, op='rename', records=[dict(path=['one'], new='private')]),
                        dict(self.upload, op='move', records=[dict(path=['one'], destination=['Resource'])]),
                        dict(self.save, expected=''), dict(self.save, records=[dict(path=['x'], id='../test')])):
            with self.subTest(request=request), self.assertRaises(ValueError):
                files.validate(request, self.temp)
        files.validate(dict(self.upload, drive='Z', op='export'), self.temp)
        with self.assertRaises(ValueError):
            files.remote('C', ['\u0100'])

    def test_live_upload_conflict_skip_and_stale_confirmation(self):
        result = self.device.manage(self.upload, self.temp)
        self.assertEqual(result['conflicts'], [['sample.txt']])
        skip = dict(self.upload, conflict='skip', version=result['version'])
        self.assertEqual(self.device.manage(skip, self.temp)['skipped'], 1)
        self.device.ls.return_value = {}
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.device.manage(dict(skip, conflict='replace'), self.temp)
        self.device.execute.assert_not_called()

    def test_live_save_verifies_before_replace_and_cleans_up(self):
        with patch.object(files, 'request', return_value={'size': 3}) as request:
            self.device.read = Mock(return_value=b'old')
            self.device.manage(self.save, self.temp)
            self.device.execute.assert_called_once_with('R', request.call_args.kwargs['remote'], r'C:\sample.txt')
            self.device.execute.reset_mock()
            self.device.read.return_value = b'app changed the original'
            with patch.object(files, 'agent') as agent, self.assertRaisesRegex(ValueError, 'changed'):
                self.device.manage(self.save, self.temp)
            self.device.execute.assert_not_called()
            agent.assert_called_once_with(self.device.client, 'rm', [request.call_args.kwargs['remote']], timeout=5)

    def test_live_rename_uses_native_process_and_waits_for_exit(self):
        device = files.LiveFiles(Mock(), 'E')
        device.helper = 'helper'
        with patch.object(files, 'agent', return_value=dict(pid=21)) as agent, \
                patch.object(files, 'request', side_effect=[dict(last=1), dict(last=2, events=[dict(pid=21, reason=0)])]):
            device.execute('N', 'E:\\a folder\\100%.txt', 'E:\\a folder\\b.txt')
            agent.assert_called_once_with(device.client, 'run', ['helper'], raw=r'NE:\a folder\100%25.txt|E:\a folder\b.txt')

    def test_live_export_uses_opaque_ids_and_copies_subfolders(self):
        self.device.ls.side_effect = [{'photos': dict(name='Photos', dir=True)}, self.rows]
        def get(client, command, timeout, remote, local):
            self.assertEqual((command, remote), ('get', r'C:\Photos\sample.txt'))
            Path(local).write_bytes(b'abc')
        with patch.object(files, 'request', side_effect=get):
            result = self.device.export((), [dict(path=['Photos'])], self.temp)
        self.assertEqual(result, [dict(path=['Photos']), dict(path=['Photos', 'sample.txt'], id='00000002')])

    def test_no_live_fallback_to_fat(self):
        request = dict(engine='model', instance='sdemo', op='list', parts=[], records=[], drive='C', live=True)
        side = self.temp/'build/instances/sdemo'
        side.mkdir(parents=True)
        (side/'instance.toml').touch()
        instance, sydb = Mock(), Mock()
        instance.device_id.return_value = 'model'
        instance.read.return_value = {'_dir': str(side)}
        sydb.Client.return_value.call.return_value = dict(ok=True, agent=False, power='on')
        with patch.dict(sys.modules, sydb=sydb, instance=instance), patch.object(Path, 'cwd', return_value=self.temp), \
                patch.object(sys, 'path', sys.path.copy()), patch.dict('os.environ', {}), patch.object(files, 'offline') as offline:
            with self.assertRaisesRegex(ValueError, 'starting'):
                files.dispatch(request)
            with self.assertRaisesRegex(ValueError, 'stopped'):
                files.dispatch(dict(request, live=False))
            offline.assert_not_called()

    def test_offline_edit_uses_version_and_fat_transaction(self):
        (self.temp/'00000001').write_bytes(b'old')
        image = self.temp/'nvmemory.img'
        image.touch()
        with patch('studio_files._listing', return_value=(self.rows, {}, None)), \
                patch('studio_card_ops.manage', return_value={}) as manage:
            files.offline(image, self.save, self.temp)
            payload = manage.call_args.args[1]
            self.assertEqual((payload['op'], payload['conflict']), ('upload', 'replace'))
            self.assertIn('version', payload)
            (self.temp/'00000001').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'changed'):
                files.offline(image, self.save, self.temp)
            self.assertEqual(manage.call_args.args[1]['op'], 'download')

    def test_bundle_and_untrusted_filename_stay_out_of_shell(self):
        ssh, stdin, out = Mock(), Mock(), Mock()
        ssh.exec_command.return_value = stdin, out, Mock()
        out.read.return_value = b'{"entries":[]}'
        out.channel.recv_exit_status.return_value = 0
        filename = 'File $(test).txt'
        self.assertEqual(invoke(ssh, {'parts': [filename]}), dict(entries=[]))
        self.assertNotIn(filename, ssh.exec_command.call_args.args[0])
        size, stream = stdin.write.call_args.args[0].split(b'\n', 1)
        with ZipFile(BytesIO(stream[:int(size)])) as package:
            self.assertIn('studio_probe.py', package.namelist())
            self.assertIn('__main__.py', package.namelist())
        self.assertEqual(json.loads(stream[int(size):]), {'parts': [filename]})

    def test_zip_entrypoint_uses_selected_instance_without_real_engine(self):
        helpers = self.temp/'tools/sydb'
        helpers.mkdir(parents=True)
        side = self.temp/'build/instances/sdemo'
        side.mkdir(parents=True)
        (side/'instance.toml').touch()
        (helpers.parent/'instance.py').write_text("""
def read(name): return dict(_dir='build/instances/' + name)
def device_id(inst): return 'model'
""", encoding='ascii')
        (helpers/'sydb.py').write_text("""
import sys
assert sys.argv[1:] == ['--instance', 'sdemo']
class Client:
    def __init__(self, path): assert path.endswith('sdemo')
    def call(self, data, timeout):
        if data['op'] == 'status': return dict(ok=True, agent=True, power='on')
        assert data['cmd']=='ls' and data['args'] == ['C:'+chr(92)]
        return dict(ok=True, items=[dict(name='Apps', type='dir')])
""", encoding='ascii')
        request = dict(engine='model', instance='sdemo', op='list', parts=[], records=[], drive='C', live=True)
        bundle = _bundle()
        raw = str(len(bundle)).encode() + b'\n' + bundle + json.dumps(request).encode() + b'\n'
        # Windows locks a NamedTemporaryFile until it closes. Allow reopening
        # within the context as in the actual Linux appliance.
        bootstrap = _LIST_BOOTSTRAP
        if sys.platform == 'win32':
            bootstrap = bootstrap.replace('NamedTemporaryFile(', "NamedTemporaryFile(delete=False, dir='.', ")
        result = subprocess.run([sys.executable, '-I', '-B', '-c', bootstrap],
                                input=raw, capture_output=True, cwd=self.temp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['entries'][0]['name'], 'Apps')

    def test_on_demand_build_uses_current_source_and_is_cached(self):
        from tools.package_windows import include
        root = devices.ROOT
        for name in ('studio/phone_files.py', 'studio_phone_files.py', 'guest/file_ops.cpp', 'guest/build.sh'):
            self.assertTrue(include(Path(name)))
        source = self.temp/'studio-guest'
        source.mkdir()
        for script in ('file_ops.cpp', 'build.sh'):
            (source/script).write_bytes((root/'guest'/script).read_bytes())
        self.assertIn('ifzfiles "$HERE/file_ops.cpp" 0xe0a70226', (source/'build.sh').read_text())
        out = self.temp/'build/n95apps/ifzfiles.exe'
        out.parent.mkdir(parents=True)
        def fake_build(command, **kwargs):
            self.assertEqual(command[-3:], ['bash', 'studio-guest/build.sh', 'fileops'])
            binary = bytearray(256)
            binary[16:20] = b'EPOC'
            for offset in (8, 0x80):
                struct.pack_into('<I', binary, offset, 0xe0a70226)
            out.write_bytes(binary)
        with chdir(self.temp), patch('studio_probe.subprocess.run', side_effect=fake_build) as run, \
                patch('studio_probe._deploy') as deploy:
            for _ in range(2):
                files.LiveFiles(Mock(), 'C').prepare_helper()
            self.assertEqual(run.call_count, 1)
            self.assertEqual(deploy.call_count, 2)
            (source/'file_ops.cpp').write_text('updated')
            files.LiveFiles(Mock(), 'C').prepare_helper()
            self.assertEqual(run.call_count, 2)


class PhoneView(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.enterContext(patch('studio.card_browser.QTimer.singleShot'))
        self.enterContext(patch('studio.card_browser.CardJob.start'))
        self.enterContext(patch.object(devices, 'DATA', Path(self.enterContext(tempfile.TemporaryDirectory()))))
        self.phone = next(item for item in devices.PHONES if item.code == 'RM-807')

    def dialog(self, worker=None):
        dialog = PhoneExplorer(None, self.phone, worker)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        return dialog

    def finish(self, dialog, drives='CDEYZ', error=''):
        job = dialog.job
        job.error = error
        if not job.drive:
            job.stats = dict(drives=list(drives))
            job.result = []
        else:
            job.result = [dict(name='sample.txt', dir=False, size=2)]
        job.finished.emit()
        self.app.processEvents()

    def test_drive_overview_and_read_only_controls(self):
        d = self.dialog(Mock(engine='phone', instance='sdemo', storage=(0, 0)))
        d.start('list')
        self.assertEqual(d.job.session['drive'], '')
        self.assertTrue(d.files.loader.isVisible())
        self.finish(d, 'ZYEDC')
        self.assertEqual(d.address.text(), 'Drives')
        self.assertEqual([d.files.topLevelItem(i).text(0)[:2] for i in range(5)],
                         ['C:', 'D:', 'E:', 'Y:', 'Z:'])
        self.assertFalse(d.files.isSortingEnabled())
        self.assertFalse(d.up.isEnabled())
        for i, letter in enumerate('CDEYZ'):
            d.files.setCurrentItem(d.files.topLevelItem(i))
            self.assertFalse(d.download.isEnabled())
            self.assertFalse(d.can_change())
            self.assertFalse(d.upload.isEnabled())
            if i == 0:
                QTest.keyClick(d.files, Qt.Key_Return)
            else:
                d.open_button.click()
            self.assertEqual(d.job.session['drive'], letter)
            self.finish(d)
            self.assertEqual(d.address.text(), letter + ':\\')
            self.assertTrue(d.files.isSortingEnabled())
            d.files.setCurrentItem(d.files.topLevelItem(0))
            self.assertTrue(d.download.isEnabled())
            self.assertEqual(d.edit_button.isEnabled(), letter in 'CDE')
            self.assertEqual(d.upload.isEnabled(), letter in 'CDE')
            self.assertEqual(d.can_change(), letter in 'CDE')
            d.up.click()
            self.finish(d)
            self.assertEqual(d.address.text(), 'Drives')

    def test_offline_has_no_rom_drive(self):
        d = self.dialog()
        d.start('list')
        self.finish(d, 'CE')
        self.assertEqual(d.drives, ['C', 'E'])
        d.address.setText('z:/Games')
        d.go_to_path()
        self.assertIsNone(d.job)
        d.address.setText('e:/Games')
        d.go_to_path()
        self.assertEqual((d.job.drive, d.job.parts), ('E', ['Games']))
        self.finish(d)
        self.assertEqual(d.address.text(), r'E:\Games')
        d.address.setText('C:/')
        d.go_to_path()
        self.finish(d)
        d.back.click()
        self.finish(d)
        self.assertEqual(d.address.text(), r'E:\Games')
        d.forward.click()
        self.finish(d)
        self.assertEqual(d.address.text(), 'C:\\')
        d.home.click()
        self.finish(d, 'C')
        self.assertEqual(d.drives, ['C'])
        self.assertEqual(d.files.topLevelItemCount(), 1)

    def test_failed_open_leaves_drive_list_usable(self):
        d = self.dialog()
        d.start('list')
        self.finish(d, 'CE')
        d.open_item(d.files.topLevelItem(0), 0)
        with patch('studio.card_browser.QMessageBox.warning'):
            self.finish(d, error='Drive not ready.')
        self.assertEqual(d.address.text(), 'Drives')
        self.assertFalse(d.back.isEnabled())
        self.assertFalse(d.mkdir.isEnabled())
        d.open_item(d.files.topLevelItem(1), 0)
        self.finish(d)
        self.assertEqual(d.address.text(), 'E:\\')

    def test_legacy_preserves_card_transport(self):
        from studio.card_transfer import CardJob
        self.phone = next(p for p in devices.PHONES if p.code == 'NHL-10')
        d = self.dialog()
        d.start('list')
        with patch('studio.phone_files.connect') as connect:
            d.job.run()
            connect.assert_not_called()
        d.job.finished.emit()
        self.assertEqual(d.drives, ['E'])
        d.open_item(d.files.topLevelItem(0), 0)
        self.assertIs(type(d.job), CardJob)
        self.finish(d)
        self.assertEqual(d.address.text(), 'E:\\')
        self.assertTrue(d.upload.isEnabled())
        self.assertFalse(d.edit_button.isVisible())

    def test_text_formats_and_binary_rejection(self):
        with self.assertRaises(ValueError):
            decode_text(b'\0ABC')
        for bom, enc in ((codecs.BOM_UTF16_LE, 'utf-16-le'), (codecs.BOM_UTF16_BE, 'utf-16-be'),
                         (codecs.BOM_UTF8, 'utf-8'), (b'', 'utf-8')):
            source = bom + 'old\r\n'.encode(enc)
            editor = TextEditor(None, 'phone.txt', source, decode_text(source))
            editor.editor.setPlainText('new\n')
            editor.save()
            self.assertEqual(editor.content, bom + 'new\r\n'.encode(enc))
            editor.deleteLater()
