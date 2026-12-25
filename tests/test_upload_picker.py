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
        self.folder = self.root / "Album one"
        self.folder.mkdir()
        (self.folder / "nested.mp3").touch()
        (self.root / "Other folder").mkdir()
        self.file = self.root / "First song.mp3"
        self.file.touch()
        (self.root / "no extension").touch()
        self.dialog = UploadPicker(None)
        self.addCleanup(self.closeDialog)
        self.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.dialog.setDirectory(str(self.root))
        self.dialog.show()
        self.view = self.dialog.tree
        self.waitForFolder(self.root)

    def closeDialog(self):
        self.dialog.close()
        self.dialog.deleteLater()
        self.app.sendPostedEvents(self.dialog, QEvent.DeferredDelete)

    def waitForFolder(self, folder):
        expected = {folderEntry.name for folderEntry in folder.iterdir()}
        end = monotonic() + 5
        while True:
            QTest.qWait(10)
            parent = self.view.rootIndex()
            model = self.view.model()
            candidateIndexes = (
                model.index(rowNumber, 0, parent) for rowNumber in range(model.rowCount(parent))
            )
            self.rows = {
                modelIndex.data(): modelIndex
                for modelIndex in candidateIndexes
                if modelIndex.isValid()
            }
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
        self.assertEqual(self.dialog.upload.text(), "Upload")
        QTest.mouseClick(self.dialog.upload, Qt.LeftButton)
        self.assertEqual(self.dialog.result(), QDialog.Accepted)
        self.assertCountEqual(self.dialog.paths, expected)

    def testCtrlClickCombinesFilesAndFolders(self):
        self.click(self.file)
        self.click(self.folder, Qt.ControlModifier)
        self.click(self.root / "no extension", Qt.ControlModifier)
        self.assertIn("3 items", self.dialog.summary.text())
        self.upload(self.file, self.folder, self.root / "no extension")

    def testShiftRangeSelectsAllRows(self):
        ordered = list(self.rows)
        self.click(self.root / ordered[0])
        self.click(self.root / ordered[-1], Qt.ShiftModifier)
        self.upload(*self.root.iterdir())

    def testListModeUploadsTwoDirectories(self):
        self.dialog.setViewMode(QFileDialog.List)
        self.view = self.dialog.findChild(QListView, "listView")
        self.waitForFolder(self.root)
        self.click(self.folder)
        self.click(self.root / "Other folder", Qt.ControlModifier)
        self.upload(self.folder, self.root / "Other folder")

    def testUploadSubmitsASingleFolder(self):
        self.click(self.folder)
        self.upload(self.folder)

    def testDoubleClickEntersFolderAndParentGoesBack(self):
        point = self.click(self.folder)
        QTest.mouseDClick(self.view.viewport(), Qt.LeftButton, Qt.NoModifier, point)
        self.waitForFolder(self.folder)
        self.assertTrue(self.dialog.isVisible())
        self.assertEqual(self.dialog.paths, [])
        self.assertFalse(self.dialog.upload.isEnabled())
        self.dialog.findChild(QToolButton, "toParentButton").click()
        self.waitForFolder(self.root)
        self.click(self.file)
        self.upload(self.file)

    def testEnterInAddressBarNavigatesWithoutUploadingOldSelection(self):
        self.click(self.file)
        self.dialog.focusLocation()
        self.dialog.location.setEditText(str(self.root / "missing"))
        QTest.keyClick(self.dialog.location.lineEdit(), Qt.Key_Return)
        self.assertTrue(self.dialog.isVisible())
        self.assertFalse(self.dialog.upload.isEnabled())
        self.assertFalse(self.dialog.paths)
        self.dialog.location.setEditText(str(self.folder))
        QTest.keyClick(self.dialog.location.lineEdit(), Qt.Key_Return)
        self.waitForFolder(self.folder)
        self.click(self.folder / "nested.mp3")
        self.upload(self.folder / "nested.mp3")

    def testDeselectAndCancelLeavePathsEmpty(self):
        self.click(self.file)
        self.click(self.file, Qt.ControlModifier)
        self.assertFalse(self.dialog.upload.isEnabled())
        self.dialog.accept()
        self.assertTrue(self.dialog.isVisible())
        self.click(self.folder)
        self.dialog.reject()
        self.assertEqual(self.dialog.result(), QDialog.Rejected)
        self.assertEqual(self.dialog.paths, [])
