from itertools import combinations
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPolygonF

from studio.devices import PHONES
from studio.keymap import KEYS
from studio.library import ORIGINALS, PHOTOS
from studio.originals import _LAYOUTS, originalsTemplateFor

MODELS = {phone.code: phone for phone in PHONES}
HITS = {
    "3250-keypad": (
        "RM-38",
        25,
        {
            "display": (410, 475),
            "f8": (260, 742),
            "edit": (557, 770),
            "backspace": (556, 719),
            "f5": (321, 720),
            "f7": (498, 720),
            "f2": (316, 768),
            "f3": (496, 770),
            "f6": (409, 745),
            "up": (409, 725),
            "right": (429, 745),
            "down": (409, 765),
            "left": (389, 745),
            "1": (271, 868),
            "5": (397, 919),
            "9": (513, 962),
            "f9": (272, 1009),
            "0": (398, 1009),
            "f10": (502, 1009),
        },
    ),
    "3250-media": (
        "RM-38",
        17,
        {
            "display": (410, 475),
            "f6": (406, 740),
            "prev": (278, 894),
            "play": (364, 894),
            "stop": (448, 894),
            "next": (533, 895),
        },
    ),
    "N73": (
        "RM-132",
        26,
        {
            "display": (399, 418),
            "f5": (282, 777),
            "f7": (519, 776),
            "f6": (400, 797),
            "f2": (280, 821),
            "f3": (518, 822),
            "f8": (225, 900),
            "multimedia": (571, 900),
            "edit": (228, 998),
            "backspace": (571, 997),
            "1": (283, 873),
            "5": (385, 930),
            "9": (517, 980),
            "0": (385, 1036),
            "f10": (505, 1034),
        },
    ),
    "5800-burgundy": (
        "RM-356",
        5,
        {
            "display": (404, 620),
            "multimedia": (537, 286),
            "f2": (289, 977),
            "f8": (404, 977),
            "f3": (516, 978),
        },
    ),
    "5800-silver": (
        "RM-356",
        5,
        {
            "display": (404, 620),
            "multimedia": (545, 267),
            "f2": (283, 984),
            "f8": (403, 985),
            "f3": (518, 985),
        },
    ),
}


class OriginalMaps(TestCase):
    def testControlCoverageAndHitAreas(self):
        for name, (code, count, hits) in HITS.items():
            with self.subTest(name=name), patch("studio.originals.file_digest") as readHash:
                readHash.return_value.hexdigest.return_value = _LAYOUTS[name][2]
                zones = originalsTemplateFor(__file__, MODELS[code])
                if code != "RM-38":
                    wrong = "RM-38"
                else:
                    wrong = "RM-132"
                self.assertIsNone(originalsTemplateFor(__file__, MODELS[wrong]))
                self.assertEqual(len(zones), count)
                self.assertLessEqual(zones.keys(), KEYS.keys())
                self.assertEqual(len(zones["display"]), 4)
                outlines = {}
                for key, points in zones.items():
                    self.assertTrue(
                        all(0 <= coordinate <= 1 for vertex in points for coordinate in vertex), key
                    )
                    outlines[key] = QPolygonF(
                        [
                            QPointF(positionX * 800, positionY * 1200)
                            for positionX, positionY in points
                        ]
                    )
                    self.assertFalse(outlines[key].boundingRect().isEmpty(), key)
                for key, hitPosition in hits.items():
                    self.assertTrue(
                        outlines[key].containsPoint(QPointF(*hitPosition), Qt.OddEvenFill), key
                    )
                for firstOutline, secondOutline in combinations(outlines, 2):
                    self.assertTrue(
                        outlines[firstOutline].intersected(outlines[secondOutline]).isEmpty(),
                        (firstOutline, secondOutline),
                    )

    def testOriginalLibraryFilesIfPresent(self):
        self.assertEqual(_LAYOUTS.keys(), HITS.keys())
        for name, (code, _, _) in HITS.items():
            path = PHOTOS / ORIGINALS[name]
            if path.exists():
                self.assertIsNotNone(originalsTemplateFor(path, MODELS[code]), name)

    def testMissingOrUnrecognizedPhoto(self):
        self.assertIsNone(originalsTemplateFor(PHOTOS / "missing.png", MODELS["RM-38"]))
        self.assertIsNone(originalsTemplateFor(__file__, MODELS["RM-38"]))
