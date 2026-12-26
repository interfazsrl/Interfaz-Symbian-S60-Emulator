"""Restore a single view from shipped artwork without an imported phone."""

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication, QMessageBox

from studio import devices, library
from studio.canvas import Face
from studio.editor import Editor
from studio.profiles import newPhone
from studio.skins import DEFAULT_SIZE


class SkinRestoreTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(devices, "DATA", self.folder / ".local"))
        self.enterContext(patch.object(library, "PHOTOS", self.folder / "photos"))
        self.phone = next(phone for phone in devices.BUILTINS if phone.code == "RM-55")
        self.face = Face()
        self.addCleanup(self.face.close)
        self.editor = Editor(self.face, Mock())
        self.addCleanup(self.editor.close)
        self.question = self.enterContext(
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes)
        )
        self.warning = self.enterContext(patch.object(QMessageBox, "warning"))

    def testRestoreBundledViewAfterDeletionLeavesOtherViewsAndLocalPhotosAlone(self):
        shipped = library.BUNDLED_SKINS / "N93-camera-90.png"
        original = shipped.read_bytes()
        replacement = library.PHOTOS / "Interfaz" / shipped.name
        replacement.parent.mkdir(parents=True)
        shutil.copyfile(library.BUNDLED_SKINS / "N93-open.png", replacement)
        localPhoto = replacement.read_bytes()
        self.assertFalse(self.phone.state.exists())
        self.editor.modelChanged(self.phone, "Open")
        self.face.setSkinSize(86, 90)
        savedOpenView = self.phone.skin.read_bytes()
        self.editor.modelChanged(self.phone, "Camera 90")
        self.assertEqual(library.defaultPhoto(self.phone, "Camera 90")[0], replacement)
        self.face.setAngle(90)
        self.editor.resetButton.click()
        self.question.assert_called_once()
        self.warning.assert_not_called()
        expectedImage, expectedZones = library.readPhoto(
            shipped, library.regions(shipped, self.phone)
        )
        self.assertEqual(self.face.image, expectedImage)
        self.assertEqual(self.face.zones, expectedZones)
        self.assertEqual(self.face.angles, {})
        self.editor.modelChanged(self.phone, "Camera 90")
        self.assertEqual(self.face.zones, expectedZones)
        self.assertEqual(self.phone.skin.read_bytes(), savedOpenView)
        self.assertEqual(replacement.read_bytes(), localPhoto)
        self.assertEqual(shipped.read_bytes(), original)
        self.assertFalse(self.phone.state.exists())

    def testCustomProfileRestoreRequiresConsentAndUsesTheTemplateView(self):
        clone = newPhone("Test phone", "RM-9999", self.phone.code, devices.BUILTINS)
        self.editor.modelChanged(clone, "Landscape")
        self.face.setSkinSize(115, 95)
        saved = self.editor.skinfile.read_bytes()
        self.question.return_value = QMessageBox.No
        self.editor.resetButton.click()
        self.question.assert_called_once()
        self.assertEqual(self.question.call_args.args[-1], QMessageBox.No)
        self.assertEqual(self.editor.skinfile.read_bytes(), saved)
        self.assertEqual(self.face.skinSize, (115, 95))
        self.question.return_value = QMessageBox.Yes
        self.editor.resetButton.click()
        expected = library.BUNDLED_SKINS / "N93-landscape.png"
        self.assertEqual(self.face.zones, library.regions(expected, self.phone))
        self.assertEqual(self.face.skinSize, DEFAULT_SIZE)
        self.assertEqual(list(clone.skin.parent.iterdir()), [self.editor.skinfile])
        self.assertTrue(self.editor.skinfile.name.startswith(clone.profileId + "-"))
        self.warning.assert_not_called()

    def testMissingBundledPhotoPreservesTheCurrentSkin(self):
        self.editor.modelChanged(self.phone)
        self.face.setSkinSize(95, 92)
        saved = self.phone.skin.read_bytes()
        with patch.object(library, "BUNDLED_SKINS", self.folder / "missing"):
            self.editor.resetButton.click()
        self.warning.assert_called_once()
        self.assertEqual(self.phone.skin.read_bytes(), saved)
        self.assertEqual(self.face.skinSize, (95, 92))
