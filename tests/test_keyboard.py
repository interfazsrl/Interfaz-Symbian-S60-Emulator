import sys
import tomllib
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QImageReader, QPolygonF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from guest.keyboard_e72 import configure, extend
from studio.canvas import Face
from studio.devices import PHONES, ROOT, modelFolder
from studio.keyboard import _LAYOUTS, keyboardTemplateFor
from studio.keymap import KEYS, qcode, supported

E72 = next(candidatePhone for candidatePhone in PHONES if candidatePhone.title == "E72")
E71 = next(candidatePhone for candidatePhone in PHONES if candidatePhone.title == "E71")
ROWS = (
    "qwertyuiop",
    (*"asdfghjkl", "backspace"),
    (*"zxcvbnm", "comma", "dot", "ret"),
    ("fn", "shift", "sym", "at", "spc", "question", "exclamation", "apostrophe", "ctrl"),
)
SAMPLES = {
    # Legend positions in pixels, independent of the editable polygon outlines.
    "2e8abd77": (
        "Interfaz/E72.png",
        {
            "display": (511, 525),
            "f11": (860, 349),
            "voice": (860, 452),
            "f12": (860, 551),
            "f5": (286, 806),
            "f7": (736, 806),
            "f2": (285, 951),
            "f3": (738, 952),
            "home": (237, 878),
            "calendar": (334, 878),
            "contacts": (686, 878),
            "email": (788, 878),
            "up": (511, 813),
            "down": (511, 945),
            "f6": (510, 874),
            "left": (443, 879),
            "right": (578, 879),
        },
        [
            (1041, (220, 281, 346, 408, 468, 530, 594, 657, 721, 784)),
            (1126, (222, 283, 343, 407, 465, 535, 595, 657, 720, 792)),
            (1208, (222, 284, 345, 410, 470, 533, 595, 658, 718, 795)),
            (1286, (234, 299, 359, 415, 512, 595, 655, 717, 788)),
        ],
        [
            (427, 1014),
            (488, 1014),
            (551, 1014),
            (427, 1095),
            (488, 1095),
            (550, 1095),
            (427, 1179),
            (488, 1179),
            (550, 1179),
            (612, 1179),
        ],
    ),
    "f7297b85": (
        "1b5fb1ef-d2f7-4e57-996b-ea41b6511b03_2xlarge.png",
        {
            "display": (398, 419),
            "f11": (664, 275),
            "voice": (664, 355),
            "f12": (664, 436),
            "f5": (226, 630),
            "f7": (569, 630),
            "f2": (224, 739),
            "f3": (570, 739),
            "home": (186, 685),
            "calendar": (261, 685),
            "contacts": (529, 685),
            "email": (610, 685),
            "up": (398, 635),
            "down": (398, 737),
            "f6": (398, 685),
            "left": (345, 685),
            "right": (449, 685),
        },
        [
            (812, (173, 221, 268, 317, 365, 413, 462, 511, 558, 608)),
            (876, (174, 219, 268, 317, 362, 413, 461, 508, 556, 614)),
            (940, (174, 222, 267, 317, 364, 412, 462, 508, 555, 614)),
            (999, (185, 233, 280, 321, 397, 462, 507, 554, 608)),
        ],
        [
            (332, 790),
            (379, 790),
            (428, 790),
            (332, 853),
            (379, 853),
            (428, 853),
            (332, 918),
            (379, 918),
            (428, 918),
            (476, 918),
        ],
    ),
}


SAMPLES["fb5d462b"] = SAMPLES["2e8abd77"]
SAMPLES["4c8e3032"] = SAMPLES["2e8abd77"]


class KeyboardMaps(TestCase):
    def testE72QwertySendsPhysicalMatrixOnPressAndRelease(self):
        app = QApplication.instance() or QApplication([])
        expected = (
            ("q", "w", "e", "1", "2", "3", "f9", "i", "o", "p"),
            ("a", "s", "d", "4", "5", "6", "f10", "k", "l", "backspace"),
            ("z", "x", "c", "7", "8", "9", "0", "comma", "dot", "kp_enter"),
            (
                "alt_r",
                "shift",
                "alt",
                "bracket_right",
                "spc",
                "minus",
                "semicolon",
                "apostrophe",
                "ctrl_r",
            ),
        )
        face = Face()
        face.setAttribute(Qt.WA_DontShowOnScreen)
        face.resize(480, 720)
        self.addCleanup(face.close)
        events = []

        def recordKeyboardEvent(keyCode, down):
            return events.append((keyCode, qcode(E72, keyCode), down))

        face.key.connect(recordKeyboardEvent)
        for digest, (width, height, _) in _LAYOUTS.items():
            name, _, rows, _ = SAMPLES[digest[:8]]
            with self.subTest(name=name), patch("studio.keyboard.file_digest") as readHash:
                readHash.return_value.hexdigest.return_value = digest
                imageData = QImage(width, height, QImage.Format_RGB32)
                imageData.fill(Qt.white)
                face.load(imageData, keyboardTemplateFor(__file__, E72))
                face.show()
                app.processEvents()
                for keys, codes, (positionY, positions) in zip(ROWS, expected, rows, strict=True):
                    for key, code, positionX in zip(keys, codes, positions, strict=True):
                        events.clear()
                        point = face.local((positionX / width, positionY / height)).toPoint()
                        QTest.mouseClick(face, Qt.LeftButton, Qt.NoModifier, point)
                        self.assertEqual(events, [(key, code, True), (key, code, False)], key)
                        self.assertTrue(supported(E72, key))

    def testE72MatrixIsSpecificToRm530(self):
        shortcuts = ("home", "calendar", "contacts", "email", "voice")
        self.assertEqual(
            [qcode(E72, keyCode) for keyCode in shortcuts], ["f8", "f17", "f18", "f19", "f21"]
        )
        self.assertEqual(qcode(E72, "f6"), "f6")
        self.assertEqual([qcode(E72, keyCode) for keyCode in "0123456789"], list("0123456789"))
        self.assertEqual([qcode(E71, keyCode) for keyCode in "rtyufghjvbnm"], list("rtyufghjvbnm"))

    def testE71FunctionKeyUsesRightFuncOnImportedFirmware(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        phone = root / E71.engine
        version = "510.21.009-ifz-test"
        firmware = phone / "firmware" / version
        firmware.mkdir(parents=True)
        (firmware / "firmware.toml").touch()
        source = (modelFolder(E71.engine) / "keymap.toml").read_text(encoding="utf-8")
        (phone / "keymap.toml").write_text(source, encoding="utf-8")
        device = SimpleNamespace(MODELS=root, load=Mock(return_value={"_firmware": version}))
        model = E71.engine + "@" + version
        destination = firmware / "keymap.toml"
        with patch.dict(sys.modules, device=device):
            configure(model)
            configure(model)
            records = tomllib.loads(destination.read_text(encoding="utf-8"))["keys"]
            original = tomllib.loads(source)["keys"]
            self.assertEqual(records[:-1], original)
            self.assertEqual(records[-1]["host"], [qcode(E71, "fn")])
            self.assertEqual(records[-1]["scancode"], "0x19")
            customMap = "# Custom keyboard\n" + source
            destination.write_text(customMap, encoding="utf-8")
            configure(model)
            self.assertEqual(destination.read_text(encoding="utf-8"), customMap)

    def testE72RoutesReachRealSymbianScanCodes(self):
        source = (modelFolder(E72.engine) / "keymap.toml").read_text(encoding="utf-8")
        rows = tomllib.loads(extend(source))["keys"]
        scans = {name: row["scancode"] for row in rows for name in row.get("host", [])}
        expected = {
            "fn": "0x19",
            "sym": "0x18",
            "ctrl": "0x17",
            "shift": "0x12",
            "ret": "0x03",
            "spc": "0x05",
            "at": "0x81",
            "question": "0x82",
            "exclamation": "0x7d",
            "apostrophe": "0x7e",
            "dot": "0x7a",
            "comma": "0x79",
            "calendar": "0xec",
            "contacts": "0xe8",
            "email": "0xe4",
            "voice": "0xf2",
            "u": "'*'",
            "j": "EStdKeyHash",
            "home": "EStdKeyApplication0",
        }
        expected.update({key: repr(digit) for key, digit in zip("rtyfghvbnm", "1234567890")})
        self.assertEqual({key: scans[qcode(E72, key)] for key in expected}, expected)

    def testAllPhysicalKeysAndSecondaryDigits(self):
        for digest, (width, height, _) in _LAYOUTS.items():
            name, navigation, rows, digits = SAMPLES[digest[:8]]
            with self.subTest(name=name), patch("studio.keyboard.file_digest") as readHash:
                readHash.return_value.hexdigest.return_value = digest
                zones = keyboardTemplateFor(__file__, E72)
                self.assertIsNone(keyboardTemplateFor(__file__, E71))
                self.assertLessEqual(zones.keys(), KEYS.keys())
                hits = navigation.copy()
                for keys, (positionY, positions) in zip(ROWS, rows, strict=True):
                    for key, positionX in zip(keys, positions, strict=True):
                        hits[key] = (positionX, positionY)
                self.assertEqual(zones.keys(), hits.keys())
                outlines = {}
                for key, vertices in zones.items():
                    self.assertTrue(
                        all(0 <= coordinate <= 1 for vertex in vertices for coordinate in vertex),
                        key,
                    )
                    shape = QPolygonF(
                        [
                            QPointF(positionX * width, positionY * height)
                            for positionX, positionY in vertices
                        ]
                    )
                    self.assertTrue(shape.containsPoint(QPointF(*hits[key]), Qt.OddEvenFill), key)
                    outlines[key] = shape
                for firstOutline, secondOutline in combinations(outlines, 2):
                    self.assertTrue(
                        outlines[firstOutline].intersected(outlines[secondOutline]).isEmpty(),
                        (firstOutline, secondOutline),
                    )
                for key, point in zip("rtyfghvbnm", digits, strict=True):
                    self.assertTrue(
                        outlines[key].containsPoint(QPointF(*point), Qt.OddEvenFill), key
                    )
                zones["spc"][0][0] = 0
                self.assertGreater(keyboardTemplateFor(__file__, E72)["spc"][0][0], 0)

    def testLocalPhotosWhenInstalled(self):
        for digest, (width, height, _) in _LAYOUTS.items():
            name = SAMPLES[digest[:8]][0]
            path = ROOT.parent / "phone-images" / name
            if path.is_file():
                size = QImageReader(str(path)).size()
                self.assertEqual((size.width(), size.height()), (width, height))
                self.assertIsNotNone(keyboardTemplateFor(path, E72), name)

    def testUnknownOrMissingPhoto(self):
        self.assertIsNone(keyboardTemplateFor(__file__, E72))
        self.assertIsNone(keyboardTemplateFor(ROOT / "missing.png", E72))
