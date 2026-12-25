"""Exercise handset rotation without a ROM, a running phone or saved profiles."""

import warnings
from math import cos, radians, sin
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QTransform, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app import Studio
from studio.devices import PHONES
from studio.skins import rect
from studio_touch import Digitiser


class TestDigitiser(TestCase):
    @staticmethod
    def expected(positionX, positionY, button=None):
        axes = [
            {"type": "abs", "data": {"axis": "x", "value": positionX}},
            {"type": "abs", "data": {"axis": "y", "value": positionY}},
        ]
        if button is not None:
            axes.append({"type": "btn", "data": {"down": button, "button": "left"}})
        return axes

    def test5800LandscapeKeepsTheSameTransformThroughRelease(self):
        for model in ("nokia-5800-rm356", "nokia-5800-rm356@60.0.003-ifz-012345abcdef"):
            for control in (3, 0x103):
                with self.subTest(model=model, control=control):
                    pen = Digitiser(model)
                    landscape = [0, 0, 0, 0, control]
                    portrait = [0, 0, 0, 0, 0]
                    self.assertEqual(
                        pen.events(0, 32767, True, landscape), self.expected(32767, 0, True)
                    )
                    self.assertEqual(
                        pen.events(1600, 24000, True, portrait), self.expected(31167, 8767)
                    )
                    self.assertEqual(
                        pen.events(32767, 0, False, None), self.expected(0, 32767, False)
                    )
                    # A second contact adopts the new orientation. It must not
                    # switch axes midway if the panel rotates back during drag.
                    self.assertEqual(
                        pen.events(12, 45, True, portrait), self.expected(12, 45, True)
                    )
                    self.assertEqual(
                        pen.events(350, 4096, True, landscape), self.expected(350, 4096)
                    )
                    self.assertEqual(
                        pen.events(350, 4096, False, landscape), self.expected(350, 4096, False)
                    )

    def test5800OtherAndUnavailableDisplayModesKeepPanelCoordinates(self):
        for regs in (
            None,
            [],
            [3, 3, 3, 3],
            [3, 3, 3, 3, 0],
            [0, 0, 0, 0, 1],
            [0, 0, 0, 0, 2],
            [0, 0, 0, 0, 0x100],
        ):
            with self.subTest(regs=regs):
                pen = Digitiser("nokia-5800-rm356")
                self.assertEqual(pen.events(321, 987, True, regs), self.expected(321, 987, True))
                self.assertEqual(pen.events(322, 988, False, regs), self.expected(322, 988, False))

    def testOtherBoardsIgnore5800ControlBits(self):
        for model in (
            "nokia-808-rm807",
            "nokia-808-rm807@113.010.1508-ifz-012345abcdef",
            "nokia-n95-8gb-rm320",
            "nokia-5800-rm356-other",
        ):
            with self.subTest(model=model):
                pen = Digitiser(model)
                regs = [0, 0, 0, 0, 3]
                self.assertEqual(pen.events(19, 5000, True, regs), self.expected(19, 5000, True))
                self.assertEqual(pen.events(1500, 24000, True, regs), self.expected(1500, 24000))
                self.assertEqual(pen.events(0, 32767, False, regs), self.expected(0, 32767, False))


def pointIn(box, positionX, positionY, turns):
    """Expected position of an upright point after clockwise rotation."""
    rotatedX, rotatedY = (
        (positionX, positionY),
        (1 - positionY, positionX),
        (1 - positionX, 1 - positionY),
        (positionY, 1 - positionX),
    )[turns]
    return box.topLeft() + QPointF(rotatedX * box.width(), rotatedY * box.height())


class TestRotation(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("studio.devices.DATA", root))
        self.enterContext(patch("studio.editor.defaultPhoto", return_value=None))
        self.studioWindow = Studio()
        self.addCleanup(self.studioWindow.close)
        self.studioWindow.setAttribute(Qt.WA_DontShowOnScreen)
        self.studioWindow.resize(1140, 780)
        self.studioWindow.show()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            self.app.setActiveWindow(self.studioWindow)
        self.phoneFace = self.studioWindow.face
        self.choose("RM-356")
        self.assertTrue(self.phoneFace.touchEnabled)
        self.assertEqual(self.phoneFace.native, (360, 640))
        # Asymmetric bezel, colored upper-left marker, off-center hardware key.
        body = QImage(480, 800, QImage.Format_RGB32)
        body.fill(QColor("black"))
        with QPainter(body) as painter:
            painter.fillRect(0, 0, 48, 40, QColor("magenta"))
        self.phoneFace.load(
            body,
            {
                "display": rect(60 / 480, 40 / 800, 360 / 480, 640 / 800),
                "1": rect(0.1, 0.9, 0.2, 0.08),
            },
        )
        frame = QImage(360, 640, QImage.Format_RGB32)
        self.colors = ((0, 0, "red"), (1, 0, "lime"), (0, 1, "blue"), (1, 1, "yellow"))
        with QPainter(frame) as painter:
            for positionX, positionY, color in self.colors:
                painter.fillRect(180 * positionX, 320 * positionY, 180, 320, QColor(color))
        self.phoneFace.setFrame(frame)
        self.app.processEvents()

    def choose(self, code):
        self.studioWindow.list.setCurrentRow(
            next(
                phoneIndex
                for phoneIndex, candidatePhone in enumerate(PHONES)
                if candidatePhone.code == code
            )
        )
        self.app.processEvents()

    def testLcdAndBezelRenderInEachOrientation(self):
        for turns in range(4):
            with self.subTest(turns=turns):
                self.assertEqual(self.phoneFace.quarters(), turns)
                body = self.phoneFace.skinBounds()
                if turns % 2:
                    expectedBodyRatio = 800 / 480
                else:
                    expectedBodyRatio = 480 / 800
                self.assertAlmostEqual(body.width() / body.height(), expectedBodyRatio)
                lcd = self.phoneFace.points(self.phoneFace.zones["display"]).boundingRect()
                if turns % 2:
                    expectedDisplayRatio = 640 / 360
                else:
                    expectedDisplayRatio = 360 / 640
                self.assertAlmostEqual(lcd.width() / lcd.height(), expectedDisplayRatio)
                self.assertLess(
                    (lcd.center() - pointIn(body, 0.5, 0.45, turns)).manhattanLength(), 0.01
                )
                rendered = self.phoneFace.grab().toImage()
                scale = rendered.devicePixelRatio()
                marker = pointIn(body, 0.05, 0.025, turns)
                self.assertEqual(rendered.pixelColor((marker * scale).toPoint()), QColor("magenta"))
                for positionX, positionY, color in self.colors:
                    sample = pointIn(lcd, 0.2 + 0.6 * positionX, 0.2 + 0.6 * positionY, turns)
                    self.assertEqual(rendered.pixelColor((sample * scale).toPoint()), QColor(color))
            self.studioWindow.rotateRight.trigger()
        self.assertEqual(self.phoneFace.quarters(), 0)

    def testTouchAndHardwareKeyAtRotatedPositions(self):
        touches, keys = [], []

        def recordRotatedTouch(*args):
            return touches.append(args)

        self.phoneFace.touch.connect(recordRotatedTouch)

        def recordRotatedKey(*args):
            return keys.append(args)

        self.phoneFace.key.connect(recordRotatedKey)
        for turns in (0, 3, 2, 1):
            with self.subTest(turns=turns):
                body = self.phoneFace.skinBounds()
                key = pointIn(body, 0.2, 0.94, turns)
                self.assertEqual(self.phoneFace.hit(key), "1")
                QTest.mouseClick(self.phoneFace, Qt.LeftButton, pos=key.toPoint())
                self.assertEqual(keys, [("1", True), ("1", False)])
                keys.clear()
                # Screen point (25%, 70%) is at (31.25%, 61%) of the whole phone.
                tap = pointIn(body, 0.3125, 0.61, turns)
                QTest.mouseClick(self.phoneFace, Qt.LeftButton, pos=tap.toPoint())
                self.assertEqual([down for _, _, down in touches], [True, False])
                for positionX, positionY, down in touches:
                    self.assertAlmostEqual(positionX / 32767, 0.25, delta=0.004)
                    self.assertAlmostEqual(positionY / 32767, 0.70, delta=0.004)
                touches.clear()
            self.studioWindow.rotateLeft.trigger()

    def testLandscapeWheelAnchorAndPan(self):
        self.studioWindow.rotateRight.trigger()
        self.assertEqual(self.phoneFace.quarters(), 1)
        anchor = pointIn(self.phoneFace.skinBounds(), 0.37, 0.42, 1)
        wheel = QWheelEvent(
            anchor,
            self.phoneFace.mapToGlobal(anchor),
            QPoint(),
            QPoint(0, 120),
            Qt.NoButton,
            Qt.NoModifier,
            Qt.NoScrollPhase,
            False,
        )
        self.app.sendEvent(self.phoneFace, wheel)
        self.assertGreater(self.phoneFace.zoom, 1)
        self.assertLess((self.phoneFace.local([0.37, 0.42]) - anchor).manhattanLength(), 0.01)
        shift = QPoint(22, -13)
        QTest.mousePress(self.phoneFace, Qt.RightButton, pos=anchor.toPoint())
        QTest.mouseMove(self.phoneFace, anchor.toPoint() + shift)
        QTest.mouseRelease(self.phoneFace, Qt.RightButton, pos=anchor.toPoint() + shift)
        self.assertLess(
            (self.phoneFace.local([0.37, 0.42]) - anchor - shift).manhattanLength(), 0.01
        )
        positionX, positionY = self.phoneFace.normal(anchor + shift)
        self.assertAlmostEqual(positionX, 0.37)
        self.assertAlmostEqual(positionY, 0.42)
        self.studioWindow.faceFit()
        self.assertEqual(self.phoneFace.zoom, 1)
        self.assertEqual(self.phoneFace.pan, QPointF())
        self.assertEqual(self.phoneFace.quarters(), 1)

    def testDisplayRegionRotationMovesPixelsTouchAndRepaintTogether(self):
        self.phoneFace.setAngle(90)
        touches = []

        def recordDisplayTouch(*args):
            return touches.append(args)

        self.phoneFace.touch.connect(recordDisplayTouch)
        for turns in range(4):
            with self.subTest(turns=turns):
                base = self.phoneFace.points(self.phoneFace.zones["display"]).boundingRect()
                lcd = self.phoneFace.region("display").boundingRect()
                self.assertAlmostEqual(lcd.width(), base.height())
                self.assertAlmostEqual(lcd.height(), base.width())
                with patch.object(self.phoneFace, "update", wraps=self.phoneFace.update) as request:
                    self.phoneFace.setFrame(self.phoneFace.frame)
                    self.assertTrue(request.call_args.args[0].contains(lcd.toAlignedRect()))
                rendered = self.phoneFace.grab().toImage()
                for positionX, positionY, color in self.colors:
                    displayX, displayY = 0.25 + 0.5 * positionX, 0.25 + 0.5 * positionY
                    sample = pointIn(lcd, displayX, displayY, (turns + 1) % 4)
                    self.assertEqual(self.phoneFace.hit(sample), "display")
                    self.assertEqual(
                        rendered.pixelColor((sample * rendered.devicePixelRatio()).toPoint()),
                        QColor(color),
                    )
                    QTest.mouseClick(self.phoneFace, Qt.LeftButton, pos=sample.toPoint())
                    self.assertEqual([down for _, _, down in touches], [True, False])
                    for touchX, touchY, _ in touches:
                        self.assertAlmostEqual(touchX / 32767, displayX, delta=0.005)
                        self.assertAlmostEqual(touchY / 32767, displayY, delta=0.005)
                    touches.clear()
            self.studioWindow.rotateRight.trigger()

    def testKeyRotationAndEditingOnANonSquareSkin(self):
        self.studioWindow.skin.trigger()
        skinEditor = self.studioWindow.editor
        skinEditor.load(
            self.phoneFace.image, {"1": rect(0.3, 0.46, 0.4, 0.08), "2": rect(0.1, 0.1, 0.1, 0.1)}
        )
        skinEditor.pick("1")
        other = self.phoneFace.region("2")
        base = self.phoneFace.region("1").boundingRect()
        skinEditor.turnRight.click()
        self.assertEqual(self.phoneFace.hit(base.center() + QPointF(0, 0.4 * base.width())), "1")
        self.assertEqual(self.phoneFace.hit(base.center() + QPointF(0.4 * base.width(), 0)), "")
        skinEditor.angleField.setValue(-36)
        before = self.phoneFace.region("1")
        edge = before[1] - before[0]
        self.assertAlmostEqual(edge.x(), base.width() * cos(radians(-36)))
        self.assertAlmostEqual(edge.y(), base.width() * sin(radians(-36)))
        end = before[0].toPoint() - QPoint(9, 3)
        QTest.mousePress(self.phoneFace, Qt.LeftButton, pos=before[0].toPoint())
        QTest.mouseMove(self.phoneFace, end)
        QTest.mouseRelease(self.phoneFace, Qt.LeftButton, pos=end)
        after = self.phoneFace.region("1")
        self.assertLess((after[0] - QPointF(end)).manhattanLength(), 0.01)
        for quarterTurns in (1, 2, 3):
            self.assertLess((after[quarterTurns] - before[quarterTurns]).manhattanLength(), 0.01)
        self.assertEqual(self.phoneFace.region("2"), other)
        self.phoneFace.undo()
        self.assertEqual(self.phoneFace.region("1"), before)
        self.phoneFace.removeZone()
        self.assertFalse(skinEditor.angleField.isEnabled())
        self.assertNotIn("1", self.phoneFace.angles)
        self.phoneFace.undo()
        self.assertEqual(skinEditor.angleField.value(), -36)
        skinEditor.resetAngle.click()
        self.assertEqual(self.phoneFace.angles, {})
        self.assertEqual(self.phoneFace.region("1").boundingRect(), base)

    def testTiltedScreenResizeKeepsOppositeCornerAndExcludesEmptyEdges(self):
        self.studioWindow.skin.trigger()
        self.studioWindow.editor.load(
            self.phoneFace.image, {"display": rect(0.25, 0.30, 0.50, 0.40)}
        )
        self.studioWindow.editor.angleField.setValue(28)
        before = self.phoneFace.region("display")
        self.assertEqual(self.phoneFace.hit(before.boundingRect().topLeft() + QPointF(3, 3)), "")
        end = before[0].toPoint() - QPoint(9, 14)
        QTest.mousePress(self.phoneFace, Qt.LeftButton, pos=before[0].toPoint())
        QTest.mouseMove(self.phoneFace, end)
        QTest.mouseRelease(self.phoneFace, Qt.LeftButton, pos=end)
        after = self.phoneFace.region("display")
        self.assertLess((after[0] - QPointF(end)).manhattanLength(), 0.01)
        self.assertLess((after[2] - before[2]).manhattanLength(), 0.01)
        self.assertEqual(self.phoneFace.angles, {"display": 28})

    def testShortcutsResetAndUprightEditor(self):
        QTest.keyClick(self.phoneFace, Qt.Key_R, Qt.ControlModifier)
        self.assertEqual(self.phoneFace.quarters(), 1)
        self.studioWindow.skin.trigger()
        self.assertEqual(self.phoneFace.quarters(), 0)
        self.assertLess(self.phoneFace.skinBounds().width(), self.phoneFace.skinBounds().height())
        self.studioWindow.editor.doneButton.click()
        self.assertEqual(self.phoneFace.quarters(), 1)
        QTest.keyClick(self.phoneFace, Qt.Key_R, Qt.ControlModifier | Qt.ShiftModifier)
        self.assertEqual(self.phoneFace.quarters(), 0)
        self.studioWindow.rotateLeft.trigger()
        self.assertEqual(self.phoneFace.quarters(), 3)
        QTest.keyClick(self.phoneFace, Qt.Key_0, Qt.ControlModifier)
        self.assertEqual(self.phoneFace.quarters(), 0)

    def testN95MediaScreenIsUprightWithPlayerKeysOnTheLeft(self):
        body = QImage(400, 800, QImage.Format_RGB32)
        body.fill(QColor("black"))
        with QPainter(body) as painter:
            painter.fillRect(360, 360, 40, 80, QColor("magenta"))
        landscape = QImage(320, 240, QImage.Format_RGB32)
        with QPainter(landscape) as painter:
            for positionX, positionY, color in self.colors:
                painter.fillRect(160 * positionX, 120 * positionY, 160, 120, QColor(color))
        # Both N95 boards deliver landscape via a portrait framebuffer.
        raw = landscape.transformed(QTransform().rotate(-90))
        for code in ("RM-320", "RM-159"):
            self.choose(code)
            self.studioWindow.view.setCurrentText("Media")
            self.phoneFace.load(
                body,
                {
                    "display": rect(0.2, 0.3, 0.6, 0.4),
                    "f16": rect(0.9, 0.45, 0.1, 0.1),
                    "play": rect(0.4, 0.05, 0.2, 0.1),
                },
            )
            self.studioWindow.showFrame(raw)
            for turns in range(4):
                with self.subTest(code=code, turns=turns):
                    bezel = self.phoneFace.skinBounds()
                    camera = pointIn(bezel, 0.5, 0.05, turns)
                    self.assertEqual(self.phoneFace.hit(camera), "f16")
                    self.assertEqual(self.phoneFace.hit(pointIn(bezel, 0.1, 0.5, turns)), "play")
                    rendered = self.phoneFace.grab().toImage()
                    scale = rendered.devicePixelRatio()
                    self.assertEqual(
                        rendered.pixelColor((camera * scale).toPoint()), QColor("magenta")
                    )
                    lcd = self.phoneFace.points(self.phoneFace.zones["display"]).boundingRect()
                    for positionX, positionY, color in self.colors:
                        sample = pointIn(lcd, 0.2 + 0.6 * positionX, 0.2 + 0.6 * positionY, turns)
                        self.assertEqual(
                            rendered.pixelColor((sample * scale).toPoint()), QColor(color)
                        )
                self.studioWindow.rotateRight.trigger()
            self.studioWindow.view.setCurrentText("Keypad")
            self.assertEqual(self.phoneFace.quarters(), 0)
            self.studioWindow.showFrame(raw)
            lcd = self.phoneFace.points(self.phoneFace.zones["display"]).boundingRect()
            rendered = self.phoneFace.grab().toImage()
            for positionX, positionY, color in self.colors:
                sample = pointIn(lcd, 0.2 + 0.6 * positionX, 0.2 + 0.6 * positionY, 3)
                self.assertEqual(
                    rendered.pixelColor((sample * rendered.devicePixelRatio()).toPoint()),
                    QColor(color),
                )

    def testN95PortraitAndLandscapeLcdTrackTheBezelInEverySlide(self):
        for code in ("RM-159", "RM-320"):
            self.choose(code)
            for view in ("Closed", "Keypad", "Media"):
                self.studioWindow.view.setCurrentText(view)
                for turn in range(4):
                    with self.subTest(model=code, slide=view, rotation=turn):
                        bezel = (turn - int(view == "Media")) % 4
                        self.studioWindow.panelOrientation(False)
                        self.assertEqual(self.phoneFace.quarters(lcd=True), bezel)
                        self.studioWindow.panelOrientation(True)
                        if bezel % 2:
                            self.assertEqual(self.phoneFace.quarters(lcd=True), 1)
                        else:
                            self.assertEqual(self.phoneFace.quarters(lcd=True), bezel)
                        self.assertEqual(self.phoneFace.quarters(), bezel)
                    self.studioWindow.rotateRight.trigger()

    def testMediaViewHasItsOwnDefaultOrientation(self):
        self.choose("RM-320")
        self.studioWindow.view.setCurrentText("Media")
        self.assertEqual(self.phoneFace.quarters(), 3)
        self.studioWindow.rotateRight.trigger()
        self.assertEqual(self.phoneFace.quarters(), 0)
        self.studioWindow.resetRotation.trigger()
        self.assertEqual(self.phoneFace.quarters(), 3)
        self.studioWindow.view.setCurrentText("Keypad")
        self.assertEqual(self.phoneFace.quarters(), 0)
