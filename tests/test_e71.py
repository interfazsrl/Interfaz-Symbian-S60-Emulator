"""E71 front panel hit testing with no saved skins or running emulator."""
from itertools import combinations
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QImageReader, QPolygonF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from studio.canvas import Face
from studio.devices import PHONES, ROOT
from studio.keyboard import keyboard_template_for
from studio.keymap import KEYS


E71 = next(p for p in PHONES if p.code == "RM-346")
E72 = next(p for p in PHONES if p.code == "RM-530")
DIGEST = "c5997f379c057c526b6b7e864a355c94d3806f4e56ee6e105644cba32176c04a"
WIDTH, HEIGHT = 937, 1678
# Centers of printed glyphs, independent of the traced key outlines.
LEGENDS = {
    "display": (472,500), "f5": (165,873), "f7": (772,874),
    "f2": (161,1009), "f3": (774,1010), "home": (222,938),
    "calendar": (315,938), "contacts": (627,939), "email": (720,938),
    "f6": (468,943), "left": (384,937), "right": (551,939),
    "up": (473,866), "down": (470,1017), "f11": (893,410),
    "voice": (889,553), "f12": (893,707),
    "fn": (144,1366), "shift": (221,1420), "at": (284,1417),
    "spc": (471,1400), "apostrophe": (637,1412), "question": (709,1419),
    "ctrl": (798,1368),
}
for row,y,columns in (
    ("qwertyuiop",1110,(124,199,271,347,419,496,571,643,723,794)),
    ((*"asdfghjkl","backspace"),1214,(125,199,274,346,419,496,572,648,718,805)),
    ((*"zxcvbnm","comma","dot","ret"),1314,(129,201,275,349,423,495,570,644,718,803)),
):
    LEGENDS.update({k: (x,y) for k,x in zip(row,columns,strict=True)})


def template():
    with patch("studio.keyboard.file_digest") as digest:
        digest.return_value.hexdigest.return_value = DIGEST
        return keyboard_template_for(__file__, E71)


class E71KeyboardTests(TestCase):
    def test_exact_handset_and_image_only(self):
        with patch("studio.keyboard.file_digest") as digest:
            digest.return_value.hexdigest.return_value = DIGEST
            self.assertIsNone(keyboard_template_for(__file__, E72))
            digest.return_value.hexdigest.return_value = "0"*64
            self.assertIsNone(keyboard_template_for(__file__, E71))
        path = ROOT.parent / "phone-images/Interfaz/E71.png"
        if path.is_file():
            size = QImageReader(str(path)).size()
            self.assertEqual((size.width(), size.height()), (WIDTH, HEIGHT))
            self.assertEqual(keyboard_template_for(path, E71), template())

    def test_display_and_nonoverlapping_physical_keys(self):
        zones = template()
        self.assertEqual(zones.keys(), LEGENDS.keys())
        self.assertLessEqual(zones.keys(), KEYS.keys())
        polygons = {}
        for key, pts in zones.items():
            self.assertTrue(all(0 <= v <= 1 for p in pts for v in p), key)
            poly = QPolygonF([QPointF(x*WIDTH, y*HEIGHT) for x,y in pts])
            self.assertTrue(poly.containsPoint(QPointF(*LEGENDS[key]), Qt.OddEvenFill), key)
            polygons[key] = poly
        for a,b in combinations(zones, 2):
            self.assertTrue(polygons[a].intersected(polygons[b]).isEmpty(), (a,b))
        self.assertEqual(polygons["display"].boundingRect().toRect().getRect(), (109,265,719,553))
        zones["spc"].clear()
        self.assertTrue(template()["spc"])

    def test_full_keyboard_at_small_window_size(self):
        app = QApplication.instance() or QApplication([])
        face = Face()
        face.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(face.close)
        face.resize(390, 590)
        image = QImage(WIDTH, HEIGHT, QImage.Format_RGB32)
        image.fill(Qt.white)
        face.load(image, template())
        face.show()
        app.processEvents()
        events = []
        face.key.connect(lambda k, down: events.append((k, down)))
        hits = list(LEGENDS.items())
        for row,y in (("rtyu",1063), ("fghj",1169), ("vbnm",1271)):
            hits.extend((k,(x,y)) for k,x in zip(row,(365,443,516,593),strict=True))
        hits.extend([("at",(279,1373)), ("apostrophe",(640,1376)), ("question",(712,1371)),
                     ("ctrl",(787,1408)), ("spc",(342,1412)), ("spc",(598,1403))])
        for key, (x,y) in hits:
            if key == "display":
                continue
            events.clear()
            QTest.mouseClick(face, Qt.LeftButton, Qt.NoModifier, face.local((x/WIDTH, y/HEIGHT)).toPoint())
            self.assertEqual(events, [(key, True), (key, False)], (key,x,y))
