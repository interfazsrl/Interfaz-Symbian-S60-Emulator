"""Canvas repaint regressions. Use draw counts and pixel checks instead of timing limits."""

import math
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from studio.canvas import Face
from studio.devices import PHONES
from studio.library import defaultPhoto, readPhoto
from studio.skins import front, rect


class TestRenderSpeed(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.phoneFace = Face()
        self.phoneFace.setAttribute(Qt.WA_DontShowOnScreen)
        self.phoneFace.resize(640, 620)
        self.addCleanup(self.phoneFace.close)

    def load(self, code, view="Keypad"):
        phone = next(candidatePhone for candidatePhone in PHONES if candidatePhone.code == code)
        pair = defaultPhoto(phone, view)
        if pair:
            photo = readPhoto(*pair)
        else:
            photo = front(phone.title, *phone.size, phone.touch)
        self.phoneFace.turn = view == "Media"
        self.phoneFace.load(*photo)
        self.phoneFace.native = phone.size

    def frame(self, color):
        imageData = QImage(*self.phoneFace.native, QImage.Format_RGB32)
        imageData.fill(QColor(color))
        return imageData

    def testManyFramesScaleTheSkinOnlyOnceAndRepaintJustTheLcd(self):
        phoneFace = self.phoneFace
        for code, view in [("RM-320", "Keypad"), ("RM-84", "Keypad"), ("RM-320", "Media")]:
            with self.subTest(phone=code, view=view):
                self.load(code, view)
                lcd = phoneFace.points(phoneFace.zones["display"]).boundingRect()
                with (
                    patch.object(
                        phoneFace, "drawBackground", wraps=phoneFace.drawBackground
                    ) as draw,
                    patch.object(phoneFace, "update", wraps=phoneFace.update) as request,
                ):
                    for color in ("#0042ab", "#ffc328", "#a50033", "#bc64d8") * 3:
                        phoneFace.setFrame(self.frame(color))
                        area = request.call_args.args[0]
                        self.assertTrue(area.contains(lcd.toAlignedRect()))
                        self.assertLess(
                            area.width() * area.height(),
                            phoneFace.width() * phoneFace.height() * 0.5,
                        )
                        pic = phoneFace.grab()
                        point = (lcd.center() * pic.devicePixelRatioF()).toPoint()
                        self.assertEqual(pic.toImage().pixelColor(point), QColor(color))
                draw.assert_called_once()

    def testCacheTracksGeometryPhotoRotationAndDpi(self):
        phoneFace = self.phoneFace
        self.load("RM-320")
        phoneFace.grab()

        def verifyRefresh():
            old = phoneFace._background.cacheKey()
            phoneFace.grab()
            self.assertNotEqual(phoneFace._background.cacheKey(), old)
            self.assertEqual(
                phoneFace._background.width(),
                math.ceil(phoneFace.width() * phoneFace.devicePixelRatioF()),
            )
            self.assertEqual(
                phoneFace._background.height(),
                math.ceil(phoneFace.height() * phoneFace.devicePixelRatioF()),
            )
            self.assertEqual(
                phoneFace._background.devicePixelRatio(), phoneFace.devicePixelRatioF()
            )
            point = [0.28, 0.71]
            mapped = phoneFace.normal(phoneFace.local(point))
            for expected, actual in zip(point, mapped):
                self.assertAlmostEqual(expected, actual)

        phoneFace.zoom = 8
        verifyRefresh()
        phoneFace.pan = QPointF(-11, 17)
        verifyRefresh()
        phoneFace.setSkinSize(73, 121)
        verifyRefresh()
        phoneFace.turn = True
        verifyRefresh()
        phoneFace.mode = "edit"
        verifyRefresh()
        phoneFace.resize(741, 609)
        verifyRefresh()
        phoneFace.image.fill(QColor("#aabbcc"))
        verifyRefresh()
        if phoneFace.devicePixelRatioF() != 1.75:
            pixelRatio = 1.75
        else:
            pixelRatio = 1.25
        with patch.object(
            phoneFace,
            "devicePixelRatioF",
            return_value=pixelRatio,
        ):
            verifyRefresh()

    def testEditorOverlaysAndDisplayRemainLiveWithoutRebuildingTheSkin(self):
        phoneFace = self.phoneFace
        phoneFace.mode = "edit"
        phoneFace.load(
            self.frame("#222222"),
            {"display": rect(0.2, 0.2, 0.6, 0.35), "f6": rect(0.44, 0.67, 0.12, 0.1)},
        )
        first = phoneFace.grab().toImage()
        background = phoneFace._background.cacheKey()
        phoneFace.setTarget("f6")
        second = phoneFace.grab().toImage()
        self.assertNotEqual(first, second)
        phoneFace.zones["display"] = rect(0.25, 0.12, 0.5, 0.5)
        self.assertNotEqual(second, phoneFace.grab().toImage())
        self.assertEqual(background, phoneFace._background.cacheKey())
