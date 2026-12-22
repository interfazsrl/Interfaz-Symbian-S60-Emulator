"""Verify phone proportions using only temporary profiles and library artwork."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QFileDialog

from app import Studio
from studio.devices import PHONES
from studio.library import PHOTOS, ORIGINALS, VIEWS, regions, read_photo
from studio.skins import load_skin, read_img


class TestSkinSize(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('studio.devices.DATA', self.root))
        self.w = Studio()
        self.addCleanup(self.w.close)
        self.w.setAttribute(Qt.WA_DontShowOnScreen)
        self.w.show()
        self.f = self.w.face
        self.ed = self.w.editor
        self.choose('RM-38')

    def choose(self, code):
        self.w.list.setCurrentRow(next(i for i, phone in enumerate(PHONES) if phone.code == code))
        self.app.processEvents()

    def test_3250_proportions_and_hit_regions(self):
        for view, body_width, body_height, key in [('Keypad', 442, 916, '5'), ('Media', 443, 917, 'play')]:
            with self.subTest(view=view):
                self.w.view.setCurrentText(view)
                self.app.processEvents()
                lcd = self.f.points(self.f.zones['display']).boundingRect()
                self.assertAlmostEqual(lcd.width()/lcd.height(), 176/208, delta=.002)
                # Check the opaque handset, excluding transparent padding and the soft shadow.
                img = self.f.image
                middle_x, middle_y = img.width()//2, img.height()//2
                xs = [x for x in range(img.width()) if img.pixelColor(x, middle_y).alpha() > 160]
                ys = [y for y in range(img.height()) if img.pixelColor(middle_x, y).alpha() > 160]
                self.assertAlmostEqual((max(xs)-min(xs)+1)/(max(ys)-min(ys)+1),
                                       body_width/body_height, delta=.005)
                point = self.f.points(self.f.zones[key]).boundingRect().center()
                self.assertEqual(self.f.hit(point), key)
                original = PHOTOS / ORIGINALS['3250-'+view.lower()]
                if original.exists():
                    zones = regions(original, self.w.phone)
                    image, controls = read_photo(original, zones)
                    self.assertEqual(image, read_img(original))
                    self.assertEqual(controls, zones)
        self.assertFalse(self.w.phone.skin.exists())

    def test_dimensions_resize_independently_and_reset_is_undoable(self):
        self.w.skin.trigger()
        self.app.processEvents()
        initial = self.f.geom()
        self.ed.width_field.setValue(82)
        self.assertAlmostEqual(self.f.geom().width(), initial.width()*.82)
        self.assertAlmostEqual(self.f.geom().height(), initial.height())
        self.ed.height_field.setValue(91)
        self.assertAlmostEqual(self.f.geom().height(), initial.height()*.91)
        self.assertAlmostEqual(self.f.geom().width(), initial.width()*.82)
        self.f.set_target('display')
        self.f.remove_zone()
        self.ed.reset_size.click()
        self.assertEqual(self.f.skin_size, (100,100))
        self.assertNotIn('display', self.f.zones)
        self.f.undo()
        self.assertEqual((self.ed.width_field.value(), self.ed.height_field.value()), (82,91))
        self.f.undo()
        self.assertIn('display', self.f.zones)
        self.f.undo()
        self.assertEqual(self.f.skin_size, (82,100))

    def test_save_reload_and_export_by_model_and_slide(self):
        self.w.skin.trigger()
        self.ed.width_field.setValue(88)
        self.ed.height_field.setValue(107)
        path = self.root / 'saved.skin.json'
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(path), '')):
            self.ed.export()
        self.w.view.setCurrentText('Media')
        self.assertEqual(self.f.skin_size, (100,100))
        self.ed.width_field.setValue(102)
        self.choose('RM-320')
        self.assertEqual(self.f.skin_size, (100,100))
        self.choose('RM-38')
        self.assertEqual(self.f.skin_size, (88,107))
        self.w.view.setCurrentText('Media')
        self.assertEqual(self.f.skin_size, (102,100))
        with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(path), '')), \
             patch.object(self.ed, 'confirm', return_value=True):
            self.ed.open_file()
        self.assertEqual(self.f.skin_size, (88,107))
        self.assertEqual(load_skin(self.ed.skinfile, with_size=True)[2], (88,107))

    def test_legacy_skin_keeps_image_and_map_until_edited(self):
        path = self.w.phone.skin
        self.ed.write(path)
        saved = json.loads(path.read_text())
        saved.pop('size')
        path.write_text(json.dumps(saved))
        previous = path.read_bytes()
        self.choose('RM-320')
        self.choose('RM-38')
        self.assertEqual(self.f.skin_size, (100,100))
        self.assertEqual(self.f.zones, saved['zones'])
        self.assertEqual(path.read_bytes(), previous)
        for size in ([0,100], [100,999], [True,100], ['90',80], [80], None):
            saved['size'] = size
            path.write_text(json.dumps(saved))
            with self.assertRaises(ValueError):
                load_skin(path, with_size=True)

    def test_resized_photos_and_rotated_hitboxes_use_the_same_geometry(self):
        for i, phone in enumerate(PHONES):
            self.w.list.setCurrentRow(i)
            for view in VIEWS.get(phone.code, ('Keypad',)):
                self.w.view.setCurrentText(view)
                with self.subTest(phone=phone.code, view=view):
                    self.f.skin_size = (132,81)
                    self.assertLessEqual(self.f.geom().width(), self.f.width())
                    self.assertLessEqual(self.f.geom().height(), self.f.height())
                    pos = [.26,.61]
                    mapped = self.f.normal(self.f.local(pos))
                    self.assertAlmostEqual(mapped[0], pos[0])
                    self.assertAlmostEqual(mapped[1], pos[1])
                    lcd = self.f.points(self.f.zones['display']).boundingRect()
                    self.assertEqual(self.f.hit(lcd.center()), 'display')
                    self.assertTrue(all(0 <= v <= 1 for pts in self.f.zones.values() for p in pts for v in p))
                    if 'f6' in self.f.zones:
                        ok = self.f.points(self.f.zones['f6']).boundingRect().center()
                        self.assertEqual(self.f.hit(ok), 'f6')

    def test_touch_coordinates_still_use_the_rendered_screen(self):
        self.choose('RM-356')
        self.f.skin_size = (138,70)
        self.f.frame = QImage(360,640,QImage.Format_RGB32)
        screen = self.f.frame_rect(self.f.points(self.f.zones['display']).boundingRect())
        self.assertAlmostEqual(screen.width()/screen.height(), 360/640)
        received = []
        self.f.touch.connect(lambda *args: received.append(args))
        self.f.send_touch(screen.center(), True)
        self.assertEqual(received, [(16384,16384,True)])

    def test_inspector_scrolls_at_minimum_window_height(self):
        self.w.resize(900,582)
        self.w.skin.trigger()
        self.app.processEvents()
        self.assertGreater(self.ed.verticalScrollBar().maximum(), 0)
        self.assertTrue(self.ed.width_field.isVisible())
        self.assertTrue(self.ed.height_field.isVisible())
