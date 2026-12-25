from itertools import combinations
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPolygonF

from studio.classic import _VIEWS, classicTemplateFor
from studio.devices import ROOT, Phone
from studio.keymap import KEYS

SAMPLES = {
    "1ae024d8": (
        "136f8e0e*.png",
        {
            "f6": (200, 409),
            "f2": (126, 384),
            "0": (247, 410),
            "f9": (167, 451),
            "1": (151, 409),
            "f8": (200, 484),
        },
    ),
    "8473f485": (
        "a5c6db5b*.png",
        {
            "f6": (400, 835),
            "5": (368, 1035),
            "7": (486, 1008),
            "9": (522, 892),
            "backspace": (564, 848),
        },
    ),
    "72283a5c": (
        "Interfaz/3650-blue.png",
        {"edit": (285, 1042), "up": (512, 969), "f10": (602, 1141), "8": (678, 1188)},
    ),
    "76d98625": (
        "Interfaz/3650-yellow.png",
        {"f5": (399, 924), "f7": (622, 923), "0": (649, 1056), "2": (340, 1127)},
    ),
    "6f480099": (
        "9e6a52cf*.png",
        {
            "f6": (396, 816),
            "f9": (272, 1025),
            "f8": (190, 886),
            "f3": (607, 811),
            "edit": (595, 951),
        },
    ),
    "b37f4a30": (
        "Interfaz/Nokia-white.png",
        {"5": (488, 1224), "0": (487, 1357), "f10": (679, 1316), "backspace": (779, 1142)},
    ),
}


class ClassicMaps(TestCase):
    def testArtwork(self):
        for digest, (title, width, *_) in _VIEWS.items():
            name, samples = SAMPLES[digest[:8]]
            phone = Phone(title, "test", "S60")
            if title == "3650":
                other = Phone("6630", "test", "S60")
            else:
                other = Phone("3650", "test", "S60")
            with self.subTest(name=name):
                with patch("studio.classic.file_digest") as readHash:
                    readHash.return_value.hexdigest.return_value = digest
                    zones = classicTemplateFor(__file__, phone)
                    self.assertIsNone(classicTemplateFor(__file__, other))
                self.assertEqual(len(zones), 25)
                self.assertLessEqual(zones.keys(), KEYS.keys())
                self.assertLessEqual(set("0123456789") | {"f9", "f10"}, zones.keys())
                polygons = {}
                for key, vertices in zones.items():
                    self.assertTrue(
                        all(0 <= coordinate <= 1 for vertex in vertices for coordinate in vertex)
                    )
                    polygons[key] = QPolygonF(
                        [
                            QPointF(positionX * width, positionY * width * 1.5)
                            for positionX, positionY in vertices
                        ]
                    )
                for firstZone, secondZone in combinations(zones, 2):
                    self.assertTrue(
                        polygons[firstZone].intersected(polygons[secondZone]).isEmpty(),
                        (firstZone, secondZone),
                    )
                for key, vertex in samples.items():
                    self.assertTrue(
                        polygons[key].containsPoint(QPointF(*vertex), Qt.OddEvenFill), key
                    )
                for image in (ROOT.parent / "phone-images").glob(name):
                    self.assertEqual(classicTemplateFor(image, phone), zones)

    def testSkipUnknownArtwork(self):
        self.assertIsNone(classicTemplateFor(__file__, Phone("3650", "test", "S60")))
