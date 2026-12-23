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

    def test_hidden_history_and_clear(self):
        d = self.dialog
        d.record('N95', 'Bluetooth', 'Started')
        d.show()
        self.assertFalse(d.isModal())
        d.close()
        d.record('N70', 'Camera', 'Second line\n<plain text>')
        d.show()
        self.assertRegex(d.log.toPlainText(), r'^\d\d:\d\d:\d\d  \[N95\]  Bluetooth  Started')
        self.assertIn('[N70]  Camera  Second line\n<plain text>', d.log.toPlainText())
        self.assertEqual(d.log.blockCount(), 2)
        d.clear.click()
        self.assertFalse(d.copy.isEnabled())
        self.assertTrue(d.log.document().isEmpty())

    def test_search_wrap_and_copy(self):
        d = self.dialog
        d.show()
        d.record('N95', 'Audio', 'First test')
        d.record('N70', 'Audio', 'Second TEST')
        d.search.setText('test')
        self.assertEqual(d.log.textCursor().selectedText(), 'test')
        QTest.keyClick(d.search, Qt.Key_Return)
        self.assertEqual(d.log.textCursor().selectedText(), 'TEST')
        d.next.click()
        self.assertEqual(d.log.textCursor().selectedText(), 'test')
        d.previous.click()
        self.assertEqual(d.log.textCursor().selectedText(), 'TEST')
        with patch.object(d.log, 'copy') as selected:
            d.copy.click()
            selected.assert_called_once()
        d.search.setText('missing')
        self.assertEqual(d.status.text(), 'No matches')
        d.search.clear()
        with patch('studio.activity_log.QApplication.clipboard') as clipboard:
            d.copy.click()
            clipboard.return_value.setText.assert_called_once_with(d.log.toPlainText())

    def test_bounded_and_wrapped(self):
        d = self.dialog
        for index in range(1502):
            d.record('E72', 'Network', f'Event {index}\nDetail')
        self.assertEqual(d.log.blockCount(), 1500)
        self.assertIn('Event 2', d.log.document().firstBlock().text())
        d.show()
        d.resize(d.minimumSize())
        self.app.processEvents()
        scroll = d.log.verticalScrollBar()
        scroll.setValue(scroll.maximum())
        d.record('E72', 'Audio', 'x' * 2000)
        self.app.processEvents()
        self.assertTrue(d.log.isReadOnly())
        self.assertEqual(d.log.horizontalScrollBar().maximum(), 0)
        self.assertGreater(scroll.maximum(), 0)
        self.assertEqual(scroll.value(), scroll.maximum())
        scroll.setValue(0)
        d.record('E72', 'Audio', 'Newest')
        self.assertEqual(scroll.value(), 0)
