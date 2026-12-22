from itertools import combinations
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPolygonF

from studio.classic import classic_template_for, _VIEWS
from studio.devices import Phone, ROOT
from studio.keymap import KEYS


SAMPLES = {
    "1ae024d8": ("136f8e0e*.png", {"f6": (200,409), "f2": (126,384), "0": (247,410),
                                "f9": (167,451), "1": (151,409), "f8": (200,484)}),
    "8473f485": ("a5c6db5b*.png", {"f6": (400,835), "5": (368,1035), "7": (486,1008),
                                "9": (522,892), "backspace": (564,848)}),
    "72283a5c": ("Interfaz/3650-blue.png", {"edit": (285,1042), "up": (512,969),
                                           "f10": (602,1141), "8": (678,1188)}),
    "76d98625": ("Interfaz/3650-yellow.png", {"f5": (399,924), "f7": (622,923),
                                             "0": (649,1056), "2": (340,1127)}),
    "6f480099": ("9e6a52cf*.png", {"f6": (396,816), "f9": (272,1025), "f8": (190,886),
                                "f3": (607,811), "edit": (595,951)}),
    "b37f4a30": ("Interfaz/Nokia-white.png", {"5": (488,1224), "0": (487,1357),
                                             "f10": (679,1316), "backspace": (779,1142)}),
}


class ClassicMaps(TestCase):
    def test_artwork(self):
        for digest, (title,width,*_) in _VIEWS.items():
            name, samples = SAMPLES[digest[:8]]
            phone = Phone(title, "test", "S60")
            other = Phone("6630" if title == "3650" else "3650", "test", "S60")
            with self.subTest(name=name):
                with patch("studio.classic.file_digest") as read_hash:
                    read_hash.return_value.hexdigest.return_value = digest
                    zones = classic_template_for(__file__, phone)
                    self.assertIsNone(classic_template_for(__file__, other))
                self.assertEqual(len(zones), 25)
                self.assertLessEqual(zones.keys(), KEYS.keys())
                self.assertLessEqual(set("0123456789") | {"f9","f10"}, zones.keys())
                polygons = {}
                for key, pts in zones.items():
                    self.assertTrue(all(0 <= v <= 1 for xy in pts for v in xy))
                    polygons[key] = QPolygonF([QPointF(x*width,y*width*1.5) for x,y in pts])
                for a,b in combinations(zones,2):
                    self.assertTrue(polygons[a].intersected(polygons[b]).isEmpty(), (a,b))
                for key, xy in samples.items():
                    self.assertTrue(polygons[key].containsPoint(QPointF(*xy), Qt.OddEvenFill), key)
                for image in (ROOT.parent / "phone-images").glob(name):
                    self.assertEqual(classic_template_for(image, phone), zones)

    def test_skip_unknown_artwork(self):
        self.assertIsNone(classic_template_for(__file__, Phone("3650","test","S60")))
