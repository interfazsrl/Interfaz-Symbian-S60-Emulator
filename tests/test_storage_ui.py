"""Memory dialog and per-model storage settings without starting a virtual phone."""

import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QLabel

from studio import devices, memory
from studio.memory_dialog import MemoryDialog

MODELS = {candidatePhone.code: candidatePhone for candidatePhone in devices.PHONES}
N95, N70, N5800, N808 = (MODELS[code] for code in ("RM-320", "RM-84", "RM-356", "RM-807"))


class TestStorageUI(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(devices, "DATA", self.root))
        self.enterContext(patch.object(memory, "engineLimit", return_value=16384))

    def dialog(self, phone):
        memoryDialog = MemoryDialog(None, phone)
        memoryDialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(memoryDialog.close)
        memoryDialog.show()
        memoryDialog.storageTab.click()
        self.app.processEvents()
        return memoryDialog

    def testEditRestoreAndCancelKeepRamAndStorageIndependent(self):
        memory.save(N95, 256, 6144)
        memoryDialog = self.dialog(N95)
        self.assertEqual(memoryDialog.initial, (256, 6144, 0, 0))
        self.assertTrue(memoryDialog.internal.default.isChecked())
        self.assertFalse(memoryDialog.internal.amount.isEnabled())
        self.assertTrue(memoryDialog.external.box.isVisible())
        self.assertFalse(memoryDialog.engine.box.isVisible())
        self.assertIn(
            "previous size",
            " ".join(textLabel.text() for textLabel in memoryDialog.findChildren(QLabel)),
        )
        memoryDialog.internal.custom.click()
        memoryDialog.internal.amount.setValue(320)
        memoryDialog.external.custom.click()
        memoryDialog.external.amount.setValue(2048)
        memoryDialog.ramTab.click()
        self.assertFalse(memoryDialog.internal.box.isVisible())
        self.assertTrue(memoryDialog.engine.box.isVisible())
        memoryDialog.saveButton.click()
        self.assertEqual(memoryDialog.result(), QDialog.Accepted)
        self.assertEqual(memory.storageMb(N95), (320, 2048))
        self.assertEqual(memory.storageMb(N5800), (0, 0))
        self.assertEqual(memory.phoneMb(N95), 256)
        self.assertEqual(memory.engineMb(), 6144)
        memory.save(N95, 288, 0)
        self.assertEqual(memory.storageMb(N95), (320, 2048))
        again = self.dialog(N95)
        self.assertEqual(again.storageValues(), (320, 2048))
        again.internal.default.click()
        again.reject()
        self.assertEqual(memory.storageMb(N95), (320, 2048))
        reset = self.dialog(N95)
        reset.internal.default.click()
        reset.external.default.click()
        reset.commit()
        self.assertEqual(memory.load(), {N95.profileId: 288})

    def testStorageDefaultsFollowLiveProfileWithoutChangingUserSizes(self):
        memory.save(N5800, 0, 0, 192, 3072)
        self.assertIn("64 MB", self.dialog(N5800).internal.default.text())
        N5800.state.parent.mkdir(parents=True, exist_ok=True)
        for internal, external in ((86, 1024), (128, 512)):
            state = {"model": N5800.engine, "storage_defaults": [internal, external]}
            N5800.state.write_text(json.dumps(state), encoding="utf-8")
            memoryDialog = self.dialog(N5800)
            self.assertIn(f"{internal} MB", memoryDialog.internal.default.text())
            self.assertIn(f"{external} MB", memoryDialog.external.default.text())
            self.assertEqual(memoryDialog.storageValues(), (192, 3072))
            memoryDialog.internal.default.click()
            self.assertEqual(memoryDialog.internal.amount.value(), internal)
            self.assertEqual(memoryDialog.storageValues(), (0, 3072))

    def testBadImageMetadataKeepsTheBoardDefaults(self):
        N5800.state.parent.mkdir(parents=True, exist_ok=True)
        for text in (
            "{",
            "[]",
            '{"storage_defaults":["86",true]}',
            '{"storage_defaults":[0]}',
            '{"storage_defaults":[0,999999]}',
            '{"model":"wrong", "storage_defaults":[128,256]}',
        ):
            N5800.state.write_text(text, encoding="utf-8")
            self.assertEqual(
                tuple(drive.default for drive in memory.storageLayout(N5800)), (64, 1024)
            )

    def testDefaultDriveSizesAndBoundsAcrossEka2Models(self):
        for phone in devices.PHONES:
            if not phone.engine or phone.legacy:
                continue
            with self.subTest(phone=phone.code):
                memoryDialog = self.dialog(phone)
                if phone.code == "RM-38":
                    self.assertEqual(memoryDialog.internal.amount.value(), 16)
                else:
                    self.assertEqual(memoryDialog.internal.amount.value(), 64)
                if phone == N808:
                    self.assertEqual(memoryDialog.external.amount.value(), 8192)
                else:
                    self.assertEqual(memoryDialog.external.amount.value(), 1024)
                for row, limit in ((memoryDialog.internal, 2048), (memoryDialog.external, 4096)):
                    row.custom.click()
                    self.assertEqual(row.amount.minimum(), 32)
                    self.assertEqual(row.amount.maximum(), limit)
                    self.assertLessEqual(row.amount.value(), limit)
                    row.default.click()
                    self.assertEqual(row.amount.value(), row.base)
                    self.assertEqual(row.value(), 0)

    def testLegacyWithCardHasFixedInternalAndCustomExternal(self):
        for code in ("NEM-4", "RH-29", "NHL-10"):
            phone = MODELS[code]
            with self.subTest(phone=code):
                memoryDialog = self.dialog(phone)
                self.assertIsNone(memoryDialog.internal)
                self.assertEqual(memoryDialog.external.amount.value(), 64)
                memoryDialog.external.custom.click()
                self.assertEqual(memoryDialog.external.amount.minimum(), 16)
                self.assertEqual(memoryDialog.external.amount.maximum(), 1024)
                memoryDialog.external.amount.setValue(256)
                memoryDialog.commit()
                self.assertEqual(memory.storageMb(phone), (0, 256))
                with self.assertRaises(ValueError):
                    memory.save(phone, 0, 0, 32, 0)
                self.assertEqual(memory.storageMb(phone), (0, 256))

    def testFixedStorageAndSkinOnlyModelsHaveNoEditableDrives(self):
        for phone in (N70, replace(MODELS["RM-55"], engine="", experimental=False)):
            memoryDialog = self.dialog(phone)
            self.assertIsNone(memoryDialog.internal)
            self.assertIsNone(memoryDialog.external)
            self.assertEqual(memory.storageMb(phone), (0, 0))
            with self.assertRaises(ValueError):
                memory.save(phone, 0, 0, 0, 64)

    def testRejectOutOfRangeValuesAndCorruptPreferences(self):
        for internal, external in (
            (31, 32),
            (2049, 32),
            (32, 31),
            (32, 4097),
            ("64", 32),
            (32, True),
        ):
            with self.assertRaises(ValueError):
                memory.save(N95, 0, 0, internal, external)
        self.assertFalse((self.root / "memory.json").exists())
        data = {N95.profileId + ".internal": True, N95.profileId + ".external": 1024}
        self.assertEqual(memory.storageMb(N95, data), (0, 1024))
        self.assertEqual(memory.storageMb(N95, []), (0, 0))
