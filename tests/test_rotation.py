"""Exercise handset rotation without a ROM, a running phone or saved profiles."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import warnings

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app import Studio
from studio.devices import PHONES
from studio.skins import rect
from studio_touch import Digitiser


class TestDigitiser(TestCase):
    @staticmethod
    def expected(x, y, button=None):
        axes = [{'type': 'abs', 'data': {'axis': 'x', 'value': x}},
                {'type': 'abs', 'data': {'axis': 'y', 'value': y}}]
        if button is not None:
            axes.append({'type': 'btn', 'data': {'down': button, 'button': 'left'}})
        return axes

    def test_5800_landscape_keeps_the_same_transform_through_release(self):
        for model in ('nokia-5800-rm356', 'nokia-5800-rm356@60.0.003-ifz-012345abcdef'):
            for control in (3, 0x103):
                with self.subTest(model=model, control=control):
                    pen = Digitiser(model)
                    landscape = [0, 0, 0, 0, control]
                    portrait = [0, 0, 0, 0, 0]
                    self.assertEqual(pen.events(0, 32767, True, landscape), self.expected(32767, 0, True))
                    self.assertEqual(pen.events(1600, 24000, True, portrait), self.expected(31167, 8767))
                    self.assertEqual(pen.events(32767, 0, False, None), self.expected(0, 32767, False))
                    # A second contact adopts the new orientation. It must not
                    # switch axes midway if the panel rotates back during drag.
                    self.assertEqual(pen.events(12, 45, True, portrait), self.expected(12, 45, True))
                    self.assertEqual(pen.events(350, 4096, True, landscape), self.expected(350, 4096))
                    self.assertEqual(pen.events(350, 4096, False, landscape), self.expected(350, 4096, False))

    def test_5800_other_and_unavailable_display_modes_keep_panel_coordinates(self):
        for regs in (None, [], [3, 3, 3, 3], [3, 3, 3, 3, 0],
                     [0, 0, 0, 0, 1], [0, 0, 0, 0, 2], [0, 0, 0, 0, 0x100]):
            with self.subTest(regs=regs):
                pen = Digitiser('nokia-5800-rm356')
                self.assertEqual(pen.events(321, 987, True, regs), self.expected(321, 987, True))
                self.assertEqual(pen.events(322, 988, False, regs), self.expected(322, 988, False))

    def test_other_boards_ignore_5800_control_bits(self):
        for model in ('nokia-808-rm807', 'nokia-808-rm807@113.010.1508-ifz-012345abcdef',
                      'nokia-n95-8gb-rm320', 'nokia-5800-rm356-other'):
            with self.subTest(model=model):
                pen = Digitiser(model)
                regs = [0, 0, 0, 0, 3]
                self.assertEqual(pen.events(19, 5000, True, regs), self.expected(19, 5000, True))
                self.assertEqual(pen.events(1500, 24000, True, regs), self.expected(1500, 24000))
                self.assertEqual(pen.events(0, 32767, False, regs), self.expected(0, 32767, False))


def point_in(box, x, y, turns):
    """Expected position of an upright point after clockwise rotation."""
    u, v = ((x, y), (1-y, x), (1-x, 1-y), (y, 1-x))[turns]
    return box.topLeft() + QPointF(u*box.width(), v*box.height())


class TestRotation(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('studio.devices.DATA', root))
        self.enterContext(patch('studio.editor.default_photo', return_value=None))
        self.w = Studio()
        self.addCleanup(self.w.close)
        self.w.setAttribute(Qt.WA_DontShowOnScreen)
        self.w.resize(1140, 780)
        self.w.show()
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', DeprecationWarning)
            self.app.setActiveWindow(self.w)
        self.f = self.w.face
        self.choose('RM-356')
        self.assertTrue(self.f.touch_enabled)
        self.assertEqual(self.f.native, (360, 640))
        # Asymmetric bezel, colored upper-left marker, off-center hardware key.
        body = QImage(480, 800, QImage.Format_RGB32)
        body.fill(QColor('black'))
        with QPainter(body) as painter:
            painter.fillRect(0, 0, 48, 40, QColor('magenta'))
        self.f.load(body, {'display': rect(60/480, 40/800, 360/480, 640/800),
                           '1': rect(.1, .9, .2, .08)})
        frame = QImage(360, 640, QImage.Format_RGB32)
        self.colors = ((0, 0, 'red'), (1, 0, 'lime'), (0, 1, 'blue'), (1, 1, 'yellow'))
        with QPainter(frame) as painter:
            for x, y, color in self.colors:
                painter.fillRect(180*x, 320*y, 180, 320, QColor(color))
        self.f.set_frame(frame)
        self.app.processEvents()

    def choose(self, code):
        self.w.list.setCurrentRow(next(i for i, p in enumerate(PHONES) if p.code == code))
        self.app.processEvents()

    def test_lcd_and_bezel_render_in_each_orientation(self):
        for turns in range(4):
            with self.subTest(turns=turns):
                self.assertEqual(self.f.quarters(), turns)
                body = self.f.geom()
                self.assertAlmostEqual(body.width()/body.height(), 800/480 if turns % 2 else 480/800)
                lcd = self.f.points(self.f.zones['display']).boundingRect()
                self.assertAlmostEqual(lcd.width()/lcd.height(), 640/360 if turns % 2 else 360/640)
                self.assertLess((lcd.center()-point_in(body, .5, .45, turns)).manhattanLength(), .01)
                rendered = self.f.grab().toImage()
                scale = rendered.devicePixelRatio()
                marker = point_in(body, .05, .025, turns)
                self.assertEqual(rendered.pixelColor((marker*scale).toPoint()), QColor('magenta'))
                for x, y, color in self.colors:
                    sample = point_in(lcd, .2+.6*x, .2+.6*y, turns)
                    self.assertEqual(rendered.pixelColor((sample*scale).toPoint()), QColor(color))
            self.w.rotate_right.trigger()
        self.assertEqual(self.f.quarters(), 0)

    def test_touch_and_hardware_key_at_rotated_positions(self):
        touches, keys = [], []
        self.f.touch.connect(lambda *args: touches.append(args))
        self.f.key.connect(lambda *args: keys.append(args))
        for turns in (0, 3, 2, 1):
            with self.subTest(turns=turns):
                body = self.f.geom()
                key = point_in(body, .2, .94, turns)
                self.assertEqual(self.f.hit(key), '1')
                QTest.mouseClick(self.f, Qt.LeftButton, pos=key.toPoint())
                self.assertEqual(keys, [('1', True), ('1', False)])
                keys.clear()
                # Screen point (25%, 70%) is at (31.25%, 61%) of the whole phone.
                tap = point_in(body, .3125, .61, turns)
                QTest.mouseClick(self.f, Qt.LeftButton, pos=tap.toPoint())
                self.assertEqual([down for _, _, down in touches], [True, False])
                for x, y, down in touches:
                    self.assertAlmostEqual(x/32767, .25, delta=.004)
                    self.assertAlmostEqual(y/32767, .70, delta=.004)
                touches.clear()
            self.w.rotate_left.trigger()

    def test_landscape_wheel_anchor_and_pan(self):
        self.w.rotate_right.trigger()
        self.assertEqual(self.f.quarters(), 1)
        anchor = point_in(self.f.geom(), .37, .42, 1)
        wheel = QWheelEvent(anchor, self.f.mapToGlobal(anchor), QPoint(), QPoint(0, 120),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        self.app.sendEvent(self.f, wheel)
        self.assertGreater(self.f.zoom, 1)
        self.assertLess((self.f.local([.37, .42])-anchor).manhattanLength(), .01)
        shift = QPoint(22, -13)
        QTest.mousePress(self.f, Qt.RightButton, pos=anchor.toPoint())
        QTest.mouseMove(self.f, anchor.toPoint()+shift)
        QTest.mouseRelease(self.f, Qt.RightButton, pos=anchor.toPoint()+shift)
        self.assertLess((self.f.local([.37, .42])-anchor-shift).manhattanLength(), .01)
        x, y = self.f.normal(anchor+shift)
        self.assertAlmostEqual(x, .37)
        self.assertAlmostEqual(y, .42)
        self.w.face_fit()
        self.assertEqual(self.f.zoom, 1)
        self.assertEqual(self.f.pan, QPointF())
        self.assertEqual(self.f.quarters(), 1)

    def test_shortcuts_reset_and_upright_editor(self):
        QTest.keyClick(self.f, Qt.Key_R, Qt.ControlModifier)
        self.assertEqual(self.f.quarters(), 1)
        self.w.skin.trigger()
        self.assertEqual(self.f.quarters(), 0)
        self.assertLess(self.f.geom().width(), self.f.geom().height())
        self.w.editor.done_button.click()
        self.assertEqual(self.f.quarters(), 1)
        QTest.keyClick(self.f, Qt.Key_R, Qt.ControlModifier | Qt.ShiftModifier)
        self.assertEqual(self.f.quarters(), 0)
        self.w.rotate_left.trigger()
        self.assertEqual(self.f.quarters(), 3)
        QTest.keyClick(self.f, Qt.Key_0, Qt.ControlModifier)
        self.assertEqual(self.f.quarters(), 0)

    def test_media_view_has_its_own_default_orientation(self):
        self.choose('RM-320')
        self.w.view.setCurrentText('Media')
        self.assertEqual(self.f.quarters(), 3)
        self.w.rotate_right.trigger()
        self.assertEqual(self.f.quarters(), 0)
        self.w.reset_rotation.trigger()
        self.assertEqual(self.f.quarters(), 3)
        self.w.view.setCurrentText('Keypad')
        self.assertEqual(self.f.quarters(), 0)
