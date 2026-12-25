"""Verify phone proportions using only temporary profiles and library artwork."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QFileDialog

from app import Studio
from studio.devices import PHONES
from studio.library import ORIGINALS, PHOTOS, VIEWS, readPhoto, regions
from studio.skins import loadSkin, readImg


class TestSkinSize(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("studio.devices.DATA", self.root))
        self.studioWindow = Studio()
        self.addCleanup(self.studioWindow.close)
        self.studioWindow.setAttribute(Qt.WA_DontShowOnScreen)
        self.studioWindow.show()
        self.phoneFace = self.studioWindow.face
        self.skinEditor = self.studioWindow.editor
        self.choose("RM-38")

    def choose(self, code):
        self.studioWindow.list.setCurrentRow(
            next(phoneIndex for phoneIndex, phone in enumerate(PHONES) if phone.code == code)
        )
        self.app.processEvents()

    def test3250ProportionsAndHitRegions(self):
        for view, bodyWidth, bodyHeight, key in [
            ("Keypad", 442, 916, "5"),
            ("Media", 443, 917, "play"),
        ]:
            with self.subTest(view=view):
                self.studioWindow.view.setCurrentText(view)
                self.app.processEvents()
                lcd = self.phoneFace.points(self.phoneFace.zones["display"]).boundingRect()
                self.assertAlmostEqual(lcd.width() / lcd.height(), 176 / 208, delta=0.002)
                # Check the opaque handset, excluding transparent padding and the soft shadow.
                imageData = self.phoneFace.image
                middleX, middleY = imageData.width() // 2, imageData.height() // 2
                opaqueColumns = [
                    positionX
                    for positionX in range(imageData.width())
                    if imageData.pixelColor(positionX, middleY).alpha() > 160
                ]
                opaqueRows = [
                    positionY
                    for positionY in range(imageData.height())
                    if imageData.pixelColor(middleX, positionY).alpha() > 160
                ]
                self.assertAlmostEqual(
                    (max(opaqueColumns) - min(opaqueColumns) + 1)
                    / (max(opaqueRows) - min(opaqueRows) + 1),
                    bodyWidth / bodyHeight,
                    delta=0.005,
                )
                point = self.phoneFace.points(self.phoneFace.zones[key]).boundingRect().center()
                self.assertEqual(self.phoneFace.hit(point), key)
                original = PHOTOS / ORIGINALS["3250-" + view.lower()]
                if original.exists():
                    zones = regions(original, self.studioWindow.phone)
                    image, controls = readPhoto(original, zones)
                    self.assertEqual(image, readImg(original))
                    self.assertEqual(controls, zones)
        self.assertFalse(self.studioWindow.phone.skin.exists())

    def testDimensionsResizeIndependentlyAndResetIsUndoable(self):
        self.studioWindow.skin.trigger()
        self.app.processEvents()
        initial = self.phoneFace.skinBounds()
        self.skinEditor.widthField.setValue(82)
        self.assertAlmostEqual(self.phoneFace.skinBounds().width(), initial.width() * 0.82)
        self.assertAlmostEqual(self.phoneFace.skinBounds().height(), initial.height())
        self.skinEditor.heightField.setValue(91)
        self.assertAlmostEqual(self.phoneFace.skinBounds().height(), initial.height() * 0.91)
        self.assertAlmostEqual(self.phoneFace.skinBounds().width(), initial.width() * 0.82)
        self.phoneFace.setTarget("display")
        self.phoneFace.removeZone()
        self.skinEditor.resetSize.click()
        self.assertEqual(self.phoneFace.skinSize, (100, 100))
        self.assertNotIn("display", self.phoneFace.zones)
        self.phoneFace.undo()
        self.assertEqual(
            (self.skinEditor.widthField.value(), self.skinEditor.heightField.value()), (82, 91)
        )
        self.phoneFace.undo()
        self.assertIn("display", self.phoneFace.zones)
        self.phoneFace.undo()
        self.assertEqual(self.phoneFace.skinSize, (82, 100))

    def testSaveReloadAndExportByModelAndSlide(self):
        self.studioWindow.skin.trigger()
        self.skinEditor.widthField.setValue(88)
        self.skinEditor.heightField.setValue(107)
        path = self.root / "saved.skin.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            self.skinEditor.export()
        self.studioWindow.view.setCurrentText("Media")
        self.assertEqual(self.phoneFace.skinSize, (100, 100))
        self.skinEditor.widthField.setValue(102)
        self.choose("RM-320")
        self.assertEqual(self.phoneFace.skinSize, (100, 100))
        self.choose("RM-38")
        self.assertEqual(self.phoneFace.skinSize, (88, 107))
        self.studioWindow.view.setCurrentText("Media")
        self.assertEqual(self.phoneFace.skinSize, (102, 100))
        with (
            patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")),
            patch.object(self.skinEditor, "confirm", return_value=True),
        ):
            self.skinEditor.openFile()
        self.assertEqual(self.phoneFace.skinSize, (88, 107))
        self.assertEqual(loadSkin(self.skinEditor.skinfile, withSize=True)[2], (88, 107))

    def testLegacySkinKeepsImageAndMapUntilEdited(self):
        path = self.studioWindow.phone.skin
        self.skinEditor.write(path)
        saved = json.loads(path.read_text())
        saved.pop("size")
        path.write_text(json.dumps(saved))
        previous = path.read_bytes()
        self.choose("RM-320")
        self.choose("RM-38")
        self.assertEqual(self.phoneFace.skinSize, (100, 100))
        self.assertEqual(self.phoneFace.zones, saved["zones"])
        self.assertEqual(path.read_bytes(), previous)
        for size in ([0, 100], [100, 999], [True, 100], ["90", 80], [80], None):
            saved["size"] = size
            path.write_text(json.dumps(saved))
            with self.assertRaises(ValueError):
                loadSkin(path, withSize=True)

    def testResizedPhotosAndRotatedHitboxesUseTheSameGeometry(self):
        for phoneIndex, phone in enumerate(PHONES):
            self.studioWindow.list.setCurrentRow(phoneIndex)
            for view in VIEWS.get(phone.code, ("Keypad",)):
                self.studioWindow.view.setCurrentText(view)
                with self.subTest(phone=phone.code, view=view):
                    self.phoneFace.skinSize = (132, 81)
                    self.assertLessEqual(
                        self.phoneFace.skinBounds().width(), self.phoneFace.width()
                    )
                    self.assertLessEqual(
                        self.phoneFace.skinBounds().height(), self.phoneFace.height()
                    )
                    position = [0.26, 0.61]
                    mapped = self.phoneFace.normal(self.phoneFace.local(position))
                    self.assertAlmostEqual(mapped[0], position[0])
                    self.assertAlmostEqual(mapped[1], position[1])
                    lcd = self.phoneFace.points(self.phoneFace.zones["display"]).boundingRect()
                    self.assertEqual(self.phoneFace.hit(lcd.center()), "display")
                    self.assertTrue(
                        all(
                            0 <= coordinate <= 1
                            for vertices in self.phoneFace.zones.values()
                            for vertex in vertices
                            for coordinate in vertex
                        )
                    )
                    if "f6" in self.phoneFace.zones:
                        confirmCenter = (
                            self.phoneFace.points(self.phoneFace.zones["f6"])
                            .boundingRect()
                            .center()
                        )
                        self.assertEqual(self.phoneFace.hit(confirmCenter), "f6")

    def testTouchCoordinatesStillUseTheRenderedScreen(self):
        self.choose("RM-356")
        self.phoneFace.skinSize = (138, 70)
        self.phoneFace.frame = QImage(360, 640, QImage.Format_RGB32)
        screen = self.phoneFace.frameRect(
            self.phoneFace.points(self.phoneFace.zones["display"]).boundingRect()
        )
        self.assertAlmostEqual(screen.width() / screen.height(), 360 / 640)
        received = []

        def recordTouchCoordinates(*args):
            return received.append(args)

        self.phoneFace.touch.connect(recordTouchCoordinates)
        self.phoneFace.sendTouch(screen.center(), True)
        self.assertEqual(received, [(16384, 16384, True)])

    def testInspectorScrollsAtMinimumWindowHeight(self):
        self.studioWindow.resize(900, 582)
        self.studioWindow.skin.trigger()
        self.app.processEvents()
        self.assertGreater(self.skinEditor.verticalScrollBar().maximum(), 0)
        self.assertTrue(self.skinEditor.widthField.isVisible())
        self.assertTrue(self.skinEditor.heightField.isVisible())
