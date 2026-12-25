"""Gallery and editing checks. The host camera and firmware are not used."""

from dataclasses import replace
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication

from app import Studio
from studio.devices import DEFAULT_PHONE, PHONES
from studio.library import (
    BUNDLED_SKINS,
    DEFAULTS,
    ORIGINALS,
    PHOTOS,
    VIEWS,
    Library,
    catalog,
    defaultPhoto,
    mainView,
    preferred,
    readPhoto,
    regions,
)
from studio.skins import KEYS, loadSkin, makePolygon


class LibraryTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def testAllBundledSkinsWorkWithoutExternalPhotos(self):
        phones = {phone.code: phone for phone in PHONES if phone.code in DEFAULTS}
        self.assertEqual(phones.keys(), DEFAULTS.keys())
        with TemporaryDirectory() as root, patch("studio.library.PHOTOS", Path(root)):
            expected = {"3650-yellow", "5800-silver"}
            for phone in phones.values():
                for view in VIEWS.get(phone.code, ("Keypad",)):
                    with self.subTest(model=phone.code, view=view):
                        name = preferred(phone, view)
                        expected.add(name)
                        path, zones = defaultPhoto(phone, view)
                        self.assertEqual(path, BUNDLED_SKINS / (name + ".png"))
                        image, mapped = readPhoto(path, zones)
                        self.assertFalse(image.isNull())
                        self.assertIn("display", mapped)
                        self.assertTrue(
                            all(
                                0 <= coordinate <= 1
                                for vertices in mapped.values()
                                for point in vertices
                                for coordinate in point
                            )
                        )
                        if phone.code == "RM-38":
                            lcd = makePolygon(mapped["display"]).boundingRect()
                            ratio = lcd.width() * image.width() / (lcd.height() * image.height())
                            self.assertAlmostEqual(ratio, 176 / 208, delta=0.002)
            items = catalog(DEFAULT_PHONE, "Keypad")
            self.assertCountEqual([name for _, _, name, _ in items], expected)
            self.assertEqual(items[0][2], "N95-8GB-keypad")
            for name, code in [("3650-yellow", "NHL-8"), ("5800-silver", "RM-356")]:
                self.assertIn("display", regions(BUNDLED_SKINS / (name + ".png"), phones[code]))

    def testCustomProfilesReuseArtworkAndKeepPrivateSkinPaths(self):
        with TemporaryDirectory() as root, patch("studio.library.PHOTOS", Path(root)):
            for base in PHONES:
                if base.template:
                    continue
                clone = replace(base, title="New phone", code="RM-9999", template=base)
                self.assertNotEqual(base.skin, clone.skin)
                self.assertEqual(mainView(base), mainView(clone))
                for view in VIEWS.get(base.code, ("Keypad",)):
                    with self.subTest(model=base.code, view=view):
                        path, zones = defaultPhoto(base, view)
                        self.assertEqual(defaultPhoto(clone, view), (path, zones))
                        self.assertEqual(catalog(clone, view)[0][-1], path)

    def testSavedSkinTakesPriorityOverBundledArtwork(self):
        with (
            TemporaryDirectory() as root,
            patch("studio.devices.DATA", Path(root)),
            patch("studio.library.PHOTOS", Path(root) / "no-photos"),
        ):
            window = Studio()
            window.list.setCurrentRow(PHONES.index(DEFAULT_PHONE))
            self.addCleanup(window.close)
            window.skin.trigger()
            self.assertTrue(window.editor.hasPhoto)
            window.editor.pick("5")
            window.face.removeZone()
            self.assertNotIn("5", loadSkin(window.editor.skinfile)[1])
            window.view.setCurrentText("Media")
            self.assertIn("play", window.face.zones)
            window.view.setCurrentText("Keypad")
            self.assertNotIn("5", window.face.zones)
            self.assertIn("5", defaultPhoto(DEFAULT_PHONE, "Keypad")[1])

    def testCatalogNamedArtwork(self):
        names = {
            preferred(candidatePhone, viewName): candidatePhone
            for candidatePhone in PHONES
            for viewName in VIEWS.get(candidatePhone.code, ("Keypad",))
        }
        names["3650-yellow"] = names["3650-blue"]
        names["5800-silver"] = names["5800-burgundy"]
        self.assertEqual(set(names) - {None}, {*ORIGINALS, "N95-8GB-media"})
        for _, kind, name, path in catalog(DEFAULT_PHONE, "Keypad"):
            if name not in names:
                continue
            with self.subTest(name=name, kind=kind):
                zones = regions(path, names[name])
                self.assertIsNotNone(zones)
                self.assertIn("display", zones)
                self.assertLessEqual(zones.keys(), KEYS.keys())
                for key, points in zones.items():
                    self.assertTrue(3 <= len(points) <= 128)
                    self.assertTrue(
                        all(0 <= coordinate <= 1 for vertex in points for coordinate in vertex), key
                    )
                for firstZone, secondZone in combinations(zones, 2):
                    self.assertTrue(
                        makePolygon(zones[firstZone])
                        .intersected(makePolygon(zones[secondZone]))
                        .isEmpty(),
                        (firstZone, secondZone),
                    )

    def testN958gbLandscapeMediaButtons(self):
        with (
            TemporaryDirectory() as root,
            patch("studio.devices.DATA", Path(root)),
            patch("studio.library.PHOTOS", Path(root)),
        ):
            window = Studio()
            window.list.setCurrentRow(PHONES.index(DEFAULT_PHONE))
            self.addCleanup(window.close)
            window.view.setCurrentText("Media")
            face = window.face
            self.assertEqual(face.quarters(), 3)
            face.resize(960, 720)
            frame = face.skinBounds()
            # Centers measured on the 1536 by 1024 landscape artwork.
            for positionX, positionY, key in [
                (128, 335, "next"),
                (124, 455, "play"),
                (123, 574, "stop"),
                (128, 694, "prev"),
                (700, 500, "display"),
                (1270, 512, "f6"),
                (50, 455, ""),
            ]:
                point = QPointF(
                    frame.x() + positionX * frame.width() / 1536,
                    frame.y() + positionY * frame.height() / 1024,
                )
                self.assertEqual(face.hit(point), key)

    def testMediaSavedSeparatelyAndReopened(self):
        path = BUNDLED_SKINS / "N95-8GB-media.png"
        with TemporaryDirectory() as root, patch("studio.devices.DATA", Path(root)):
            window = Studio()
            window.list.setCurrentRow(PHONES.index(DEFAULT_PHONE))
            self.addCleanup(window.close)
            window.skin.trigger()
            window.editor.installPhoto(path)
            self.assertEqual(window.view.currentText(), "Media")
            self.assertFalse(window.phone.skin.exists())
            self.assertTrue(window.editor.skinfile.exists())
            window.editor.pick("stop")
            window.face.removeZone()
            self.assertNotIn("stop", loadSkin(window.editor.skinfile)[1])
            window.close()
            reopened = Studio()
            self.addCleanup(reopened.close)
            reopened.view.setCurrentText("Media")
            self.assertNotIn("stop", reopened.face.zones)
            self.assertIn("next", reopened.face.zones)
            reopened.view.setCurrentText("Keypad")
            self.assertIn("1", reopened.face.zones)

    def testLibrarySelection(self):
        dialogWindow = Library(None, DEFAULT_PHONE, "Keypad")
        self.addCleanup(dialogWindow.close)
        dialogWindow.setAttribute(Qt.WA_DontShowOnScreen)
        dialogWindow.show()
        self.app.processEvents()
        self.assertEqual(dialogWindow.path.name, "N95-8GB-keypad.png")
        self.assertIn("editable", dialogWindow.status.text())
        if (PHOTOS / ORIGINALS["N95-8GB-keypad"]).exists():
            dialogWindow.source.setCurrentText("Original")
            self.assertEqual(dialogWindow.path.name, ORIGINALS["N95-8GB-keypad"])
            self.assertIn("editable", dialogWindow.status.text())
        dialogWindow.source.setCurrentText("Interfaz")
        self.assertEqual(dialogWindow.path.name, "N95-8GB-keypad.png")
