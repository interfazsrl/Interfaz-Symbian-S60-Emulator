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
from studio.design import applyStyle
from studio.devices import PHONES
from studio.skins import loadSkin


class TestSkinActions(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.addClassCleanup(cls.app.setStyleSheet, cls.app.styleSheet())
        cls.addClassCleanup(cls.app.setPalette, cls.app.palette())
        cls.addClassCleanup(cls.app.setStyle, cls.app.style().objectName())
        if hasattr(cls.app.styleHints(), "setColorScheme"):
            cls.addClassCleanup(
                cls.app.styleHints().setColorScheme, cls.app.styleHints().colorScheme()
            )
        applyStyle(cls.app)

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("studio.devices.DATA", self.root))
        self.enterContext(patch("studio.editor.defaultPhoto", return_value=None))
        self.warning = self.enterContext(patch.object(QMessageBox, "warning"))
        self.studioWindow = Studio()
        self.addCleanup(self.studioWindow.close)
        self.studioWindow.setAttribute(Qt.WA_DontShowOnScreen)
        self.studioWindow.resize(877, 582)
        self.studioWindow.show()
        self.studioWindow.list.setCurrentRow(
            next(
                phoneIndex
                for phoneIndex, candidatePhone in enumerate(PHONES)
                if candidatePhone.code == "RM-320"
            )
        )
        self.studioWindow.skin.trigger()
        # Hidden widgets need logical activation to receive window shortcuts.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            self.app.setActiveWindow(self.studioWindow)
        self.app.processEvents()
        self.app.processEvents()
        self.skinEditor = self.studioWindow.editor
        self.assertTrue(self.skinEditor.skinfile.is_relative_to(self.root))

    def tearDown(self):
        self.warning.assert_not_called()

    def click(self, button):
        QTest.mouseClick(button, Qt.LeftButton)
        self.app.processEvents()

    def typeSize(self, field, value):
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, str(value))
        self.assertNotEqual(field.value(), value)

    def sizeOnDisk(self):
        return json.loads(self.skinEditor.skinfile.read_text(encoding="utf-8"))["size"]

    def testRegionAnglesSurviveReloadAndExportOnlyOnTheSelectedSlide(self):
        skinEditor = self.skinEditor
        self.typeSize(skinEditor.angleField, 180)
        self.click(skinEditor.saveButton)
        self.studioWindow.view.setCurrentText("Media")
        self.assertEqual(self.studioWindow.face.angles, {})
        self.studioWindow.view.setCurrentText("Keypad")
        # A rotated generic skin is a custom skin even if every point is unchanged.
        self.assertEqual(skinEditor.angleField.value(), 180)
        skinEditor.pick("f6")
        self.assertEqual(skinEditor.angleField.value(), 0)
        self.click(skinEditor.turnLeft)
        self.assertEqual(self.studioWindow.face.angles, {"display": 180, "f6": -90})
        path = self.root / "rotated.skin.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            skinEditor.export()
        with patch.object(skinEditor, "confirm", return_value=True):
            skinEditor.reset()
            self.assertEqual(self.studioWindow.face.angles, {})
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
                skinEditor.openFile()
        self.assertEqual(self.studioWindow.face.angles, {"display": 180, "f6": -90})
        self.assertEqual(skinEditor.angleField.value(), 180)
        self.assertEqual(len(loadSkin(path, withSize=True)), 3)
        saved = json.loads(path.read_text())
        for invalid in ([], {"display": True}, {"display": 360}, {"missing": 90}):
            with self.subTest(angles=invalid):
                path.write_text(json.dumps({**saved, "angles": invalid}))
                with self.assertRaises(ValueError):
                    loadSkin(path)

    def testPinnedActionsAtMinimumSize(self):
        buttons = (
            self.skinEditor.saveButton,
            self.skinEditor.resetButton,
            self.skinEditor.doneButton,
            self.skinEditor.loadButton,
            self.skinEditor.exportButton,
        )
        bar = self.skinEditor.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        positions = [toolbarButton.mapTo(self.studioWindow, QPoint()) for toolbarButton in buttons]
        for offset in (bar.maximum(), 0):
            bar.setValue(offset)
            self.app.processEvents()
            for toolbarButton, position in zip(buttons, positions):
                with self.subTest(action=toolbarButton.text(), offset=offset):
                    self.assertTrue(toolbarButton.isVisible() and toolbarButton.isEnabled())
                    self.assertFalse(self.skinEditor.scroll.isAncestorOf(toolbarButton))
                    self.assertEqual(toolbarButton.mapTo(self.studioWindow, QPoint()), position)
                    self.assertTrue(
                        self.studioWindow.rect().contains(QRect(position, toolbarButton.size()))
                    )
        self.click(self.skinEditor.doneButton)
        self.assertFalse(self.studioWindow.editing)
        self.assertFalse(self.studioWindow.skin.isChecked())
        self.assertFalse(self.skinEditor.isVisible())

    def testSaveShortcutAndViewIsolation(self):
        keypad = self.skinEditor.skinfile
        self.typeSize(self.skinEditor.widthField, 86)
        self.click(self.skinEditor.saveButton)
        self.assertEqual(self.sizeOnDisk(), [86, 100])
        self.assertIn("(Keypad)", self.studioWindow.info.text())
        self.studioWindow.view.setCurrentText("Media")
        self.app.processEvents()
        self.assertNotEqual(self.skinEditor.skinfile, keypad)
        self.typeSize(self.skinEditor.heightField, 121)
        QTest.keyClick(self.skinEditor.heightField, Qt.Key_S, Qt.ControlModifier)
        self.app.processEvents()
        self.assertIn("(Media)", self.studioWindow.info.text())
        self.assertEqual(self.sizeOnDisk(), [100, 121])
        self.studioWindow.view.setCurrentText("Keypad")
        self.app.processEvents()
        self.assertEqual(self.skinEditor.skinfile, keypad)
        self.assertEqual(self.studioWindow.face.skinSize, (86, 100))

    def testExportCancelResetConfirmResetAndReload(self):
        self.skinEditor.widthField.setValue(115)
        self.click(self.skinEditor.saveButton)
        saved = self.skinEditor.skinfile.read_bytes()
        path = self.root / "export.skin.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            self.click(self.skinEditor.exportButton)
        self.assertEqual(json.loads(path.read_bytes()), json.loads(saved))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask:
            self.click(self.skinEditor.resetButton)
            ask.assert_called_once()
            self.assertEqual(ask.call_args.args[-1], QMessageBox.No)
            self.assertEqual(self.skinEditor.skinfile.read_bytes(), saved)
            self.assertEqual(self.studioWindow.face.skinSize, (115, 100))
            ask.return_value = QMessageBox.Yes
            self.click(self.skinEditor.resetButton)
            self.assertEqual(self.sizeOnDisk(), [100, 100])
            self.assertEqual(self.studioWindow.face.skinSize, (100, 100))
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
                self.click(self.skinEditor.loadButton)
            self.assertEqual(ask.call_count, 3)
            self.assertEqual(self.studioWindow.face.skinSize, (115, 100))
            self.assertEqual(self.sizeOnDisk(), [115, 100])
