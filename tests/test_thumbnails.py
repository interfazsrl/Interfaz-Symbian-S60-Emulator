"""Model list visuals with temporary profiles and no emulation worker."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QStyleOptionViewItem

from app import Studio
from studio.devices import PHONES
from studio.library import default_photo
from studio.skins import encode, save_json


class TestThumbnails(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('studio.devices.DATA', self.root))
        self.enterContext(patch('app.poweroff'))
        self.w = Studio()
        self.w.list.setCurrentRow(next(i for i, phone in enumerate(PHONES) if phone.code == 'RM-320'))
        self.addCleanup(self.w.close)
        self.addCleanup(setattr, self.w, 'worker', None)
        self.w.setAttribute(Qt.WA_DontShowOnScreen)
        self.list = self.w.list
        self.default_row = self.list.currentRow()
        self.other_row = next(i for i, phone in enumerate(PHONES) if phone.code == 'NHL-10')

    @staticmethod
    def image(color):
        image = QImage(60, 120, QImage.Format_ARGB32)
        image.fill(QColor(color))
        return image

    def load_icons(self):
        self.w.show()
        self.app.processEvents()
        for _ in PHONES:
            if not self.w.thumbnails.timer.isActive():
                break
            self.w.thumbnails.prepare()
        self.assertEqual(len(self.w.thumbnails.keypads), len(PHONES))

    def icon(self, row=None):
        return self.list.item(self.default_row if row is None else row).icon()

    def ratio(self, row=None):
        size = self.icon(row).actualSize(QSize(500,500))
        return size.width() / size.height()

    def paint(self, row):
        image = QImage(198, 55, QImage.Format_ARGB32)
        image.fill(Qt.white)
        painter = QPainter(image)
        opt = QStyleOptionViewItem()
        opt.rect = QRect(0,0,198,55)
        try:
            self.list.itemDelegate().paint(painter, opt, self.list.model().index(row,0))
        finally:
            painter.end()
        return image

    def test_inactive_saved_skin_precedes_library_and_is_cached_for_paint(self):
        save_json(PHONES[self.other_row].skin, dict(schema=1, image=encode(self.image('#589b44')),
                                                   size=[150,100], zones={}))
        self.load_icons()
        self.assertAlmostEqual(self.ratio(self.other_row), .75, delta=.01)
        with patch('studio.thumbnails.keypad_icon') as read, patch('studio.thumbnails.skin_icon') as render:
            for _ in range(3):
                self.assertEqual(self.paint(self.other_row).pixelColor(20,27), QColor('#589b44'))
            read.assert_not_called()
            render.assert_not_called()
        for row, phone in enumerate(PHONES):
            if row == self.other_row:
                continue
            self.assertEqual(self.icon(row).isNull(), default_photo(phone, 'Keypad') is None, phone.code)

    def test_photo_resize_undo_and_restore_update_active_icon(self):
        self.w.skin.trigger()
        before = self.icon().pixmap(38,46).toImage()
        file = self.root / 'photo.png'
        self.assertTrue(self.image('#8452c4').save(str(file)))
        self.w.editor.install_photo(file)
        self.assertEqual(self.paint(self.default_row).pixelColor(20,27), QColor('#8452c4'))
        self.assertAlmostEqual(self.ratio(), .5, delta=.01)
        self.w.editor.width_field.setValue(150)
        self.assertAlmostEqual(self.ratio(), .75, delta=.01)
        self.w.face.undo()
        self.assertAlmostEqual(self.ratio(), .5, delta=.01)
        with patch.object(self.w.editor, 'confirm', return_value=True):
            self.w.editor.reset()
        self.assertEqual(self.icon().pixmap(38,46).toImage(), before)

    def test_active_media_model_turns_and_returns_to_keypad_in_list(self):
        self.w.editor.load(self.image('#495d2c'), {})
        keypad = self.icon().cacheKey()
        self.w.view.setCurrentText('Media')
        self.w.editor.load(self.image('#9c6622'), {})
        self.assertAlmostEqual(self.ratio(), 2, delta=.01)
        self.w.skin.trigger()
        self.assertAlmostEqual(self.ratio(), .5, delta=.01)
        self.w.skin.trigger()
        self.assertAlmostEqual(self.ratio(), 2, delta=.01)
        self.list.setCurrentRow(self.other_row)
        self.assertEqual(self.icon().cacheKey(), keypad)
        self.assertEqual(self.paint(self.default_row).pixelColor(20,27), QColor('#495d2c'))

    def test_missing_stopped_running_and_other_model_indicators(self):
        green, orange = QColor('#18864B'), QColor('#FF4800')
        self.assertEqual(self.paint(self.default_row).pixelColor(183,27), QColor(Qt.white))
        for phone in (self.w.phone, PHONES[self.other_row]):
            phone.state.parent.mkdir(parents=True, exist_ok=True)
            phone.state.write_text('{}')
        self.w.state()
        stopped = self.paint(self.default_row)
        self.assertEqual(stopped.pixelColor(183,27), green)
        self.assertEqual(stopped.pixelColor(181,24), green)
        self.assertNotEqual(stopped.pixelColor(185,24), green)
        self.w.worker = SimpleNamespace(action='run', stopping=False)
        self.w.state()
        self.assertEqual(self.paint(self.default_row).pixelColor(183,27), orange)
        self.assertEqual(self.paint(self.other_row).pixelColor(183,27), green)
        missing = next(i for i, phone in enumerate(PHONES) if not phone.state.exists())
        self.assertEqual(self.paint(missing).pixelColor(183,27), QColor(Qt.white))
        self.w.worker = None
        self.w.state()
        self.assertEqual(self.paint(self.default_row).pixelColor(183,27), green)
