"""Exercise the editor using an isolated profile and a generated handset."""
import json
import warnings
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from app import Studio
from studio.design import apply_style
from studio.devices import PHONES
from studio.skins import load_skin


class TestSkinActions(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.addClassCleanup(cls.app.setStyleSheet, cls.app.styleSheet())
        cls.addClassCleanup(cls.app.setPalette, cls.app.palette())
        cls.addClassCleanup(cls.app.setStyle, cls.app.style().objectName())
        if hasattr(cls.app.styleHints(), 'setColorScheme'):
            cls.addClassCleanup(cls.app.styleHints().setColorScheme, cls.app.styleHints().colorScheme())
        apply_style(cls.app)

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('studio.devices.DATA', self.root))
        self.enterContext(patch('studio.editor.default_photo', return_value=None))
        self.warning = self.enterContext(patch.object(QMessageBox, 'warning'))
        self.w = Studio()
        self.addCleanup(self.w.close)
        self.w.setAttribute(Qt.WA_DontShowOnScreen)
        self.w.resize(877, 582)
        self.w.show()
        self.w.list.setCurrentRow(next(i for i, p in enumerate(PHONES) if p.code == 'RM-320'))
        self.w.skin.trigger()
        # Hidden widgets need logical activation to receive window shortcuts.
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', DeprecationWarning)
            self.app.setActiveWindow(self.w)
        self.app.processEvents()
        self.app.processEvents()
        self.ed = self.w.editor
        self.assertTrue(self.ed.skinfile.is_relative_to(self.root))

    def tearDown(self):
        self.warning.assert_not_called()

    def click(self, button):
        QTest.mouseClick(button, Qt.LeftButton)
        self.app.processEvents()

    def type_size(self, field, value):
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, str(value))
        self.assertNotEqual(field.value(), value)

    def size_on_disk(self):
        return json.loads(self.ed.skinfile.read_text(encoding='utf-8'))['size']

    def test_region_angles_survive_reload_and_export_only_on_the_selected_slide(self):
        ed = self.ed
        self.type_size(ed.angle_field, 180)
        self.click(ed.save_button)
        self.w.view.setCurrentText('Media')
        self.assertEqual(self.w.face.angles, {})
        self.w.view.setCurrentText('Keypad')
        # A rotated generic skin is a custom skin even if every point is unchanged.
        self.assertEqual(ed.angle_field.value(), 180)
        ed.pick('f6')
        self.assertEqual(ed.angle_field.value(), 0)
        self.click(ed.turn_left)
        self.assertEqual(self.w.face.angles, {'display': 180, 'f6': -90})
        path = self.root / 'rotated.skin.json'
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(path), '')):
            ed.export()
        with patch.object(ed, 'confirm', return_value=True):
            ed.reset()
            self.assertEqual(self.w.face.angles, {})
            with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(path), '')):
                ed.open_file()
        self.assertEqual(self.w.face.angles, {'display': 180, 'f6': -90})
        self.assertEqual(ed.angle_field.value(), 180)
        self.assertEqual(len(load_skin(path, with_size=True)), 3)
        saved = json.loads(path.read_text())
        for invalid in ([], {'display': True}, {'display': 360}, {'missing': 90}):
            with self.subTest(angles=invalid):
                path.write_text(json.dumps({**saved, 'angles': invalid}))
                with self.assertRaises(ValueError):
                    load_skin(path)

    def test_pinned_actions_at_minimum_size(self):
        buttons = (self.ed.save_button, self.ed.reset_button, self.ed.done_button,
                   self.ed.load_button, self.ed.export_button)
        bar = self.ed.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        positions = [b.mapTo(self.w, QPoint()) for b in buttons]
        for offset in (bar.maximum(), 0):
            bar.setValue(offset)
            self.app.processEvents()
            for b, pos in zip(buttons, positions):
                with self.subTest(action=b.text(), offset=offset):
                    self.assertTrue(b.isVisible() and b.isEnabled())
                    self.assertFalse(self.ed.scroll.isAncestorOf(b))
                    self.assertEqual(b.mapTo(self.w, QPoint()), pos)
                    self.assertTrue(self.w.rect().contains(QRect(pos, b.size())))
        self.click(self.ed.done_button)
        self.assertFalse(self.w.editing)
        self.assertFalse(self.w.skin.isChecked())
        self.assertFalse(self.ed.isVisible())

    def test_save_shortcut_and_view_isolation(self):
        keypad = self.ed.skinfile
        self.type_size(self.ed.width_field, 86)
        self.click(self.ed.save_button)
        self.assertEqual(self.size_on_disk(), [86, 100])
        self.assertIn('(Keypad)', self.w.info.text())
        self.w.view.setCurrentText('Media')
        self.app.processEvents()
        self.assertNotEqual(self.ed.skinfile, keypad)
        self.type_size(self.ed.height_field, 121)
        QTest.keyClick(self.ed.height_field, Qt.Key_S, Qt.ControlModifier)
        self.app.processEvents()
        self.assertIn('(Media)', self.w.info.text())
        self.assertEqual(self.size_on_disk(), [100, 121])
        self.w.view.setCurrentText('Keypad')
        self.app.processEvents()
        self.assertEqual(self.ed.skinfile, keypad)
        self.assertEqual(self.w.face.skin_size, (86, 100))

    def test_export_cancel_reset_confirm_reset_and_reload(self):
        self.ed.width_field.setValue(115)
        self.click(self.ed.save_button)
        saved = self.ed.skinfile.read_bytes()
        path = self.root / 'export.skin.json'
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(path), '')):
            self.click(self.ed.export_button)
        self.assertEqual(json.loads(path.read_bytes()), json.loads(saved))
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.No) as ask:
            self.click(self.ed.reset_button)
            ask.assert_called_once()
            self.assertEqual(ask.call_args.args[-1], QMessageBox.No)
            self.assertEqual(self.ed.skinfile.read_bytes(), saved)
            self.assertEqual(self.w.face.skin_size, (115, 100))
            ask.return_value = QMessageBox.Yes
            self.click(self.ed.reset_button)
            self.assertEqual(self.size_on_disk(), [100, 100])
            self.assertEqual(self.w.face.skin_size, (100, 100))
            with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(path), '')):
                self.click(self.ed.load_button)
            self.assertEqual(ask.call_count, 3)
            self.assertEqual(self.w.face.skin_size, (115, 100))
            self.assertEqual(self.size_on_disk(), [115, 100])
