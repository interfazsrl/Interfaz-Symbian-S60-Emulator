"""Offline ROM patch controls stay inside Developer Options and fail closed."""

import tempfile
import zipfile
from io import BytesIO
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app import Studio
from studio import devices
from studio import rom_patches as romPatches
from studio.phone_menu import DrawerItem
from studio_rom_patches import EDITION_RULES, INSTALLSERVER_ASSETS, INSTALLSERVER_MODELS, OPEN4ALL


class OfflinePatchUiTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance()
        if cls.app is None:
            cls.app = QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(devices, "DATA", self.root))
        self.enterContext(patch.object(romPatches, "DATA", self.root))
        romPatches._bundle.cache_clear()
        self.addCleanup(romPatches._bundle.cache_clear)
        self.window = Studio()
        self.addCleanup(self.window.close)
        self.window.setAttribute(Qt.WA_DontShowOnScreen, True)

    def testActionIsUnderDeveloperOptions(self):
        action = self.window.romPatches
        self.assertEqual(action.text(), "Offline ROM patches")
        developerGroup = self.window.menu.sections["Developer Options"][1]
        actions = []
        for item in developerGroup.findChildren(DrawerItem):
            if item.child:
                actions.append(item.defaultAction())
        self.assertIn(action, actions)

    def testActionIsDisabledForUnsupportedEditions(self):
        enabledEditions = {"S60 3rd", "S60 3rd FP1", "S60 3rd FP2", "S60 5th"}
        originalPhone = self.window.phone
        for index, phone in enumerate(devices.PHONES):
            self.window.choose(index)
            expected = phone.edition in enabledEditions and phone.engine in romPatches.INSTALLSERVER_MODELS
            self.assertEqual(self.window.romPatches.isEnabled(), expected, phone.code)
            if expected:
                self.assertIn("S60 3rd Edition and S60 5th Edition", self.window.romPatches.toolTip())
            else:
                self.assertIn("Available only", self.window.romPatches.toolTip())
        self.window.choose(devices.PHONES.index(originalPhone))

    def testClosingDialogWithWorkerDoesNotRequestStatus(self):
        targetIndex = next(index for index, phone in enumerate(devices.PHONES) if phone.code == "RM-356")
        self.window.choose(targetIndex)
        workspace = self.window.workspace
        worker = object()
        workspace.session(worker)
        with patch.object(romPatches, "PatchJob") as patchJob:
            self.window.romPatches.trigger()
            dialog = workspace.dialogs["rompatcher"]
            self.assertIsInstance(dialog, romPatches.RomPatcherDialog)
            self.assertIs(dialog.worker, worker)
            self.assertEqual(dialog.summary.text(), self.window.phone.edition)
            self.assertEqual(dialog.status.text(), "Running")
            self.assertTrue(dialog.close())
            self.assertIsNone(dialog.worker)
            self.assertNotIn("rompatcher", workspace.dialogs)
            patchJob.assert_not_called()

    def testBundleShipsEngineHelper(self):
        with zipfile.ZipFile(BytesIO(romPatches._bundle())) as archive:
            self.assertEqual(archive.namelist(), ["__main__.py"])
            self.assertIn(b"planPatches", archive.read("__main__.py"))

    def testBundlePrefersAssetsIncludedInTheRelease(self):
        release = self.root / "release"
        assets = release / "assets" / "rompatcher"
        assets.mkdir(parents=True)
        (release / "studio_rom_patches.py").write_bytes(
            (Path(__file__).resolve().parents[1] / "studio_rom_patches.py").read_bytes()
        )
        (assets / "installserver-sym92.exe").write_bytes(b"packaged asset")
        with patch.object(romPatches, "ROOT", release), patch.object(romPatches, "DATA", release / ".local"):
            romPatches._bundle.cache_clear()
            self.assertEqual(romPatches.assetDirectory(), assets)
            with zipfile.ZipFile(BytesIO(romPatches._bundle())) as archive:
                self.assertEqual(archive.namelist(), ["__main__.py", "data/installserver-sym92.exe"])
                self.assertEqual(archive.read("data/installserver-sym92.exe"), b"packaged asset")
        romPatches._bundle.cache_clear()

    def testInvokeIgnoresEngineBuildLogBeforeResult(self):
        connection = MagicMock()
        inputStream = MagicMock()
        outputStream = MagicMock()
        errorStream = MagicMock()
        outputStream.read.return_value = (
            b'building variant\n{"ok": true, "result": {"eligible": true}}\n'
        )
        outputStream.channel.recv_exit_status.return_value = 0
        connection.exec_command.return_value = (inputStream, outputStream, errorStream)
        request = {
            "op": "status",
            "engine": "nokia-n95-8gb-rm320",
            "instance": "srm320",
            "edition": "S60 3rd FP1",
        }
        result = romPatches.invoke(connection, request)
        self.assertEqual(result, {"eligible": True})
        inputStream.write.assert_called_once()
        inputStream.channel.shutdown_write.assert_called_once_with()

    def testAppliedDisplayAndRestoreEnablement(self):
        phoneIndex = next(
            index for index, phone in enumerate(devices.PHONES) if phone.code == "RM-346"
        )
        self.window.choose(phoneIndex)
        dialog = romPatches.RomPatcherDialog(self.window)
        self.assertEqual(dialog.head.itemAt(0).widget().text(), self.window.phone.displayName)
        self.assertEqual(dialog.summary.text(), "S60 3rd FP1")
        dialog._render(
            {
                "eligible": True,
                "applied": True,
                "needs_build": False,
                "edition": "S60 3rd FP1",
                "platform": "s60v3",
                "installserver": INSTALLSERVER_ASSETS["sym92"]["label"],
                "open4all": OPEN4ALL["name"],
                "patches": [
                    {
                        "name": INSTALLSERVER_ASSETS["sym92"]["label"],
                        "state": "Applied",
                        "detail": "5",
                    },
                    {"name": OPEN4ALL["name"], "state": "Applied", "detail": "1"},
                ],
            }
        )
        self.assertEqual(dialog.status.text(), "Applied")
        self.assertEqual(dialog.summary.text(), "S60 3rd FP1")
        self.assertFalse(dialog.applyButton.isEnabled())
        self.assertTrue(dialog.restoreButton.isEnabled())
        self.assertEqual(dialog.grid.topLevelItemCount(), 2)
        self.assertEqual(dialog.grid.topLevelItem(0).text(1), "Applied")

    def testNotAppliedAndRunningStatesDisableChanges(self):
        dialog = romPatches.RomPatcherDialog(self.window)
        self.assertFalse(hasattr(dialog, "explanation"))
        dialog._render(
            {
                "eligible": True,
                "applied": False,
                "needs_build": False,
                "edition": "S60 3rd FP2",
                "platform": "s60v3",
                "installserver": INSTALLSERVER_ASSETS["sym93_94"]["label"],
                "open4all": OPEN4ALL["name"],
            }
        )
        self.assertTrue(dialog.applyButton.isEnabled())
        self.assertFalse(dialog.restoreButton.isEnabled())
        self.assertEqual(dialog.grid.topLevelItem(0).text(1), "Ready")
        self.assertEqual(dialog.detail.text(), "")
        self.assertTrue(dialog.detail.isHidden())
        dialog.worker = object()
        dialog._syncButtons()
        self.assertFalse(dialog.applyButton.isEnabled())
        self.assertFalse(dialog.restoreButton.isEnabled())
        dialog.worker = None
        dialog._render(
            {
                "eligible": False,
                "applied": False,
                "needs_build": False,
                "edition": "S60 2nd",
                "reason": "Select an S60 3rd Edition or S60 5th Edition profile.",
            }
        )
        self.assertEqual(dialog.status.text(), "Unsupported")
        self.assertFalse(dialog.applyButton.isEnabled())

    def testOpen4allIsAvailableWithoutInstallServerAsset(self):
        dialog = romPatches.RomPatcherDialog(self.window)
        dialog._render(
            {
                "eligible": True,
                "applied": False,
                "needs_build": False,
                "edition": "S60 3rd FP1",
                "platform": "s60v3",
                "installserver": INSTALLSERVER_ASSETS["sym92"]["label"],
                "installserver_available": False,
                "installserver_reason": "InstallServer asset is not included in this copy: installserver-sym92.exe",
                "open4all": OPEN4ALL["name"],
            }
        )
        self.assertEqual(dialog.status.text(), "Not applied")
        self.assertTrue(dialog.applyButton.isEnabled())
        self.assertEqual(dialog.applyButton.text(), "Apply Open4All")
        self.assertIn("Open4All only", dialog.applyButton.toolTip())
        self.assertEqual(dialog.grid.topLevelItemCount(), 2)
        self.assertEqual(dialog.grid.topLevelItem(0).text(1), "Unavailable")
        self.assertEqual(dialog.grid.topLevelItem(1).text(1), "Ready")
        dialog._render(
            {
                "eligible": True,
                "applied": True,
                "needs_build": False,
                "edition": "S60 3rd FP1",
                "platform": "s60v3",
                "installserver_available": False,
                "patches": [
                    {
                        "name": INSTALLSERVER_ASSETS["sym92"]["label"],
                        "state": "Unavailable",
                        "detail": "Not included in this copy.",
                    },
                    {"name": OPEN4ALL["name"], "state": "Applied", "detail": "1"},
                ],
            }
        )
        self.assertEqual(dialog.status.text(), "Applied")
        self.assertFalse(dialog.applyButton.isEnabled())
        self.assertTrue(dialog.restoreButton.isEnabled())
        self.assertEqual(dialog.grid.topLevelItem(0).text(1), "Unavailable")
        self.assertEqual(dialog.grid.topLevelItem(1).text(1), "Applied")

    def testPlatformMatrixIsExplicit(self):
        self.assertEqual(set(EDITION_RULES), {"S60 3rd", "S60 3rd FP1", "S60 3rd FP2", "S60 5th"})
        platformByEdition = {}
        for edition, rule in EDITION_RULES.items():
            platformByEdition[edition] = rule["platform"]
        self.assertEqual(
            platformByEdition,
            {
                "S60 3rd": "s60v3",
                "S60 3rd FP1": "s60v3",
                "S60 3rd FP2": "s60v3",
                "S60 5th": "s60v5",
            },
        )
        self.assertEqual(INSTALLSERVER_MODELS["nokia-e71-rm346"], "sym92")
        self.assertEqual(INSTALLSERVER_MODELS["nokia-e72-rm530"], "sym93_94")


if __name__ == "__main__":
    import unittest

    unittest.main()
