from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, Mock

from PySide6.QtCore import Qt, QUrl, QMimeData, QPoint, QPointF
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from studio.card_browser import CardBrowser
from studio.card_transfer import batch, download, host_name
from studio.devices import PHONES


class CardTransferTests(TestCase):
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
        self.dialog.job = Mock(error='', parts=[], operation='list', stats={}, purpose='', result=[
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
        d.job = Mock(error='', parts=[], operation='list', stats={}, purpose='', result=[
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
