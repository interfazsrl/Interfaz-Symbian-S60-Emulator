from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, Mock

from PySide6.QtCore import Qt, QUrl, QMimeData, QPoint, QPointF
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QSignalSpy, QTest
from studio.card_browser import CardBrowser
from studio.card_transfer import batch, download, host_name, _read_folder
from studio.devices import PHONES


class CardTransferTests(TestCase):
    def test_listing_uses_one_command_and_never_puts_names_in_shell(self):
        ssh, stdin, out, err = Mock(), Mock(), Mock(), Mock()
        ssh.exec_command.return_value = stdin, out, err
        out.channel.recv_exit_status.return_value = 0
        out.read.return_value = b'{"entries": [], "free": 100}'
        runner = Mock(engine='nokia6600', instance='stest6600', storage=(0, 1024))
        parts = ["Phone's files", 'Music $(live)', '日本語']
        self.assertEqual(_read_folder(ssh, runner, parts), {'entries': [], 'free': 100})
        ssh.exec_command.assert_called_once()
        ssh.open_sftp.assert_not_called()
        for part in parts:
            self.assertNotIn(part, ssh.exec_command.call_args.args[0])
        size, data = stdin.write.call_args.args[0].split(b'\n', 1)
        with ZipFile(BytesIO(data[:int(size)])) as package:
            self.assertEqual(set(package.namelist()), {'__main__.py', 'studio_card.py',
                             'studio_storage.py', 'studio_files.py'})
        self.assertEqual(json.loads(data[int(size):]), parts)
        stdin.channel.shutdown_write.assert_called_once()

    def test_listing_propagates_the_card_error(self):
        ssh, stdin, out, err = Mock(), Mock(), Mock(), Mock()
        ssh.exec_command.return_value = stdin, out, err
        out.channel.recv_exit_status.return_value = 1
        err.read.return_value = b'Traceback...\nRuntimeError: Stop the phone first.\n'
        runner = Mock(engine='nokia6600', instance='stest6600', storage=(0, 64))
        with self.assertRaisesRegex(RuntimeError, '^Stop the phone first'):
            _read_folder(ssh, runner, [])

    def test_batch_structure_and_arbitrary_file_types(self):
        with TemporaryDirectory() as d:
            root = Path(d) / 'Games'
            (root / 'empty').mkdir(parents=True)
            data = root / 'Data [1]'
            data.mkdir()
            binary = data / 'setup.other'
            binary.write_bytes(bytes(range(256)))
            rows, files = batch('upload', [root])
            self.assertIn({'path': ['Games','empty']}, rows)
            self.assertIn({'path': ['Games', 'Data [1]', 'setup.other'], 'id':'00000000'}, rows)
            self.assertEqual(list(files.values()), [binary])
            self.assertEqual(batch('mkdir',['Folder']), ([{'path':['Folder']}],{}))

    def test_cannot_write_outside_download_folder_or_overwrite(self):
        for name in ['NUL', '../file', r'..\file', 'C:test', 'Example.', 'x:y', '']:
            with self.subTest(name=name), self.assertRaises(ValueError):
                host_name(name)
        with TemporaryDirectory() as d:
            out = Path(d) / 'Test.zip'
            files = {'00000000':out.name}
            sftp = Mock()
            sftp.get.side_effect = lambda _, name: Path(name).write_bytes(b'copy')
            download(sftp, d, 'job', files)
            self.assertEqual(out.read_bytes(), b'copy')
            with self.assertRaises(FileExistsError):
                download(sftp, d, 'job', files)
            sftp.get.assert_called_once()


class CardLoadingTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # Exercise the actual first-open timer and job signals without starting a worker.
        self.enterContext(patch('studio.card_browser.CardJob.start'))
        self.enterContext(patch('studio.card_browser.storage_mb', return_value=(0, 1024)))
        self.warning = self.enterContext(patch('studio.card_browser.QMessageBox.warning'))
        self.interrupt = self.enterContext(patch('studio.card_browser.CardJob.requestInterruption'))
        self.dialog = CardBrowser(None, next(p for p in PHONES if p.code == 'NHL-10'))
        self.addCleanup(self.dialog.deleteLater)
        self.addCleanup(self.dialog.hide)
        self.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.dialog.show()
        self.app.processEvents()
        self.assertEqual(self.dialog.job.operation, 'list')
        self.ring = self.dialog.files.loader
        self.assertTrue(self.ring.isVisible())
        self.assertTrue(self.ring.timer.isActive())

    def finish(self, error=''):
        job = self.dialog.job
        job.error = error
        if not error:
            job.result = [{'name': 'Music', 'size': None, 'dir': True}]
        job.finished.emit()
        self.assertIsNone(self.dialog.job)
        self.assertTrue(self.ring.isHidden())
        self.assertFalse(self.ring.timer.isActive())

    def test_ring_animates_and_stays_centered_until_first_listing(self):
        d = self.dialog
        self.assertFalse(d.upload.isEnabled())
        before = self.ring.angle
        self.assertTrue(QSignalSpy(self.ring.timer.timeout).wait(1000))
        self.assertNotEqual(self.ring.angle, before)
        for width, height in ((640, 409), (911, 618)):
            d.resize(width, height)
            self.app.processEvents()
            self.assertEqual(self.ring.geometry().center(), d.files.viewport().rect().center())
        self.finish()
        self.assertEqual(d.files.topLevelItem(0).text(0), 'Music')
        self.assertTrue(d.upload.isEnabled())

    def test_failed_listing_stops_animation_and_allows_retry(self):
        self.finish('Read failed')
        self.warning.assert_called_once_with(self.dialog, 'Memory card', 'Read failed')
        self.dialog.refresh.click()
        self.assertTrue(self.ring.timer.isActive())
        self.finish()

    def test_close_cancels_listing_and_waits_for_worker_without_error_dialog(self):
        d = self.dialog
        self.assertTrue(d.close_button.isEnabled())
        d.close_button.click()
        self.interrupt.assert_called_once()
        self.assertTrue(d.isVisible())
        self.finish('Interrupted')
        self.warning.assert_not_called()
        self.assertFalse(d.isVisible())

    def test_writes_cannot_be_interrupted_by_closing(self):
        d = self.dialog
        self.finish()
        d.start('mkdir', ['Pictures'])
        self.assertFalse(self.ring.isVisible())
        self.assertFalse(self.ring.timer.isActive())
        self.assertFalse(d.close_button.isEnabled())
        d.close()
        d.reject()
        self.interrupt.assert_not_called()
        self.assertTrue(d.isVisible())
        self.finish()
        self.assertTrue(d.isVisible())
        self.assertTrue(d.close_button.isEnabled())


class CardViewTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.enterContext(patch('studio.card_browser.QTimer.singleShot'))
        self.dialog = CardBrowser(None, next(p for p in PHONES if p.code == 'NEM-4'))
        self.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.dialog.resize(615, 385)
        self.dialog.show()
        self.addCleanup(self.dialog.close)
        self.dialog.job = Mock(error='', drive='E', parts=[], operation='list', stats={}, purpose='', result=[
            {'name':'Folder', 'size':None, 'dir':True},
            {'name':'hello.n-gage', 'size':2300, 'dir':False}])
        self.dialog.finished_job()
        self.app.processEvents()

    def test_folder_navigation_and_download(self):
        d = self.dialog
        self.assertEqual(d.address.text(), 'E:\\')
        self.assertFalse(d.up.isEnabled())
        self.assertIn('KB', d.files.topLevelItem(1).text(2))
        d.files.setCurrentItem(d.files.topLevelItem(0))
        self.assertTrue(d.download.isEnabled())
        with patch.object(d, 'start') as start:
            d.open_item(d.files.topLevelItem(0),0)
            start.assert_called_once_with('list', parts=['Folder'])
        d.files.setCurrentItem(d.files.topLevelItem(1))
        self.assertTrue(d.download.isEnabled())
        with patch.object(d, 'start') as start, patch('studio.card_browser.QFileDialog.getExistingDirectory',return_value='target'):
            d.download.click()
            start.assert_called_once_with('export',['hello.n-gage'],'target')

    def test_drop_upload_always_copies(self):
        d = self.dialog
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile('C:/test.jar')])
        enter = QDragEnterEvent(QPoint(2,2), Qt.CopyAction | Qt.MoveAction, data, Qt.LeftButton, Qt.ShiftModifier)
        d.dragEnterEvent(enter)
        self.assertTrue(enter.isAccepted())
        event = QDropEvent(QPointF(2,2), Qt.CopyAction | Qt.MoveAction, data, Qt.LeftButton, Qt.ShiftModifier)
        with patch.object(d, 'start') as start:
            d.dropEvent(event)
            start.assert_called_once_with('upload',['C:/test.jar'])
            self.assertEqual(event.dropAction(),Qt.CopyAction)

    def test_column_header_sorting_and_numeric_sizes(self):
        d = self.dialog
        d.job = Mock(error='', drive='E', parts=[], operation='list', stats={}, purpose='', result=[
            {'name':'Folder', 'size':None, 'dir':True},
            {'name':'A.zip', 'size':2200, 'dir':False,'modified':'2021-08-29 17:32'},
            {'name':'Z.bin', 'size':80, 'dir':False,'modified':'2018-02-28 07:00'}])
        d.finished_job()
        tree = d.files
        header = tree.header()
        self.assertEqual(tree.headerItem().text(3), 'Date modified')
        for col, first in [(1,'Z.bin'), (2,'Z.bin'), (3,'Z.bin'), (0,'A.zip')]:
            pos = QPoint(header.sectionViewportPosition(col)+12, header.height()//2)
            for _ in range(2):
                QTest.mouseClick(header.viewport(), Qt.LeftButton,pos=pos)
                self.app.processEvents()
                self.assertEqual(tree.sortColumn(),col)
                self.assertEqual(tree.topLevelItem(0).text(0),'Folder')
                order = header.sortIndicatorOrder()
                self.assertEqual(tree.topLevelItem(1 if order==Qt.AscendingOrder else 2).text(0),first)

    def test_keyboard_menu_without_accessing_windows_clipboard(self):
        d = self.dialog
        d.files.setCurrentItem(d.files.topLevelItem(1))
        with patch.object(d,'export_selection') as export:
            QTest.keyClick(d.files, Qt.Key_C, Qt.ControlModifier)
            export.assert_called_once_with('copy')
        with patch.object(d,'start') as start, patch.object(d,'clipboard_paths',return_value=['C:/A','C:/b.bin']):
            QTest.keyClick(d.files, Qt.Key_V, Qt.ControlModifier)
            start.assert_called_once_with('upload',['C:/A','C:/b.bin'])
        with patch.object(d,'start') as start, patch('studio.card_browser.QInputDialog.getText',return_value=('New.bin',True)):
            QTest.keyClick(d.files, Qt.Key_F2)
            start.assert_called_once_with('rename',[('hello.n-gage','New.bin')])
        with patch.object(d,'start') as start, patch('studio.card_browser.QMessageBox.exec',return_value=0):
            QTest.keyClick(d.files, Qt.Key_Delete)
            start.assert_not_called()
        d.cut=(['Games'], ['Other'])
        with patch.object(d,'start') as start:
            QTest.keyClick(d.files, Qt.Key_V, Qt.ControlModifier)
            start.assert_called_once_with('move',[('Other',[])],parts=['Games'])

    def test_exports_to_explorer_are_local_file_urls_copy_only(self):
        d = self.dialog
        with TemporaryDirectory() as tmp:
            target = Path(tmp)/'Album'
            target.mkdir()
            inside = target/'x.dat'
            inside.write_bytes(b'copy')
            job = Mock(purpose='copy', destination=tmp, paths=['Album'])
            with patch('studio.card_browser.QApplication.clipboard') as clipboard:
                d.deliver(job)
                mime = clipboard.return_value.setMimeData.call_args.args[0]
                self.assertEqual([Path(url.toLocalFile()) for url in mime.urls()], [target])
            job.purpose='drag'
            with patch('studio.card_browser.QApplication.mouseButtons',return_value=Qt.LeftButton), \
                 patch('studio.card_browser.QDrag') as drag:
                d.deliver(job)
                dragged = drag.return_value.setMimeData.call_args.args[0]
                self.assertEqual([Path(url.toLocalFile()) for url in dragged.urls()], [target])
                drag.return_value.exec.assert_called_once_with(Qt.CopyAction,Qt.CopyAction)
