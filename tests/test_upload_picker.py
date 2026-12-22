"""Use real Qt file views on a temporary folder. No card or phone is needed."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QListView, QToolButton

from studio.upload_picker import UploadPicker


class TestUploadPicker(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.folder = self.root / 'Album one'
        self.folder.mkdir()
        (self.folder / 'nested.mp3').touch()
        (self.root / 'Other folder').mkdir()
        self.file = self.root / 'First song.mp3'
        self.file.touch()
        (self.root / 'no extension').touch()
        self.dialog = UploadPicker(None)
        self.addCleanup(self.close_dialog)
        self.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.dialog.setDirectory(str(self.root))
        self.dialog.show()
        self.view = self.dialog.tree
        self.wait_for_folder(self.root)

    def close_dialog(self):
        self.dialog.close()
        self.dialog.deleteLater()
        self.app.sendPostedEvents(self.dialog, QEvent.DeferredDelete)

    def wait_for_folder(self, folder):
        expected = {p.name for p in folder.iterdir()}
        end = monotonic() + 5
        while True:
            QTest.qWait(10)
            parent = self.view.rootIndex()
            model = self.view.model()
            self.rows = {i.data(): i for n in range(model.rowCount(parent))
                         if (i := model.index(n, 0, parent)).isValid()}
            if self.rows.keys() == expected or monotonic() >= end:
                self.assertEqual(self.rows.keys(), expected)
                self.assertEqual(Path(self.dialog.directory().absolutePath()), folder)
                return

    def click(self, path, modifier=Qt.NoModifier):
        index = self.rows[path.name]
        self.view.scrollTo(index)
        point = self.view.visualRect(index).center()
        QTest.mouseClick(self.view.viewport(), Qt.LeftButton, modifier, point)
        return point

    def upload(self, *expected):
        self.assertTrue(self.dialog.upload.isVisible())
        self.assertTrue(self.dialog.upload.isEnabled())
        self.assertEqual(self.dialog.upload.text(), 'Upload')
        QTest.mouseClick(self.dialog.upload, Qt.LeftButton)
        self.assertEqual(self.dialog.result(), QDialog.Accepted)
        self.assertCountEqual(self.dialog.paths, expected)

    def test_ctrl_click_combines_files_and_folders(self):
        self.click(self.file)
        self.click(self.folder, Qt.ControlModifier)
        self.click(self.root / 'no extension', Qt.ControlModifier)
        self.assertIn('3 items', self.dialog.summary.text())
        self.upload(self.file, self.folder, self.root / 'no extension')

    def test_shift_range_selects_all_rows(self):
        ordered = list(self.rows)
        self.click(self.root / ordered[0])
        self.click(self.root / ordered[-1], Qt.ShiftModifier)
        self.upload(*self.root.iterdir())

    def test_list_mode_uploads_two_directories(self):
        self.dialog.setViewMode(QFileDialog.List)
        self.view = self.dialog.findChild(QListView, 'listView')
        self.wait_for_folder(self.root)
        self.click(self.folder)
        self.click(self.root / 'Other folder', Qt.ControlModifier)
        self.upload(self.folder, self.root / 'Other folder')

    def test_upload_submits_a_single_folder(self):
        self.click(self.folder)
        self.upload(self.folder)

    def test_double_click_enters_folder_and_parent_goes_back(self):
        point = self.click(self.folder)
        QTest.mouseDClick(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, point)
        self.wait_for_folder(self.folder)
        self.assertTrue(self.dialog.isVisible())
        self.assertEqual(self.dialog.paths, [])
        self.assertFalse(self.dialog.upload.isEnabled())
        self.dialog.findChild(QToolButton, 'toParentButton').click()
        self.wait_for_folder(self.root)
        self.click(self.file)
        self.upload(self.file)

    def test_enter_in_address_bar_navigates_without_uploading_old_selection(self):
        self.click(self.file)
        self.dialog.focus_location()
        self.dialog.location.setEditText(str(self.root / 'missing'))
        QTest.keyClick(self.dialog.location.lineEdit(), Qt.Key_Return)
        self.assertTrue(self.dialog.isVisible())
        self.assertFalse(self.dialog.upload.isEnabled())
        self.assertFalse(self.dialog.paths)
        self.dialog.location.setEditText(str(self.folder))
        QTest.keyClick(self.dialog.location.lineEdit(), Qt.Key_Return)
        self.wait_for_folder(self.folder)
        self.click(self.folder / 'nested.mp3')
        self.upload(self.folder / 'nested.mp3')

    def test_deselect_and_cancel_leave_paths_empty(self):
        self.click(self.file)
        self.click(self.file, Qt.ControlModifier)
        self.assertFalse(self.dialog.upload.isEnabled())
        self.dialog.accept()
        self.assertTrue(self.dialog.isVisible())
        self.click(self.folder)
        self.dialog.reject()
        self.assertEqual(self.dialog.result(), QDialog.Rejected)
        self.assertEqual(self.dialog.paths, [])
