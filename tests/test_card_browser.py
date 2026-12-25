import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from studio.card_browser import CardBrowser
from studio.card_transfer import _readFolder, batch, download, hostName
from studio.devices import PHONES


class CardTransferTests(TestCase):
    def testListingUsesOneCommandAndNeverPutsNamesInShell(self):
        ssh, stdin, out, errorDetail = Mock(), Mock(), Mock(), Mock()
        ssh.exec_command.return_value = stdin, out, errorDetail
        out.channel.recv_exit_status.return_value = 0
        out.read.return_value = b'{"entries": [], "free": 100}'
        runner = Mock(engine="nokia6600", instance="stest6600", storage=(0, 1024))
        parts = ["Phone's files", "Music $(live)", "日本語"]
        self.assertEqual(_readFolder(ssh, runner, parts), {"entries": [], "free": 100})
        ssh.exec_command.assert_called_once()
        ssh.open_sftp.assert_not_called()
        for part in parts:
            self.assertNotIn(part, ssh.exec_command.call_args.args[0])
        size, data = stdin.write.call_args.args[0].split(b"\n", 1)
        with ZipFile(BytesIO(data[: int(size)])) as package:
            self.assertEqual(
                set(package.namelist()),
                {"__main__.py", "studio_card.py", "studio_storage.py", "studio_files.py"},
            )
        self.assertEqual(json.loads(data[int(size) :]), parts)
        stdin.channel.shutdown_write.assert_called_once()

    def testListingPropagatesTheCardError(self):
        ssh, stdin, out, errorDetail = Mock(), Mock(), Mock(), Mock()
        ssh.exec_command.return_value = stdin, out, errorDetail
        out.channel.recv_exit_status.return_value = 1
        errorDetail.read.return_value = b"Traceback...\nRuntimeError: Stop the phone first.\n"
        runner = Mock(engine="nokia6600", instance="stest6600", storage=(0, 64))
        with self.assertRaisesRegex(RuntimeError, "^Stop the phone first"):
            _readFolder(ssh, runner, [])

    def testBatchStructureAndArbitraryFileTypes(self):
        with TemporaryDirectory() as temporaryFolder:
            root = Path(temporaryFolder) / "Games"
            (root / "empty").mkdir(parents=True)
            data = root / "Data [1]"
            data.mkdir()
            binary = data / "setup.other"
            binary.write_bytes(bytes(range(256)))
            rows, files = batch("upload", [root])
            self.assertIn({"path": ["Games", "empty"]}, rows)
            self.assertIn({"path": ["Games", "Data [1]", "setup.other"], "id": "00000000"}, rows)
            self.assertEqual(list(files.values()), [binary])
            self.assertEqual(batch("mkdir", ["Folder"]), ([{"path": ["Folder"]}], {}))

    def testCannotWriteOutsideDownloadFolderOrOverwrite(self):
        for name in ["NUL", "../file", r"..\file", "C:test", "Example.", "x:y", ""]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                hostName(name)
        with TemporaryDirectory() as temporaryFolder:
            out = Path(temporaryFolder) / "Test.zip"
            files = {"00000000": out.name}
            sftp = Mock()

            def writeDownloadedCopy(_, name):
                return Path(name).write_bytes(b"copy")

            sftp.get.side_effect = writeDownloadedCopy
            download(sftp, temporaryFolder, "job", files)
            self.assertEqual(out.read_bytes(), b"copy")
            with self.assertRaises(FileExistsError):
                download(sftp, temporaryFolder, "job", files)
            sftp.get.assert_called_once()


class CardLoadingTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # Exercise the actual first-open timer and job signals without starting a worker.
        self.enterContext(patch("studio.card_browser.CardJob.start"))
        self.enterContext(patch("studio.card_browser.storageMb", return_value=(0, 1024)))
        self.warning = self.enterContext(patch("studio.card_browser.QMessageBox.warning"))
        self.interrupt = self.enterContext(patch("studio.card_browser.CardJob.requestInterruption"))
        self.dialog = CardBrowser(
            None,
            next(candidatePhone for candidatePhone in PHONES if candidatePhone.code == "NHL-10"),
        )
        self.addCleanup(self.dialog.deleteLater)
        self.addCleanup(self.dialog.hide)
        self.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.dialog.show()
        self.app.processEvents()
        self.assertEqual(self.dialog.job.operation, "list")
        self.ring = self.dialog.files.loader
        self.assertTrue(self.ring.isVisible())
        self.assertTrue(self.ring.timer.isActive())

    def finish(self, error=""):
        job = self.dialog.job
        job.error = error
        if not error:
            job.result = [{"name": "Music", "size": None, "dir": True}]
        job.finished.emit()
        self.assertIsNone(self.dialog.job)
        self.assertTrue(self.ring.isHidden())
        self.assertFalse(self.ring.timer.isActive())

    def testRingAnimatesAndStaysCenteredUntilFirstListing(self):
        cardDialog = self.dialog
        self.assertFalse(cardDialog.upload.isEnabled())
        before = self.ring.angle
        self.assertTrue(QSignalSpy(self.ring.timer.timeout).wait(1000))
        self.assertNotEqual(self.ring.angle, before)
        for width, height in ((640, 409), (911, 618)):
            cardDialog.resize(width, height)
            self.app.processEvents()
            self.assertEqual(
                self.ring.geometry().center(), cardDialog.files.viewport().rect().center()
            )
        self.finish()
        self.assertEqual(cardDialog.files.topLevelItem(0).text(0), "Music")
        self.assertTrue(cardDialog.upload.isEnabled())

    def testFailedListingStopsAnimationAndAllowsRetry(self):
        self.finish("Read failed")
        self.warning.assert_called_once_with(self.dialog, "Memory card", "Read failed")
        self.dialog.refresh.click()
        self.assertTrue(self.ring.timer.isActive())
        self.finish()

    def testCloseCancelsListingAndWaitsForWorkerWithoutErrorDialog(self):
        cardDialog = self.dialog
        self.assertTrue(cardDialog.closeButton.isEnabled())
        cardDialog.closeButton.click()
        self.interrupt.assert_called_once()
        self.assertTrue(cardDialog.isVisible())
        self.finish("Interrupted")
        self.warning.assert_not_called()
        self.assertFalse(cardDialog.isVisible())

    def testWritesCannotBeInterruptedByClosing(self):
        cardDialog = self.dialog
        self.finish()
        cardDialog.start("mkdir", ["Pictures"])
        self.assertFalse(self.ring.isVisible())
        self.assertFalse(self.ring.timer.isActive())
        self.assertFalse(cardDialog.closeButton.isEnabled())
        cardDialog.close()
        cardDialog.reject()
        self.interrupt.assert_not_called()
        self.assertTrue(cardDialog.isVisible())
        self.finish()
        self.assertTrue(cardDialog.isVisible())
        self.assertTrue(cardDialog.closeButton.isEnabled())


class CardViewTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.enterContext(patch("studio.card_browser.QTimer.singleShot"))
        self.dialog = CardBrowser(
            None,
            next(candidatePhone for candidatePhone in PHONES if candidatePhone.code == "NEM-4"),
        )
        self.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.dialog.resize(615, 385)
        self.dialog.show()
        self.addCleanup(self.dialog.close)
        self.dialog.job = Mock(
            error="",
            drive="E",
            parts=[],
            operation="list",
            stats={},
            purpose="",
            result=[
                {"name": "Folder", "size": None, "dir": True},
                {"name": "hello.n-gage", "size": 2300, "dir": False},
            ],
        )
        self.dialog.finishedJob()
        self.app.processEvents()

    def testFolderNavigationAndDownload(self):
        cardDialog = self.dialog
        self.assertEqual(cardDialog.address.text(), "E:\\")
        self.assertFalse(cardDialog.parentButton.isEnabled())
        self.assertIn("KB", cardDialog.files.topLevelItem(1).text(2))
        cardDialog.files.setCurrentItem(cardDialog.files.topLevelItem(0))
        self.assertTrue(cardDialog.download.isEnabled())
        with patch.object(cardDialog, "start") as start:
            cardDialog.openItem(cardDialog.files.topLevelItem(0), 0)
            start.assert_called_once_with("list", parts=["Folder"])
        cardDialog.files.setCurrentItem(cardDialog.files.topLevelItem(1))
        self.assertTrue(cardDialog.download.isEnabled())
        with (
            patch.object(cardDialog, "start") as start,
            patch("studio.card_browser.QFileDialog.getExistingDirectory", return_value="target"),
        ):
            cardDialog.download.click()
            start.assert_called_once_with("export", ["hello.n-gage"], "target")

    def testDropUploadAlwaysCopies(self):
        cardDialog = self.dialog
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile("C:/test.jar")])
        enter = QDragEnterEvent(
            QPoint(2, 2), Qt.CopyAction | Qt.MoveAction, data, Qt.LeftButton, Qt.ShiftModifier
        )
        cardDialog.dragEnterEvent(enter)
        self.assertTrue(enter.isAccepted())
        event = QDropEvent(
            QPointF(2, 2), Qt.CopyAction | Qt.MoveAction, data, Qt.LeftButton, Qt.ShiftModifier
        )
        with patch.object(cardDialog, "start") as start:
            cardDialog.dropEvent(event)
            start.assert_called_once_with("upload", ["C:/test.jar"])
            self.assertEqual(event.dropAction(), Qt.CopyAction)

    def testColumnHeaderSortingAndNumericSizes(self):
        cardDialog = self.dialog
        cardDialog.job = Mock(
            error="",
            drive="E",
            parts=[],
            operation="list",
            stats={},
            purpose="",
            result=[
                {"name": "Folder", "size": None, "dir": True},
                {"name": "A.zip", "size": 2200, "dir": False, "modified": "2021-08-29 17:32"},
                {"name": "Z.bin", "size": 80, "dir": False, "modified": "2018-02-28 07:00"},
            ],
        )
        cardDialog.finishedJob()
        tree = cardDialog.files
        header = tree.header()
        self.assertEqual(tree.headerItem().text(3), "Date modified")
        for column, first in [(1, "Z.bin"), (2, "Z.bin"), (3, "Z.bin"), (0, "A.zip")]:
            position = QPoint(header.sectionViewportPosition(column) + 12, header.height() // 2)
            for _ in range(2):
                QTest.mouseClick(header.viewport(), Qt.LeftButton, pos=position)
                self.app.processEvents()
                self.assertEqual(tree.sortColumn(), column)
                self.assertEqual(tree.topLevelItem(0).text(0), "Folder")
                order = header.sortIndicatorOrder()
                if order == Qt.AscendingOrder:
                    rowIndex = 1
                else:
                    rowIndex = 2
                self.assertEqual(tree.topLevelItem(rowIndex).text(0), first)

    def testKeyboardMenuWithoutAccessingWindowsClipboard(self):
        cardDialog = self.dialog
        cardDialog.files.setCurrentItem(cardDialog.files.topLevelItem(1))
        with patch.object(cardDialog, "exportSelection") as export:
            QTest.keyClick(cardDialog.files, Qt.Key_C, Qt.ControlModifier)
            export.assert_called_once_with("copy")
        with (
            patch.object(cardDialog, "start") as start,
            patch.object(cardDialog, "clipboardPaths", return_value=["C:/A", "C:/b.bin"]),
        ):
            QTest.keyClick(cardDialog.files, Qt.Key_V, Qt.ControlModifier)
            start.assert_called_once_with("upload", ["C:/A", "C:/b.bin"])
        with (
            patch.object(cardDialog, "start") as start,
            patch("studio.card_browser.QInputDialog.getText", return_value=("New.bin", True)),
        ):
            QTest.keyClick(cardDialog.files, Qt.Key_F2)
            start.assert_called_once_with("rename", [("hello.n-gage", "New.bin")])
        with (
            patch.object(cardDialog, "start") as start,
            patch("studio.card_browser.QMessageBox.exec", return_value=0),
        ):
            QTest.keyClick(cardDialog.files, Qt.Key_Delete)
            start.assert_not_called()
        cardDialog.cut = (["Games"], ["Other"])
        with patch.object(cardDialog, "start") as start:
            QTest.keyClick(cardDialog.files, Qt.Key_V, Qt.ControlModifier)
            start.assert_called_once_with("move", [("Other", [])], parts=["Games"])

    def testExportsToExplorerAreLocalFileUrlsCopyOnly(self):
        cardDialog = self.dialog
        with TemporaryDirectory() as temporaryPath:
            target = Path(temporaryPath) / "Album"
            target.mkdir()
            inside = target / "x.dat"
            inside.write_bytes(b"copy")
            job = Mock(purpose="copy", destination=temporaryPath, paths=["Album"])
            with patch("studio.card_browser.QApplication.clipboard") as clipboard:
                cardDialog.deliver(job)
                mime = clipboard.return_value.setMimeData.call_args.args[0]
                self.assertEqual([Path(url.toLocalFile()) for url in mime.urls()], [target])
            job.purpose = "drag"
            with (
                patch("studio.card_browser.QApplication.mouseButtons", return_value=Qt.LeftButton),
                patch("studio.card_browser.QDrag") as drag,
            ):
                cardDialog.deliver(job)
                dragged = drag.return_value.setMimeData.call_args.args[0]
                self.assertEqual([Path(url.toLocalFile()) for url in dragged.urls()], [target])
                drag.return_value.exec.assert_called_once_with(Qt.CopyAction, Qt.CopyAction)
