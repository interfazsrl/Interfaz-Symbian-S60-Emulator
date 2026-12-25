from itertools import combinations
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPolygonF

from studio.devices import PHONES, ROOT
from studio.generated import _LAYOUTS, generatedTemplateFor
from studio.keymap import KEYS

MODELS = {candidatePhone.code: candidatePhone for candidatePhone in PHONES}
CLAIMS = {
    "4b05ed53": (
        "N95-8GB-media",
        "RM-320",
        {
            "f6": (512, 1270),
            "play": (569, 124),
            "next": (689, 128),
            "prev": (330, 128),
            "stop": (450, 123),
        },
    ),
    # Artwork, model code and the physical centers of selected legends.
    "5fb6229f": (
        "6600",
        "NHL-10",
        {"f6": (512, 1000), "edit": (239, 1104), "9": (683, 1214), "0": (487, 1317)},
    ),
    "72af300f": (
        "5800-burgundy",
        "RM-356",
        {"display": (511, 775), "f8": (511, 1343), "multimedia": (733, 242)},
    ),
    "df06a50d": (
        "5800-silver",
        "RM-356",
        {"display": (512, 776), "f3": (692, 1325), "multimedia": (719, 263)},
    ),
    "8ad7674e": ("N95-8GB-closed", "RM-320", {"f6": (512, 1282), "edit": (356, 1349)}),
    "00c30b7b": ("N95-8GB-keypad", "RM-320", {"f2": (285, 1051), "7": (356, 1343)}),
    "8a30da73": ("N95-closed", "RM-159", {"f8": (345, 1238), "backspace": (648, 1352)}),
    "ab685305": ("N95-keypad", "RM-159", {"f6": (511, 984), "f10": (670, 1391)}),
    "797a4df6": (
        "N95-media",
        "RM-159",
        {"prev": (330, 195), "play": (573, 191), "next": (693, 194), "stop": (451, 191)},
    ),
    "f65e7593": (
        "N73",
        "RM-132",
        {"multimedia": (732, 1154), "f8": (291, 1154), "backspace": (732, 1280), "0": (492, 1327)},
    ),
    "488447e7": (
        "3250-keypad",
        "RM-38",
        {"f2": (374, 950), "f6": (512, 916), "f9": (301, 1324), "9": (654, 1252)},
    ),
    "78a278cf": (
        "3250-media",
        "RM-38",
        {"prev": (323, 1194), "play": (451, 1194), "stop": (577, 1194), "next": (705, 1194)},
    ),
}


class GeneratedMaps(TestCase):
    def testArtworkHitsAndModelMatching(self):
        for digest in _LAYOUTS:
            name, code, hits = CLAIMS[digest[:8]]
            with self.subTest(name=name), patch("studio.generated.file_digest") as readHash:
                readHash.return_value.hexdigest.return_value = digest
                zones = generatedTemplateFor(__file__, MODELS[code])
                self.assertIsNone(generatedTemplateFor(__file__, MODELS["RM-84"]))
                if name == "N95-media":
                    self.assertEqual(zones, generatedTemplateFor(__file__, MODELS["RM-320"]))
                self.assertLessEqual(zones.keys(), KEYS.keys())
                self.assertEqual(len(zones["display"]), 4)
                outlines = {}
                for key, vertices in zones.items():
                    self.assertTrue(
                        all(0 <= coordinate <= 1 for vertex in vertices for coordinate in vertex),
                        key,
                    )
                    outlines[key] = QPolygonF(
                        [
                            QPointF(positionX * 1024, positionY * 1536)
                            for positionX, positionY in vertices
                        ]
                    )
                    self.assertFalse(outlines[key].boundingRect().isEmpty())
                for key, hitPosition in hits.items():
                    self.assertTrue(
                        outlines[key].containsPoint(QPointF(*hitPosition), Qt.OddEvenFill), key
                    )
                for firstOutline, secondOutline in combinations(outlines, 2):
                    self.assertTrue(
                        outlines[firstOutline].intersected(outlines[secondOutline]).isEmpty(),
                        (firstOutline, secondOutline),
                    )

    def testUnknownArtworkIsIgnored(self):
        self.assertIsNone(generatedTemplateFor(__file__, MODELS["RM-159"]))

    def testLocalFilesIfPresent(self):
        for name, code, _ in CLAIMS.values():
            path = ROOT.parent / "phone-images" / "Interfaz" / (name + ".png")
            if path.exists():
                self.assertIsNotNone(generatedTemplateFor(path, MODELS[code]), name)
