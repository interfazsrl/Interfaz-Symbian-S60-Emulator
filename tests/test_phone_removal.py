"""Confirm deletion against synthetic phone records only."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

from app import Studio
from studio import devices, phone_removal, profiles
from studio.phone_removal import RemovalDialog, readSelection, removeSelected


class PhoneRemovalTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(devices, "DATA", self.home))
        self.enterContext(patch("app.poweroff"))
        self.enterContext(patch("machine.ready", return_value=True))
        self.engine = self.enterContext(patch("studio.phone_removal.connect"))
        self.phone = next(phone for phone in devices.PHONES if phone.code == "RM-55")
        self.variant = "012345abcdef"
        self.phone.state.parent.mkdir()
        self.saveFirmware(self.phone, self.variant)
        self.connection = self.engine.return_value.__enter__.return_value
        self.response = Mock()
        self.response.channel.recv_exit_status.return_value = 0
        self.connection.exec_command.return_value = Mock(), self.response, Mock()
        self.response.read.return_value = json.dumps(
            {"removed": "srm55v012345abcdef", "model": "nokia-n93-rm55@20.0.058-ifz-012345abcdef"}
        ).encode()

    def saveFirmware(self, phone, variant):
        phone.state.write_text(
            json.dumps({"model": phone.engine, "firmware": "20.0.058", "variant": variant})
        )

    def window(self):
        window = Studio()
        window.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(window.close)
        window.list.setCurrentRow(devices.PHONES.index(self.phone))
        return window

    def testDeleteDialogKeepsSkinsOriginalFilesAndOtherPhones(self):
        window = self.window()
        self.assertTrue(window.deletePhone.isEnabled())
        protected = [
            self.phone.skin,
            self.phone.skin.with_name("srm55-landscape.json"),
            self.home / "profiles/srm320.json",
            self.home / "firmware/srm55/original",
            self.home / "memory.json",
            self.home / "custom-profiles.json",
        ]
        for path in protected:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"{}")
        originalCount = window.list.count()

        def confirm():
            dialog = window.findChild(RemovalDialog)
            dialog.remove.click()

        QTimer.singleShot(0, window, confirm)
        window.deletePhone.trigger()
        self.engine.assert_called_once()
        self.assertFalse(self.phone.state.exists())
        self.assertFalse(window.deletePhone.isEnabled())
        self.assertFalse(window.start.isEnabled())
        self.assertTrue(window.rom.isEnabled())
        self.assertTrue(window.skin.isEnabled())
        self.assertEqual(window.list.count(), originalCount)
        for path in protected:
            self.assertEqual(path.read_bytes(), b"{}")

    def testCancelOrBusyInstallerLeavesPhoneIntact(self):
        window = self.window()
        dialog = RemovalDialog(window, readSelection(self.phone))
        self.assertTrue(dialog.cancel.isDefault())
        self.assertFalse(dialog.remove.autoDefault())
        dialog.cancel.click()
        self.assertFalse(dialog.result())
        window.packageDialog = SimpleNamespace(busy=True)
        self.assertFalse(phone_removal.available(window))
        window.deletePhone.trigger()
        window.packageDialog = None
        self.assertTrue(self.phone.state.exists())
        self.engine.assert_not_called()

    def testInvalidOrSwappedSelectionCannotDeleteStockPhone(self):
        original = readSelection(self.phone)
        self.saveFirmware(self.phone, "abcdef012345")
        with self.assertRaisesRegex(ValueError, "changed"):
            removeSelected(self.connection, original)
        self.connection.exec_command.assert_not_called()
        for variant in (None, "", "bad", "../", "01234567"):
            self.saveFirmware(self.phone, variant)
            with self.assertRaises(ValueError):
                readSelection(self.phone)
        self.assertTrue(self.phone.state.is_file())

    def testOnlyMatchingEngineConfirmationClearsTheProfile(self):
        selection = readSelection(self.phone)
        for response in (b'{"error":"Stop the phone"}', b'{"removed":"srm320"}', b""):
            self.response.read.return_value = response
            with self.assertRaises((ValueError, RuntimeError)):
                removeSelected(self.connection, selection)
            self.assertTrue(self.phone.state.is_file())

    def testEmptyTransportErrorIsNotReportedAsSuccess(self):
        job = phone_removal.RemovalJob(None, readSelection(self.phone))
        self.engine.side_effect = EOFError()
        failures = []
        job.failed.connect(failures.append)
        job.run()
        self.assertFalse(job.removed)
        self.assertTrue(failures[0])
        self.assertTrue(self.phone.state.exists())

    def testLegacyCloneCannotDeleteAnotherProfilesVariant(self):
        base = next(phone for phone in devices.PHONES if phone.code == "RH-29")
        clone = profiles.newPhone("Test device", "RM-999", base.code, devices.PHONES)
        self.saveFirmware(clone, self.variant)
        self.assertEqual(readSelection(clone).instance, "srh29v012345abcdef")
        self.saveFirmware(base, self.variant)
        with self.assertRaisesRegex(ValueError, "isolate"):
            readSelection(clone)
        self.assertTrue(base.state.exists())
        self.assertTrue(clone.state.exists())
