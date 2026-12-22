"""Canvas repaint regressions. Use draw counts and pixel checks instead of timing limits."""
import math
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from studio.canvas import Face
from studio.devices import PHONES
from studio.library import default_photo, read_photo
from studio.skins import front, rect


class TestRenderSpeed(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.f = Face()
        self.f.setAttribute(Qt.WA_DontShowOnScreen)
        self.f.resize(640, 620)
        self.addCleanup(self.f.close)

    def load(self, code, view='Keypad'):
        phone = next(p for p in PHONES if p.code == code)
        pair = default_photo(phone, view)
        photo = read_photo(*pair) if pair else front(phone.title, *phone.size, phone.touch)
        self.f.turn = view == 'Media'
        self.f.load(*photo)
        self.f.native = phone.size

    def frame(self, color):
        img = QImage(*self.f.native, QImage.Format_RGB32)
        img.fill(QColor(color))
        return img

    def test_many_frames_scale_the_skin_only_once_and_repaint_just_the_lcd(self):
        f = self.f
        for code, view in [('RM-320','Keypad'), ('RM-84','Keypad'), ('RM-320','Media')]:
            with self.subTest(phone=code, view=view):
                self.load(code, view)
                lcd = f.points(f.zones['display']).boundingRect()
                with patch.object(f, 'draw_background', wraps=f.draw_background) as draw, \
                     patch.object(f, 'update', wraps=f.update) as request:
                    for color in ('#0042ab','#ffc328','#a50033','#bc64d8') * 3:
                        f.set_frame(self.frame(color))
                        area = request.call_args.args[0]
                        self.assertTrue(area.contains(lcd.toAlignedRect()))
                        self.assertLess(area.width()*area.height(), f.width()*f.height()*.5)
                        pic = f.grab()
                        point = (lcd.center()*pic.devicePixelRatioF()).toPoint()
                        self.assertEqual(pic.toImage().pixelColor(point), QColor(color))
                draw.assert_called_once()

    def test_cache_tracks_geometry_photo_rotation_and_dpi(self):
        f = self.f
        self.load('RM-320')
        f.grab()

        def verify_refresh():
            old = f._background.cacheKey()
            f.grab()
            self.assertNotEqual(f._background.cacheKey(), old)
            self.assertEqual(f._background.width(), math.ceil(f.width()*f.devicePixelRatioF()))
            self.assertEqual(f._background.height(), math.ceil(f.height()*f.devicePixelRatioF()))
            self.assertEqual(f._background.devicePixelRatio(), f.devicePixelRatioF())
            point = [.28,.71]
            mapped = f.normal(f.local(point))
            for expected, actual in zip(point,mapped):
                self.assertAlmostEqual(expected, actual)

        f.zoom = 8
        verify_refresh()
        f.pan = QPointF(-11,17)
        verify_refresh()
        f.set_skin_size(73,121)
        verify_refresh()
        f.turn = True
        verify_refresh()
        f.mode = 'edit'
        verify_refresh()
        f.resize(741,609)
        verify_refresh()
        f.image.fill(QColor('#aabbcc'))
        verify_refresh()
        with patch.object(f, 'devicePixelRatioF', return_value=1.75 if f.devicePixelRatioF()!=1.75 else 1.25):
            verify_refresh()

    def test_editor_overlays_and_display_remain_live_without_rebuilding_the_skin(self):
        f = self.f
        f.mode = 'edit'
        f.load(self.frame('#222222'), {'display':rect(.2,.2,.6,.35), 'f6':rect(.44,.67,.12,.1)})
        first = f.grab().toImage()
        background = f._background.cacheKey()
        f.set_target('f6')
        second = f.grab().toImage()
        self.assertNotEqual(first, second)
        f.zones['display'] = rect(.25,.12,.5,.5)
        self.assertNotEqual(second, f.grab().toImage())
        self.assertEqual(background, f._background.cacheKey())
