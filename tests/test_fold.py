"""Check the installed N93 artwork against the visible controls on each flip."""

from unittest import TestCase

from PySide6.QtCore import QPointF, Qt

from studio.devices import PHONES
from studio.fold import foldView
from studio.library import VIEWS, defaultPhoto, readPhoto
from studio.skins import makePolygon


class N93Skins(TestCase):
    def testFlipViewsAndPrintedKeys(self):
        phone = next(candidatePhone for candidatePhone in PHONES if candidatePhone.code == "RM-55")
        samples = {
            "Open": (
                "N93-open.png",
                {
                    "display": (360, 474),
                    "f6": (361, 1382),
                    "9": (496, 1853),
                    "display-right": (175, 129),
                    "display-left": (549, 129),
                    "up": (361, 1328),
                    "right": (415, 1382),
                    "down": (361, 1436),
                    "left": (307, 1382),
                    "f8": (311, 1522),
                    "f2": (217, 1425),
                    "f3": (503, 1425),
                },
            ),
            "Landscape": (
                "N93-landscape.png",
                {
                    "display": (880, 270),
                    "f6": (589, 681),
                    "9": (1064, 570),
                    "display-right": (1240, 127),
                    "display-left": (1240, 444),
                    "up": (589, 632),
                    "right": (638, 681),
                    "down": (589, 730),
                    "left": (540, 681),
                    "3": (869, 570),
                    "1": (869, 800),
                    "f10": (1121, 567),
                    "f9": (1121, 803),
                    "f8": (728, 727),
                    "backspace": (726, 556),
                },
            ),
            "Camera 90": (
                "N93-camera-90.png",
                {
                    "display": (480, 275),
                    "f16": (1037, 174),
                    "f6": (1083, 399),
                    "display-right": (154, 117),
                    "display-left": (154, 430),
                    "up": (1083, 361),
                    "right": (1120, 398),
                    "down": (1083, 435),
                    "left": (1046, 398),
                    "camera-mode": (1081, 493),
                    "flash": (1081, 542),
                    "zoom-in": (1037, 102),
                    "zoom-out": (1037, 246),
                },
            ),
        }
        self.assertEqual(tuple(samples), VIEWS[phone.code])
        for view, (name, keys) in samples.items():
            with self.subTest(view=view):
                chosen, zones = defaultPhoto(phone, view)
                self.assertEqual(chosen.name, name)
                self.assertEqual(foldView(chosen), view)
                image, zones = readPhoto(chosen, zones)
                for key, (positionX, positionY) in keys.items():
                    point = QPointF(positionX / image.width(), positionY / image.height())
                    hits = [
                        zoneName
                        for zoneName, shape in zones.items()
                        if makePolygon(shape).containsPoint(point, Qt.OddEvenFill)
                    ]
                    self.assertEqual(hits, [key], (view, positionX, positionY))
