"""Per-device keyboard routing with synthetic settings and no running VM."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import call, Mock, patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from app import Studio
from studio.devices import PHONES
from studio.keymap import qcode
from studio.shortcuts import KeyboardDialog, load_map


class TestShortcuts(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('studio.devices.DATA', self.data))
        self.enterContext(patch('app.poweroff'))
        self.enterContext(patch('app.Runner'))
        self.window = Studio()
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.show()
        self.addCleanup(self.window.close)
        self.addCleanup(setattr, self.window, 'worker', None)
        self.select('RM-320')

    def select(self, code):
        self.window.list.setCurrentRow(next(i for i, p in enumerate(PHONES) if p.code == code))

    def dialog(self, edit=True):
        dialog = KeyboardDialog(self.window, edit)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.close)
        return dialog

    def assign(self, dialog, action, key):
        dialog.tree.setCurrentItem(dialog.rows[action])
        QTest.mouseClick(dialog.assign, Qt.LeftButton)
        self.assertEqual(dialog.capturing, action)
        QTest.keyClick(dialog.focusWidget(), key)
        self.assertIsNone(dialog.capturing)
        self.assertTrue(dialog.isVisible())

    def running(self):
        send = Mock()
        self.window.worker = SimpleNamespace(action='run', stopping=False, send=send)
        self.window.face.frame = QImage(240, 320, QImage.Format_RGB32)
        return send

    def test_wasd_swap_persists_and_reaches_the_phone(self):
        d = self.dialog()
        moves = [('up', Qt.Key_W, Qt.Key_Up), ('left', Qt.Key_A, Qt.Key_Left),
                 ('down', Qt.Key_S, Qt.Key_Down), ('right', Qt.Key_D, Qt.Key_Right)]
        for action, key, arrow in moves:
            self.assign(d, action, key)
            self.assertEqual(d.bindings[arrow], chr(key).lower())
            self.assertEqual(d.bindings[key], action)
        d.save()
        self.select('RM-159')
        self.assertEqual(self.window.workspace.keys[Qt.Key_W], 'w')
        self.select('RM-320')
        w = self.window
        other = QSettings(str(self.data/'layout.ini'), QSettings.IniFormat)
        self.assertEqual(load_map(other, w.phone, w.workspace.default_keys), d.bindings)
        shortcuts = self.dialog(False)
        for action, key, _ in moves:
            self.assertEqual(shortcuts.rows[action].text(1), chr(key))
        shortcuts.close()
        send = self.running()
        for action, key, _ in moves:
            QTest.keyClick(w.face, key)
            self.assertEqual(send.call_args_list, [call('key', action, True), call('key', action, False)])
            self.assertFalse(w.face.down)
            send.reset_mock()

    def test_esc_back_and_clear_are_separate_and_reset_restores_aliases(self):
        d = self.dialog()
        self.assign(d, 'f7', Qt.Key_Escape)
        self.assign(d, 'f6', Qt.Key_Insert)
        d.save()
        self.select('RM-55')
        self.select('RM-320')
        w = self.window
        for key in (Qt.Key_F7, Qt.Key_Return, Qt.Key_Enter, Qt.Key_F6):
            self.assertNotIn(key, w.workspace.keys)
        shortcuts = self.dialog(False)
        self.assertIn('Back', shortcuts.rows['f7'].text(0))
        self.assertEqual(shortcuts.rows['f7'].text(1), 'Esc')
        shortcuts.close()
        send = self.running()
        for key, action in ((Qt.Key_Escape, 'f7'), (Qt.Key_Backspace, 'backspace'), (Qt.Key_Insert, 'f6')):
            QTest.keyClick(w.face, key)
            send.assert_called_with('key', qcode(w.phone, action), False)
        reset = self.dialog()
        reset.reset()
        reset.save()
        self.assertEqual(w.workspace.keys, w.workspace.default_keys)
        self.assertFalse(w.layout_settings.contains('keys/'+w.phone.id))

    def test_unbound_action_conflict_requires_confirmation_and_cannot_reappear(self):
        d = self.dialog()
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Cancel):
            self.assign(d, 'tab', Qt.Key_A)
            self.assertEqual(d.bindings[Qt.Key_A], 'a')
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
            self.assign(d, 'tab', Qt.Key_A)
        self.assign(d, 'tab', Qt.Key_Insert)
        d.save()
        self.select('RM-55')
        self.select('RM-320')
        self.assertNotIn(Qt.Key_A, self.window.workspace.keys)
        self.assertNotIn('a', self.dialog(False).rows)

    def test_move_one_alias_leaves_other_aliases_intact(self):
        d = self.dialog()
        self.assign(d, 'tab', Qt.Key_F6)
        d.save()
        self.select('NHL-10')
        self.select('RM-320')
        self.assertEqual(self.window.workspace.keys[Qt.Key_F6], 'tab')
        self.assertEqual(self.window.workspace.keys[Qt.Key_Return], 'f6')
        self.assertEqual(self.window.workspace.keys[Qt.Key_Enter], 'f6')

    def test_n93_flip_customization_does_not_change_808_lock_or_e72_symbols(self):
        w = self.window
        self.select('RM-55')
        d = self.dialog()
        self.assign(d, 'flip-landscape', Qt.Key_F1)
        d.save()
        QTest.keyClick(w.face, Qt.Key_F13)
        self.assertEqual(w.view.currentText(), 'Open')
        for key, view in [(Qt.Key_F1, 'Landscape'), (Qt.Key_F17, 'Camera 90'), (Qt.Key_F14, 'Open')]:
            QTest.keyClick(w.face, key)
            self.assertEqual(w.view.currentText(), view)
        self.select('RM-807')
        help_dialog = self.dialog(False)
        self.assertEqual(help_dialog.rows['lock'].text(1), 'F13')
        self.assertNotIn('flip-open', help_dialog.rows)
        help_dialog.close()
        self.select('RM-530')
        self.assertEqual(w.workspace.keys[Qt.Key_F14], 'sym')
        e72 = self.dialog()
        self.assign(e72, 'fn', Qt.Key_Insert)
        e72.save()
        send = self.running()
        for key, action in [(Qt.Key_F14, 'sym'), (Qt.Key_Insert, 'fn'), (Qt.Key_R, 'r'),
                            (Qt.Key_Comma, 'comma'), (Qt.Key_Shift, 'shift')]:
            QTest.keyClick(w.face, key)
            send.assert_called_with('key', qcode(w.phone, action), False)

    def test_help_includes_only_active_routable_keys_for_each_phone(self):
        w = self.window
        for i, phone in enumerate(PHONES):
            w.list.setCurrentRow(i)
            with self.subTest(phone=phone.code):
                shortcuts = self.dialog(False)
                self.assertEqual(set(shortcuts.rows), set(w.workspace.keys.values()))
                self.assertTrue(all(row.text(1) != '—' for row in shortcuts.rows.values()))
                shortcuts.close()

    def test_invalid_or_stale_settings_do_not_hide_defaults(self):
        w = self.window
        settings = w.layout_settings
        for raw in ('invalid', '[]', json.dumps({'flip-camera': 70, 'display': 65, 'f5': True,
                                                  'up': [int(Qt.Key_Control)], 'down': None})):
            settings.setValue('keys/'+w.phone.id, raw)
            self.assertEqual(load_map(settings, w.phone, w.workspace.default_keys), w.workspace.default_keys)
        settings.setValue('keys/'+w.phone.id, json.dumps({'up': int(Qt.Key_Insert)}))
        self.assertEqual(load_map(settings, w.phone, w.workspace.default_keys)[Qt.Key_Insert], 'up')
