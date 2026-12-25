"""N70 front photos and input handling, without needing a ROM."""

from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from studio.canvas import Face
from studio.devices import DEFAULT_PHONE, PHONES
from studio.keymap import qcode
from studio.library import ORIGINALS, PHOTOS, catalog, defaultPhoto, regions
from studio.n70 import _MAPS
from studio.skins import readImg

N70 = next(candidatePhone for candidatePhone in PHONES if candidatePhone.code == "RM-84")
ACTIONS = (
    "display",
    "f5",
    "f7",
    "f2",
    "f3",
    "f6",
    "left",
    "right",
    "up",
    "down",
    "f8",
    "edit",
    "multimedia",
    "backspace",
    "f16",
    "1",
    "2",
    "3",
    "4",
    "5",
    "6",
    "7",
    "8",
    "9",
    "f9",
    "0",
    "f10",
)
HITS = {
    481: [
        (246, 322),
        (161, 522),
        (334, 522),
        (162, 559),
        (334, 559),
        (249, 540),
        (221, 539),
        (277, 539),
        (249, 514),
        (249, 565),
        (140, 605),
        (142, 663),
        (359, 603),
        (358, 660),
        (407, 538),
        *[
            (positionX, positionY)
            for positionY in (593, 625, 658, 689)
            for positionX in (185, 249, 313)
        ],
    ],
    972: [
        (490, 650),
        (285, 1050),
        (680, 1050),
        (292, 1148),
        (670, 1148),
        (488, 1101),
        (426, 1101),
        (547, 1101),
        (486, 1050),
        (486, 1153),
        (242, 1250),
        (241, 1385),
        (733, 1244),
        (730, 1381),
        (851, 1103),
        *[
            (positionX, positionY)
            for positionY in (1220, 1297, 1371, 1446)
            for positionX in (335, 487, 631)
        ],
    ],
}


class TestN70(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def testHotspots(self):
        for digest, (width, height, _) in _MAPS.items():
            with patch("studio.n70.file_digest") as fileHash:
                fileHash.return_value.hexdigest.return_value = digest
                zones = regions(__file__, N70)
                self.assertEqual(set(ACTIONS), set(zones))
                face = Face()
                face.resize(530, 800)
                from PySide6.QtGui import QImage

                face.load(QImage(width, height, QImage.Format_RGB32), zones)
                pressed = []

                def recordPressedKey(keyCode, down):
                    return pressed.append((keyCode, down))

                face.key.connect(recordPressedKey)
                for key, (positionX, positionY) in zip(ACTIONS, HITS[width], strict=True):
                    localPosition = face.local((positionX / width, positionY / height))
                    self.assertEqual(face.hit(localPosition), key)
                    if key == "display":
                        continue
                    QTest.mouseClick(face, Qt.LeftButton, pos=localPosition.toPoint())
                    self.assertEqual(pressed[-2:], [(key, True), (key, False)])
                    self.assertIsNotNone(qcode(N70, key))
                face.close()

    def testGalleryAndDefaults(self):
        path = defaultPhoto(N70, "Keypad")[0]
        self.assertEqual(path.name, "N70.png")
        choices = [item for item in catalog(N70, "Keypad") if item[2] == "N70"]
        self.assertEqual(choices[0][3], path)
        if (PHOTOS / ORIGINALS["N70"]).is_file():
            self.assertEqual(len(choices), 2)
        for _, kind, _, source in choices:
            image = readImg(source)
            self.assertIn(image.width(), HITS)
            self.assertIsNone(regions(source, DEFAULT_PHONE))
            if kind == "Interfaz":
                self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
                # The generated surface has slight alpha dithering.
                self.assertGreaterEqual(image.pixelColor(480, 600).alpha(), 250)

    def testSpecialKeys(self):
        self.assertEqual(qcode(N70, "multimedia"), "f11")
        self.assertEqual(qcode(N70, "f16"), "f10")
        self.assertEqual(qcode(N70, "edit"), "f6")
        self.assertEqual(qcode(N70, "backspace"), "backspace")
