from itertools import combinations
from unittest import TestCase, skipUnless
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPolygonF

from studio.devices import PHONES, ROOT
from studio.keymap import KEYS
from studio.templates import _TEMPLATES, template_for


PHOTOS = ROOT.parent / "phone-images"
MODELS = {phone.code: phone for phone in PHONES}


def mapped(digest, code):
    # Test the templates without distributing any source photos.
    with patch("studio.templates.file_digest") as read_hash:
        read_hash.return_value.hexdigest.return_value = digest
        return template_for(__file__, MODELS[code])


class Templates(TestCase):
    def test_require_exact_image_and_model(self):
        self.assertIsNone(template_for(__file__, MODELS["NHL-10"]))
        self.assertIsNone(template_for(ROOT / "missing-photo.png", MODELS["RM-159"]))
        for digest, (code, _, _, _) in _TEMPLATES.items():
            self.assertIsNone(mapped(digest, "RM-320" if code != "RM-320" else "RM-159"))
            first = mapped(digest, code)
            first["display"][0][0] = 0
            self.assertGreater(mapped(digest, code)["display"][0][0], 0)

    def test_valid_editable_zones_without_overlap(self):
        for digest, (code, w, h, _) in _TEMPLATES.items():
            with self.subTest(digest=digest):
                zones = mapped(digest, code)
                self.assertLessEqual(zones.keys(), KEYS.keys())
                (a,b), (c,d), (e,f), (g,i) = zones["display"]
                self.assertEqual((a,b,c,f), (g,d,e,i))
                self.assertLess(a,c)
                self.assertLess(b,f)
                polys = {}
                for name, points in zones.items():
                    self.assertTrue(3 <= len(points) <= 128)
                    self.assertTrue(all(0 <= v <= 1 for p in points for v in p))
                    polys[name] = QPolygonF([QPointF(x*w,y*h) for x,y in points])
                    self.assertFalse(polys[name].boundingRect().isEmpty())
                for a,b in combinations(polys,2):
                    self.assertTrue(polys[a].intersected(polys[b]).isEmpty(), (a,b))

    def test_front_legends_and_slider_states(self):
        samples = {
            "5f67bf0e": {"f6": (201,502), "f8": (133,500), "multimedia": (270,500)},
            "8b73572c": {"1": (277,946), "f10": (520,1098), "edit": (301,837),
                         "f7": (579,758), "f8": (292,792), "f6": (400,795)},
            "8b1ee4fd": {"f6": (399,782), "f8": (166,765), "backspace": (630,747),
                         "edit": (186,862), "f9": (284,1008), "6": (546,889)},
            "ea46a695": {"f6": (399,775), "f3": (540,820), "f5": (252,737),
                         "f9": (292,1066), "5": (387,980), "3": (510,928)},
            "49b4501a": {"prev": (289,247), "stop": (363,245), "play": (438,245),
                         "next": (511,247), "multimedia": (486,943), "f6": (396,945)},
            "0f02f08c": {"f6": (397,908), "f2": (240,969), "f8": (300,907)},
        }
        for digest, (code, w, h, _) in _TEMPLATES.items():
            with self.subTest(digest=digest):
                zones = mapped(digest, code)
                checks = samples[digest[:8]]
                for key, (x,y) in checks.items():
                    shape = QPolygonF([QPointF(u*w,v*h) for u,v in zones[key]])
                    self.assertTrue(shape.containsPoint(QPointF(x,y), Qt.OddEvenFill), key)
                has_digits = "f9" in checks or "f10" in checks
                for key in (*"0123456789","f9","f10"):
                    self.assertEqual(key in zones, has_digits)
                for key in ("prev","stop","play","next"):
                    self.assertEqual(key in zones, key in checks)
                if code != "NHL-10":
                    self.assertLessEqual({"f11","f12","gallery","f15","f16"}, zones.keys())

    @skipUnless(PHOTOS.is_dir(), "Local photos are optional")
    def test_original_pngs(self):
        for prefix, code in (("02e3c19b","RM-320"), ("22450867","RM-320"),
                             ("327e0d08","NHL-10"), ("440022ee","RM-159"),
                             ("a194ce86","RM-159"), ("a85e1959","RM-159")):
            path = next(PHOTOS.glob(prefix+"*.png"), None)
            if path:
                self.assertIsNotNone(template_for(path, MODELS[code]), prefix)
