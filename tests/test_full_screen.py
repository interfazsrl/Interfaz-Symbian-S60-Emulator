"""Exercise mouse-only full screen without sending controls to the phone."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app import Studio
from studio import devices


class FullScreenTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(devices, "DATA", directory))
        self.enterContext(patch("machine.ready", return_value=False))
        self.window = Studio()
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(self.window.close)
        self.window.show()
        self.application.processEvents()

    def testBlackBackgroundAndMouseExitKeepPersonalLayout(self):
        window = self.window
        workspace = window.workspace
        workspace.toggles["Header"].trigger()
        workspace.toggles["Footer"].trigger()
        self.application.processEvents()
        previousSize = window.size()
        previousPhone = window.phone
        previousKeys = workspace.keys.copy()
        self.assertTrue(workspace.fullScreen.shortcut().isEmpty())
        self.assertIn(workspace.fullScreen, workspace.menus[2].actions())
        workspace.fullScreen.trigger()
        self.application.processEvents()
        self.assertTrue(window.isFullScreen())
        self.assertTrue(workspace.exitButton.isVisible())
        self.assertEqual(workspace.exitButton.text(), "Exit full screen")
        for panel in (window.menuBar(), window.side, window.footer, window.header):
            self.assertTrue(panel.isHidden())
        image = window.face.grab().toImage()
        self.assertEqual(image.pixelColor(2, 2).name(), "#000000")
        self.assertEqual(image.pixelColor(2, image.height() - 3).name(), "#000000")
        QTest.mouseClick(workspace.exitButton, Qt.LeftButton)
        self.application.processEvents()
        self.assertFalse(window.isFullScreen())
        self.assertFalse(workspace.exitButton.isVisible())
        self.assertTrue(window.menuBar().isVisible())
        self.assertTrue(window.side.isVisible())
        self.assertTrue(window.header.isHidden())
        self.assertTrue(window.footer.isHidden())
        self.assertEqual(window.size(), previousSize)
        self.assertIs(window.phone, previousPhone)
        self.assertEqual(workspace.keys, previousKeys)
        self.assertNotEqual(window.face.grab().toImage().pixelColor(2, 2).name(), "#000000")

    def testMaximizedWindowAndEditorReturnAfterExit(self):
        window = self.window
        window.showMaximized()
        window.skin.trigger()
        self.application.processEvents()
        window.face.shape = "poly"
        window.face.drawing = [[0.35, 0.6], [0.45, 0.7]]
        window.face.zoom = 1.5
        window.face.pan = QPointF(12, 16)
        window.workspace.fullScreen.trigger()
        self.application.processEvents()
        self.assertFalse(window.editing)
        self.assertTrue(window.editor.isHidden())
        self.assertEqual(window.face.drawing, [])
        window.workspace.exitButton.click()
        self.application.processEvents()
        self.assertTrue(window.isMaximized())
        self.assertTrue(window.editing)
        self.assertTrue(window.editor.isVisible())
        self.assertEqual(window.face.drawing, [[0.35, 0.6], [0.45, 0.7]])
        self.assertEqual(window.face.zoom, 1.5)
        self.assertEqual(window.face.pan, QPointF(12, 16))
