from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from studio.activity_log import ActivityLog


class TestActivityLog(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.parent = QWidget()
        self.dialog = ActivityLog(self.parent)
        self.addCleanup(self.parent.deleteLater)
        self.addCleanup(self.dialog.close)

    def testHiddenHistoryAndClear(self):
        dialog = self.dialog
        dialog.record("N95", "Bluetooth", "Started")
        dialog.show()
        self.assertFalse(dialog.isModal())
        dialog.close()
        dialog.record("N70", "Camera", "Second line\n<plain text>")
        dialog.show()
        self.assertRegex(dialog.log.toPlainText(), r"^\d\d:\d\d:\d\d  \[N95\]  Bluetooth  Started")
        self.assertIn("[N70]  Camera  Second line\n<plain text>", dialog.log.toPlainText())
        self.assertEqual(dialog.log.blockCount(), 2)
        dialog.clear.click()
        self.assertFalse(dialog.copy.isEnabled())
        self.assertTrue(dialog.log.document().isEmpty())

    def testSearchWrapAndCopy(self):
        dialog = self.dialog
        dialog.show()
        dialog.record("N95", "Audio", "First test")
        dialog.record("N70", "Audio", "Second TEST")
        dialog.search.setText("test")
        self.assertEqual(dialog.log.textCursor().selectedText(), "test")
        QTest.keyClick(dialog.search, Qt.Key_Return)
        self.assertEqual(dialog.log.textCursor().selectedText(), "TEST")
        dialog.next.click()
        self.assertEqual(dialog.log.textCursor().selectedText(), "test")
        dialog.previous.click()
        self.assertEqual(dialog.log.textCursor().selectedText(), "TEST")
        with patch.object(dialog.log, "copy") as selected:
            dialog.copy.click()
            selected.assert_called_once()
        dialog.search.setText("missing")
        self.assertEqual(dialog.status.text(), "No matches")
        dialog.search.clear()
        with patch("studio.activity_log.QApplication.clipboard") as clipboard:
            dialog.copy.click()
            clipboard.return_value.setText.assert_called_once_with(dialog.log.toPlainText())

    def testBoundedAndWrapped(self):
        dialog = self.dialog
        for index in range(1502):
            dialog.record("E72", "Network", f"Event {index}\nDetail")
        self.assertEqual(dialog.log.blockCount(), 1500)
        self.assertIn("Event 2", dialog.log.document().firstBlock().text())
        dialog.show()
        dialog.resize(dialog.minimumSize())
        self.app.processEvents()
        scroll = dialog.log.verticalScrollBar()
        scroll.setValue(scroll.maximum())
        dialog.record("E72", "Audio", "x" * 2000)
        self.app.processEvents()
        self.assertTrue(dialog.log.isReadOnly())
        self.assertEqual(dialog.log.horizontalScrollBar().maximum(), 0)
        self.assertGreater(scroll.maximum(), 0)
        self.assertEqual(scroll.value(), scroll.maximum())
        scroll.setValue(0)
        dialog.record("E72", "Audio", "Newest")
        self.assertEqual(scroll.value(), 0)
