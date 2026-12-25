"""Per-device keyboard routing with synthetic settings and no running VM."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, call, patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QImage, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from app import Studio
from studio.devices import PHONES
from studio.keymap import qcode
from studio.shortcuts import KeyboardDialog, loadMap


class TestShortcuts(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("studio.devices.DATA", self.data))
        self.enterContext(patch("app.poweroff"))
        self.enterContext(patch("app.Runner"))
        self.window = Studio()
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.show()
        self.addCleanup(self.window.close)
        self.addCleanup(setattr, self.window, "worker", None)
        self.select("RM-320")

    def select(self, code):
        self.window.list.setCurrentRow(
            next(
                phoneIndex
                for phoneIndex, candidatePhone in enumerate(PHONES)
                if candidatePhone.code == code
            )
        )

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
        self.window.worker = SimpleNamespace(action="run", stopping=False, send=send)
        self.window.face.frame = QImage(240, 320, QImage.Format_RGB32)
        return send

    def testWasdSwapPersistsAndReachesThePhone(self):
        shortcutDialog = self.dialog()
        moves = [
            ("up", Qt.Key_W, Qt.Key_Up),
            ("left", Qt.Key_A, Qt.Key_Left),
            ("down", Qt.Key_S, Qt.Key_Down),
            ("right", Qt.Key_D, Qt.Key_Right),
        ]
        for action, key, arrow in moves:
            self.assign(shortcutDialog, action, key)
            self.assertEqual(shortcutDialog.bindings[arrow], chr(key).lower())
            self.assertEqual(shortcutDialog.bindings[key], action)
        shortcutDialog.save()
        self.select("RM-159")
        self.assertEqual(self.window.workspace.keys[Qt.Key_W], "w")
        self.select("RM-320")
        window = self.window
        other = QSettings(str(self.data / "layout.ini"), QSettings.IniFormat)
        self.assertEqual(
            loadMap(other, window.phone, window.workspace.defaultKeys), shortcutDialog.bindings
        )
        shortcuts = self.dialog(False)
        for action, key, _ in moves:
            self.assertEqual(shortcuts.rows[action].text(1), chr(key))
        shortcuts.close()
        send = self.running()
        for action, key, _ in moves:
            QTest.keyClick(window.face, key)
            self.assertEqual(
                send.call_args_list, [call("key", action, True), call("key", action, False)]
            )
            self.assertFalse(window.face.down)
            send.reset_mock()

    def testEscBackAndClearAreSeparateAndResetRestoresAliases(self):
        shortcutDialog = self.dialog()
        self.assign(shortcutDialog, "f7", Qt.Key_Escape)
        self.assign(shortcutDialog, "f6", Qt.Key_Insert)
        shortcutDialog.save()
        self.select("RM-55")
        self.select("RM-320")
        window = self.window
        for key in (Qt.Key_F7, Qt.Key_Return, Qt.Key_Enter, Qt.Key_F6):
            self.assertNotIn(key, window.workspace.keys)
        shortcuts = self.dialog(False)
        self.assertIn("Back", shortcuts.rows["f7"].text(0))
        self.assertEqual(shortcuts.rows["f7"].text(1), "Esc")
        shortcuts.close()
        send = self.running()
        for key, action in (
            (Qt.Key_Escape, "f7"),
            (Qt.Key_Backspace, "backspace"),
            (Qt.Key_Insert, "f6"),
        ):
            QTest.keyClick(window.face, key)
            send.assert_called_with("key", qcode(window.phone, action), False)
        reset = self.dialog()
        reset.reset()
        reset.save()
        self.assertEqual(window.workspace.keys, window.workspace.defaultKeys)
        self.assertFalse(window.layoutSettings.contains("keys/" + window.phone.profileId))

    def testUnboundActionConflictRequiresConfirmationAndCannotReappear(self):
        shortcutDialog = self.dialog()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel):
            self.assign(shortcutDialog, "tab", Qt.Key_A)
            self.assertEqual(shortcutDialog.bindings[Qt.Key_A], "a")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.assign(shortcutDialog, "tab", Qt.Key_A)
        self.assign(shortcutDialog, "tab", Qt.Key_Insert)
        shortcutDialog.save()
        self.select("RM-55")
        self.select("RM-320")
        self.assertNotIn(Qt.Key_A, self.window.workspace.keys)
        self.assertNotIn("a", self.dialog(False).rows)

    def testMoveOneAliasLeavesOtherAliasesIntact(self):
        shortcutDialog = self.dialog()
        self.assign(shortcutDialog, "tab", Qt.Key_F6)
        shortcutDialog.save()
        self.select("NHL-10")
        self.select("RM-320")
        self.assertEqual(self.window.workspace.keys[Qt.Key_F6], "tab")
        self.assertEqual(self.window.workspace.keys[Qt.Key_Return], "f6")
        self.assertEqual(self.window.workspace.keys[Qt.Key_Enter], "f6")

    def testN93FlipCustomizationDoesNotChange808LockOrE72Symbols(self):
        window = self.window
        self.select("RM-55")
        shortcutDialog = self.dialog()
        self.assign(shortcutDialog, "flip-landscape", Qt.Key_F1)
        shortcutDialog.save()
        QTest.keyClick(window.face, Qt.Key_F13)
        self.assertEqual(window.view.currentText(), "Open")
        for key, view in [
            (Qt.Key_F1, "Landscape"),
            (Qt.Key_F17, "Camera 90"),
            (Qt.Key_F14, "Open"),
        ]:
            QTest.keyClick(window.face, key)
            self.assertEqual(window.view.currentText(), view)
        self.select("RM-807")
        helpDialog = self.dialog(False)
        self.assertEqual(helpDialog.rows["lock"].text(1), "F13")
        self.assertNotIn("flip-open", helpDialog.rows)
        helpDialog.close()
        self.select("RM-530")
        self.assertEqual(window.workspace.keys[Qt.Key_F14], "sym")
        e72 = self.dialog()
        self.assign(e72, "fn", Qt.Key_Insert)
        e72.save()
        send = self.running()
        for key, action in [
            (Qt.Key_F14, "sym"),
            (Qt.Key_Insert, "fn"),
            (Qt.Key_R, "r"),
            (Qt.Key_Comma, "comma"),
            (Qt.Key_Shift, "shift"),
        ]:
            QTest.keyClick(window.face, key)
            send.assert_called_with("key", qcode(window.phone, action), False)

    def testE71UnlockFromKeyboardAndSkin(self):
        self.select("RM-346")
        self.app.processEvents()
        face = self.window.face
        send = self.running()
        expected = [
            call("key", "f5", True),
            call("key", "f5", False),
            call("key", "alt_r", True),
            call("key", "alt_r", False),
        ]
        QTest.keyClick(face, Qt.Key_F5)
        QTest.keyClick(face, Qt.Key_F1)
        self.assertEqual(send.call_args_list, expected)
        send.reset_mock()
        for horizontal, vertical in ((165, 873), (144, 1366)):
            position = face.local((horizontal / 937, vertical / 1678)).toPoint()
            QTest.mouseClick(face, Qt.LeftButton, Qt.NoModifier, position)
        self.assertEqual(send.call_args_list, expected)
        self.assertFalse(face.down)

    def testE71FunctionKeyCanBeReassignedWithoutChangingOtherPhones(self):
        self.select("RM-346")
        shortcutDialog = self.dialog()
        shortcutDialog.search.setText("Fn")
        self.assertFalse(shortcutDialog.rows["fn"].isHidden())
        self.assertEqual(shortcutDialog.rows["fn"].text(1), "F1")
        self.assign(shortcutDialog, "fn", Qt.Key_Insert)
        shortcutDialog.save()
        self.select("RM-530")
        self.assertEqual(self.window.workspace.keys[Qt.Key_F1], "fn")
        self.select("RM-320")
        self.assertNotIn("fn", self.window.workspace.keys.values())
        self.select("RM-346")
        self.assertNotIn(Qt.Key_F1, self.window.workspace.keys)
        self.assertEqual(self.window.workspace.keys[Qt.Key_Insert], "fn")
        shortcuts = self.dialog(False)
        shortcutName = QKeySequence(Qt.Key_Insert).toString(QKeySequence.NativeText)
        self.assertEqual(shortcuts.rows["fn"].text(1), shortcutName)
        shortcuts.close()
        send = self.running()
        QTest.keyClick(self.window.face, Qt.Key_Insert)
        send.assert_called_with("key", qcode(self.window.phone, "fn"), False)

    def testHelpIncludesOnlyActiveRoutableKeysForEachPhone(self):
        window = self.window
        for phoneIndex, phone in enumerate(PHONES):
            window.list.setCurrentRow(phoneIndex)
            with self.subTest(phone=phone.code):
                shortcuts = self.dialog(False)
                self.assertEqual(set(shortcuts.rows), set(window.workspace.keys.values()))
                self.assertTrue(all(row.text(1) != "—" for row in shortcuts.rows.values()))
                shortcuts.close()

    def testInvalidOrStaleSettingsDoNotHideDefaults(self):
        window = self.window
        settings = window.layoutSettings
        for raw in (
            "invalid",
            "[]",
            json.dumps(
                {
                    "flip-camera": 70,
                    "display": 65,
                    "f5": True,
                    "up": [int(Qt.Key_Control)],
                    "down": None,
                }
            ),
        ):
            settings.setValue("keys/" + window.phone.profileId, raw)
            self.assertEqual(
                loadMap(settings, window.phone, window.workspace.defaultKeys),
                window.workspace.defaultKeys,
            )
        settings.setValue("keys/" + window.phone.profileId, json.dumps({"up": int(Qt.Key_Insert)}))
        self.assertEqual(
            loadMap(settings, window.phone, window.workspace.defaultKeys)[Qt.Key_Insert], "up"
        )
