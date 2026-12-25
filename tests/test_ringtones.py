"""Exercise the actual preview dialog and PCM queue without opening a sound device."""

import json
import os
import tempfile
import threading
import unittest
from enum import Enum
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from studio.devices import PHONES
from studio.ringtones import MAX_LIST_BYTES, RingtoneDialog, readLibrary


class SinkState(Enum):
    ActiveState = 1
    StoppedState = 2


class RingtonePreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.phone = next(phone for phone in PHONES if phone.engine == "nokia3650")
        self.enterContext(patch("studio.devices.DATA", self.folder))
        self.preferences = dict(buffer_ms=100, volume=35)
        self.enterContext(patch("studio.ringtones.resources.load", return_value=self.preferences))
        self.sink = self.enterContext(patch("studio.audio._sink")).return_value
        self.sink.bytesFree.return_value = 12000
        self.sink.state.return_value = SinkState.ActiveState
        self.output = self.sink.start.return_value
        self.output.write.side_effect = len
        self.connection = self.enterContext(patch("studio.ringtones.connect"))
        self.ssh = self.connection.return_value.__enter__.return_value
        self.stream, self.outputStream = MagicMock(), MagicMock()
        self.outputStream.channel.recv_exit_status.return_value = 0
        self.ssh.exec_command.return_value = self.stream, self.outputStream, MagicMock()
        self.tone = b"Test:d=8,o=5,b=120:c,d,e"

    def openDialog(self):
        dialog = RingtoneDialog(None, self.phone, None)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        return dialog

    def testLocalPlaybackFeedsSinkAndStopsWhenSelectionChanges(self):
        path = self.folder / "example.rtttl"
        path.write_bytes(self.tone)
        dialog = self.openDialog()
        self.assertEqual(dialog.volume.value(), 10)
        self.assertFalse(dialog.preview.isEnabled())
        with patch("studio.ringtones.QFileDialog.getOpenFileName", return_value=(str(path), "")):
            dialog.browse.click()
        self.assertTrue(dialog.preview.isEnabled())
        dialog.preview.click()
        dialog.pending.result(timeout=5)
        dialog.tick()
        dialog.audio._pump()
        first = self.output.write.call_args.args[0]
        self.assertLessEqual(len(first), 8192)
        self.assertEqual(len(first) % 4, 0)
        self.assertTrue(any(first))
        self.sink.setVolume.assert_called_with(0.1)
        dialog.volume.setValue(6)
        self.sink.setVolume.assert_called_with(0.06)
        dialog.items.setCurrentItem(dialog.addTrack("another", path))
        self.sink.reset.assert_called()
        self.assertFalse(dialog.pcm)
        self.assertFalse(dialog.timer.isActive())
        self.connection.assert_not_called()

    def testImportedRomPlaysByIdAndStopsOnClose(self):
        self.phone.state.parent.mkdir()
        self.phone.state.write_text("{}")
        identifier = "ab" * 16
        entries = [{"id": identifier, "name": "Test.rtttl"}]
        self.outputStream.read.side_effect = [json.dumps(entries).encode(), self.tone]
        dialog = self.openDialog()
        dialog.pending.result(timeout=5)
        dialog.tick()
        self.assertEqual(dialog.items.currentItem().text(), "Test.rtttl")
        dialog.items.itemActivated.emit(dialog.items.currentItem())
        dialog.pending.result(timeout=5)
        dialog.tick()
        self.assertIn("nokia3650 snhl8 " + identifier, self.ssh.exec_command.call_args.args[0])
        self.assertTrue(any(dialog.audio.pending))
        dialog.reject()
        self.assertTrue(dialog.audio.closed)
        self.assertFalse(dialog.timer.isActive())
        self.assertFalse(dialog.audio.pending)

    def testMutedPreviewPreservesMuteAndCanBeStopped(self):
        self.preferences["volume"] = 0
        path = self.folder / "valid.rtttl"
        path.write_bytes(self.tone)
        dialog = self.openDialog()
        dialog.items.setCurrentItem(dialog.addTrack("test", path))
        dialog.play()
        dialog.pending.result(timeout=5)
        dialog.tick()
        self.assertEqual(dialog.volume.value(), 0)
        self.assertFalse(dialog.audio.pending)
        dialog.stopButton.click()
        self.assertFalse(dialog.timer.isActive())
        self.assertTrue(dialog.preview.isEnabled())
        self.output.write.assert_not_called()

    def testInvalidIdsOversizedAndMalformedLibrariesAreRejected(self):
        cancelled = threading.Event()
        with self.assertRaises(ValueError):
            readLibrary("nokia3650", "snhl8", "../other", cancelled)
        self.connection.assert_not_called()
        for data in (b"x" * (MAX_LIST_BYTES + 1), b'[{"id":"invalid","name":"item"}]', b"{}"):
            self.outputStream.read.return_value = data
            with self.assertRaises(ValueError):
                readLibrary("nokia3650", "snhl8", "", cancelled)

    def testCancellingBeforeConnectionDoesNotSendACommand(self):
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(InterruptedError):
            readLibrary("nokia3650", "snhl8", "", cancelled)
        self.ssh.exec_command.assert_not_called()
