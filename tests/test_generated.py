from itertools import combinations
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPolygonF

from studio.devices import PHONES, ROOT
from studio.generated import generated_template_for, _LAYOUTS
from studio.keymap import KEYS


MODELS = {ph.code: ph for ph in PHONES}
CLAIMS = {
    "4b05ed53": ("N95-8GB-media", "RM-320", {"f6": (512,1270), "play": (569,124),
                                            "next": (689,128), "prev": (330,128), "stop": (450,123)}),
    # Artwork, model code and the physical centers of selected legends.
    "5fb6229f": ("6600", "NHL-10", {"f6": (512,1000), "edit": (239,1104),
                                  "9": (683,1214), "0": (487,1317)}),
    "72af300f": ("5800-burgundy", "RM-356", {"display": (511,775), "f8": (511,1343),
                                            "multimedia": (733,242)}),
    "df06a50d": ("5800-silver", "RM-356", {"display": (512,776), "f3": (692,1325),
                                          "multimedia": (719,263)}),
    "8ad7674e": ("N95-8GB-closed", "RM-320", {"f6": (512,1282), "edit": (356,1349)}),
    "00c30b7b": ("N95-8GB-keypad", "RM-320", {"f2": (285,1051), "7": (356,1343)}),
    "8a30da73": ("N95-closed", "RM-159", {"f8": (345,1238), "backspace": (648,1352)}),
    "ab685305": ("N95-keypad", "RM-159", {"f6": (511,984), "f10": (670,1391)}),
    "797a4df6": ("N95-media", "RM-159", {"prev": (330,195), "play": (573,191),
                                       "next": (693,194), "stop": (451,191)}),
    "f65e7593": ("N73", "RM-132", {"multimedia": (732,1154), "f8": (291,1154),
                                  "backspace": (732,1280), "0": (492,1327)}),
    "488447e7": ("3250-keypad", "RM-38", {"f2": (374,950), "f6": (512,916),
                                          "f9": (301,1324), "9": (654,1252)}),
    "78a278cf": ("3250-media", "RM-38", {"prev": (323,1194), "play": (451,1194),
                                         "stop": (577,1194), "next": (705,1194)}),
}


class GeneratedMaps(TestCase):
    def test_artwork_hits_and_model_matching(self):
        for digest in _LAYOUTS:
            name, code, hits = CLAIMS[digest[:8]]
            with self.subTest(name=name), patch("studio.generated.file_digest") as read_hash:
                read_hash.return_value.hexdigest.return_value = digest
                zones = generated_template_for(__file__, MODELS[code])
                self.assertIsNone(generated_template_for(__file__, MODELS["RM-84"]))
                if name == "N95-media":
                    self.assertEqual(zones, generated_template_for(__file__, MODELS["RM-320"]))
                self.assertLessEqual(zones.keys(), KEYS.keys())
                self.assertEqual(len(zones["display"]), 4)
                outlines = {}
                for key, pts in zones.items():
                    self.assertTrue(all(0 <= v <= 1 for p in pts for v in p), key)
                    outlines[key] = QPolygonF([QPointF(x*1024,y*1536) for x,y in pts])
                    self.assertFalse(outlines[key].boundingRect().isEmpty())
                for key, xy in hits.items():
                    self.assertTrue(outlines[key].containsPoint(QPointF(*xy), Qt.OddEvenFill), key)
                for a,b in combinations(outlines,2):
                    self.assertTrue(outlines[a].intersected(outlines[b]).isEmpty(), (a,b))

    def test_unknown_artwork_is_ignored(self):
        self.assertIsNone(generated_template_for(__file__, MODELS["RM-159"]))

    def test_local_files_if_present(self):
        for name, code, _ in CLAIMS.values():
            path = ROOT.parent / "phone-images" / "Interfaz" / (name+".png")
            if path.exists():
                self.assertIsNotNone(generated_template_for(path, MODELS[code]), name)
