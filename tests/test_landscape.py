from itertools import combinations
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImageReader, QPolygonF

from studio.devices import PHONES, ROOT
from studio.keymap import supported
from studio.landscape import _LAYOUTS, landscapeTemplateFor

MODELS = {phone.code: phone for phone in PHONES}
# Physical legends in each independent source image, in the order below.
KEYS = (
    "display",
    "up",
    "right",
    "down",
    "left",
    "f6",
    "f5",
    "f7",
    "f2",
    "f3",
    "f8",
    "backspace",
    "edit",
    *"123456789",
    "f9",
    "0",
    "f10",
)
SAMPLES = {
    "662b017b": (
        "Interfaz/N-Gage.png",
        "NEM-4",
        [
            (770, 450),
            (303, 344),
            (374, 412),
            (303, 483),
            (232, 412),
            (303, 412),
            (436, 754),
            (1101, 754),
            (388, 260),
            (1144, 262),
            (400, 596),
            (360, 764),
            (1185, 758),
            (1115, 360),
            (1211, 343),
            (1314, 331),
            (1123, 450),
            (1232, 446),
            (1334, 439),
            (1116, 543),
            (1228, 548),
            (1335, 553),
            (1120, 632),
            (1220, 653),
            (1315, 665),
            (192, 629),
            (297, 613),
        ],
    ),
    "3f251305": (
        "Interfaz/N-Gage-QD.png",
        "RH-29",
        [
            (760, 495),
            (319, 342),
            (386, 408),
            (319, 478),
            (251, 408),
            (422, 551),
            (402, 737),
            (1120, 737),
            (330, 760),
            (1180, 767),
            (337, 657),
            (1180, 240),
            (1121, 265),
            (1104, 340),
            (1186, 324),
            (1271, 312),
            (1118, 438),
            (1227, 426),
            (1329, 427),
            (1122, 534),
            (1228, 542),
            (1335, 547),
            (1108, 634),
            (1199, 641),
            (1296, 655),
        ],
    ),
    "8b79c508": (
        "e86fb65c-be7c-4e08-9272-480848f40684_2xlarge.png",
        "NEM-4",
        [
            (600, 366),
            (258, 268),
            (310, 319),
            (259, 373),
            (205, 320),
            (259, 320),
            (355, 573),
            (857, 569),
            (323, 207),
            (877, 209),
            (329, 455),
            (301, 584),
            (907, 578),
            (857, 280),
            (927, 269),
            (1000, 259),
            (861, 346),
            (944, 344),
            (1016, 339),
            (858, 417),
            (940, 421),
            (1018, 425),
            (862, 484),
            (931, 496),
            (1003, 508),
            (177, 485),
            (255, 473),
        ],
    ),
    "375c84cc": (
        "fc1216df-6be8-45c8-a0e1-5a238c1c8231_2xlarge.png",
        "RH-29",
        [
            (595, 398),
            (311, 297),
            (355, 341),
            (312, 383),
            (268, 342),
            (377, 431),
            (364, 550),
            (827, 548),
            (320, 568),
            (867, 569),
            (321, 502),
            (864, 230),
            (827, 245),
            (813, 296),
            (866, 285),
            (925, 275),
            (825, 358),
            (893, 350),
            (961, 346),
            (826, 420),
            (898, 424),
            (966, 426),
            (818, 485),
            (878, 488),
            (940, 496),
        ],
    ),
}


class LandscapeMaps(TestCase):
    def testAllLegendsAndNoOverlap(self):
        for digest, (_, width, height, _, _) in _LAYOUTS.items():
            name, code, samples = SAMPLES[digest[:8]]
            phone = MODELS[code]
            with self.subTest(name=name), patch("studio.landscape.file_digest") as readHash:
                readHash.return_value.hexdigest.return_value = digest
                zones = landscapeTemplateFor(__file__, phone)
                if code == "RH-29":
                    other = MODELS["NEM-4"]
                else:
                    other = MODELS["RH-29"]
                self.assertIsNone(landscapeTemplateFor(__file__, other))
                if code == "NEM-4":
                    extraKeys = ("music", "radio")
                else:
                    extraKeys = ()
                keys = KEYS + extraKeys
                self.assertEqual(zones.keys(), set(keys))
                self.assertEqual(len(zones["display"]), 4)
                outlines = {}
                for key, sample in zip(keys, samples, strict=True):
                    self.assertTrue(supported(phone, key), key)
                    points = zones[key]
                    self.assertTrue(
                        all(0 <= coordinate <= 1 for vertex in points for coordinate in vertex), key
                    )
                    shape = QPolygonF(
                        [
                            QPointF(positionX * width, positionY * height)
                            for positionX, positionY in points
                        ]
                    )
                    self.assertTrue(shape.containsPoint(QPointF(*sample), Qt.OddEvenFill), key)
                    outlines[key] = shape
                for firstOutline, secondOutline in combinations(outlines, 2):
                    self.assertTrue(
                        outlines[firstOutline].intersected(outlines[secondOutline]).isEmpty(),
                        (firstOutline, secondOutline),
                    )
                zones["display"][0][0] = 0
                self.assertGreater(landscapeTemplateFor(__file__, phone)["display"][0][0], 0)

    def testLocalPhotosWhenInstalled(self):
        for digest, (_, width, height, _, _) in _LAYOUTS.items():
            name, code, _ = SAMPLES[digest[:8]]
            path = ROOT.parent / "phone-images" / name
            if path.is_file():
                size = QImageReader(str(path)).size()
                self.assertEqual((size.width(), size.height()), (width, height))
                self.assertIsNotNone(landscapeTemplateFor(path, MODELS[code]), name)

    def testUnknownOrMissingPhoto(self):
        self.assertIsNone(landscapeTemplateFor(__file__, MODELS["NEM-4"]))
        self.assertIsNone(landscapeTemplateFor(ROOT / "missing.png", MODELS["RH-29"]))
