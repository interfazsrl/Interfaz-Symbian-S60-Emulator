"""Verify the responsive help and first-run branding without using a real engine."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLabel,
    QLineEdit,
    QListView,
    QStyle,
    QStyleOptionFrame,
    QToolButton,
    QTreeView,
)

from app import Studio, applyStyle
from studio import __version__, devices
from studio.help_dialog import TOPICS, AboutDialog, HelpDialog


class InterfaceTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        applyStyle(cls.app)

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(devices, "DATA", root))
        self.engine = self.enterContext(patch("machine.ready", return_value=False))
        self.window = Studio()
        self.addCleanup(self.window.close)
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.show()
        self.app.processEvents()

    def testBrandVersionAndFirstRun(self):
        tag = "v" + __version__
        self.assertIn(tag, self.window.windowTitle())
        word = self.window.side.findChild(QLabel, "brand")
        version = self.window.side.findChild(QLabel, "version")
        self.assertEqual(version.text(), tag)
        self.assertLess(word.geometry().right(), version.x())
        self.assertTrue(word.y() <= version.geometry().center().y() <= word.geometry().bottom())
        brandY = word.mapTo(self.window, word.rect().topLeft()).y()
        titleY = self.window.title.mapTo(self.window, self.window.title.rect().topLeft()).y()
        self.assertLessEqual(abs(brandY - titleY), 1)
        self.assertIn("Setup Engine.cmd", self.window.info.text())
        self.assertTrue(self.window.add.isEnabled())
        self.assertTrue(self.window.skin.isEnabled())
        self.engine.return_value = True
        self.window.state()
        self.assertNotIn("Setup Engine.cmd", self.window.info.text())

    def testNewFolderNameFitsInsideFilePickerRow(self):
        for mode, viewClass, viewName in (
            (QFileDialog.Detail, QTreeView, "treeView"),
            (QFileDialog.List, QListView, "listView"),
        ):
            with self.subTest(view=viewName):
                folder = devices.DATA / viewName
                folder.mkdir()
                picker = QFileDialog(self.window, "Download to folder")
                self.addCleanup(picker.close)
                picker.setAttribute(Qt.WA_DontShowOnScreen)
                picker.setOption(QFileDialog.DontUseNativeDialog)
                picker.setFileMode(QFileDialog.Directory)
                picker.setDirectory(str(folder))
                picker.setViewMode(mode)
                picker.show()
                self.app.processEvents()
                view = picker.findChild(viewClass, viewName)
                picker.findChild(QToolButton, "newFolderButton").click()
                for attempt in range(100):
                    QTest.qWait(10)
                    editor = view.findChild(QLineEdit)
                    if editor and editor.isVisible():
                        break
                self.assertIsNotNone(editor)
                self.assertTrue(editor.isVisible())
                option = QStyleOptionFrame()
                editor.initStyleOption(option)
                contents = editor.style().subElementRect(QStyle.SE_LineEditContents, option, editor)
                self.assertGreaterEqual(contents.height(), editor.fontMetrics().height())
                editor.selectAll()
                QTest.keyClicks(editor, "Game assets")
                QTest.keyClick(editor, Qt.Key_Return)
                self.app.processEvents()
                self.assertTrue((folder / "Game assets").is_dir())
                picker.close()

    def testPhoneMenuAndAbout(self):
        window = self.window
        self.assertEqual(window.camera.text(), "Host camera")
        self.assertNotIn("Windows", str(TOPICS))
        self.assertFalse(
            any("Windows" in action.text() + action.toolTip() for action in window.menu.actions())
        )
        menu = window.menu
        entries = window.menuBar().actions()
        self.assertEqual(
            [menuAction.text() for menuAction in entries], ["File", "Edit", "View", "Help"]
        )
        helpMenu = entries[-1].menu()
        self.assertEqual(helpMenu.actions()[-1], window.about)
        self.assertLess(window.menuButton.geometry().right(), window.title.x())
        self.assertEqual(
            list(menu.sections), ["Files", "Controls", "Hardware", "Developer Options"]
        )
        for width in (877, 1170):
            window.resize(width, 630)
            window.move(700 - window.width(), 20)
            self.app.processEvents()
            window.menuButton.click()
            menu.animation.setCurrentTime(menu.animation.duration())
            self.app.processEvents()
            self.assertTrue(menu.isVisible())
            self.assertEqual(menu.x(), 0)
            self.assertEqual(menu.y(), 0)
            self.assertEqual(menu.height(), window.face.height())
            self.assertEqual(window.menuButton.accessibleName(), "Close device menu")
            menu.sections["Controls"][0].click()
            self.assertTrue(menu.sections["Controls"][1].isVisible())
            QTest.keyClick(menu, Qt.Key_Escape)
            menu.animation.setCurrentTime(menu.animation.duration())
            self.app.processEvents()
            self.assertFalse(menu.isVisible())
        window.aboutWindow = AboutDialog(window)
        window.aboutWindow.setAttribute(Qt.WA_DontShowOnScreen)
        window.about.trigger()
        self.assertTrue(window.aboutWindow.isVisible())
        labels = [textLabel.text() for textLabel in window.aboutWindow.findChildren(QLabel)]
        self.assertIn("Version " + __version__, labels)
        self.assertIn("Created by INTERFAZ SRL", labels)
        QTest.keyClick(window.aboutWindow, Qt.Key_Escape)
        self.assertFalse(window.aboutWindow.isVisible())

    def testDrawerSectionsExpandIndependentlyAndScroll(self):
        window = self.window
        window.resize(877, 800)
        window.menuButton.click()
        menu = window.menu
        menu.animation.setCurrentTime(menu.animation.duration())
        QTest.qWait(30)
        scroll = menu.scroll
        bar = scroll.verticalScrollBar()
        self.assertFalse(bar.isVisible())
        window.autoCamera.setText("Automatic camera access " * 4)
        for row, group in menu.sections.values():
            row.click()
            QTest.qWait(30)
            self.assertTrue(group.isVisible())
            top = group.mapTo(scroll.viewport(), group.rect().topLeft())
            self.assertTrue(
                scroll.viewport().rect().contains(group.rect().translated(top)), row.text()
            )
        self.assertTrue(
            all(row.isChecked() and group.isVisible() for row, group in menu.sections.values())
        )
        self.assertTrue(bar.isVisible())
        self.assertGreater(bar.value(), 0)
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
        bar.setValue(0)
        menu.sections["Files"][0].click()
        for name, (row, group) in menu.sections.items():
            self.assertEqual(group.isVisible(), name != "Files")
            self.assertEqual(row.isChecked(), name != "Files")
        window.resize(877, 582)
        QTest.qWait(30)
        bar.setValue(bar.maximum())
        last = menu.sections["Developer Options"][1]
        self.assertTrue(
            scroll.viewport()
            .rect()
            .contains(last.mapTo(scroll.viewport(), last.rect().bottomLeft()))
        )
        self.assertEqual(menu.height(), window.face.height())

    def testSidebarFooterAlignmentAndReset(self):
        window = self.window
        window.list.setCurrentRow(devices.PHONES.index(devices.DEFAULT_PHONE))
        self.app.processEvents()
        self.assertEqual(window.splitter.handleWidth(), 1)
        self.assertTrue(window.side.isAncestorOf(window.add))
        self.assertEqual(window.view.parentWidget().objectName(), "bottom")
        self.assertFalse(hasattr(window, "uptime"))
        self.assertFalse(hasattr(window, "note"))
        self.assertFalse(
            any("NOKIA PHONES" in textLabel.text() for textLabel in window.findChildren(QLabel))
        )
        for width, side in [(1170, 340), (877, 206), (1170, 288)]:
            window.resize(width, 676)
            window.splitter.moveSplitter(side, 1)
            window.info.setText("Ready")
            for _ in range(5):
                self.app.processEvents()
            self.assertEqual(window.side.width(), side)
            self.assertEqual(window.add.width(), side - 24)
            self.assertEqual(window.add.x(), 12)
            self.assertEqual(window.view.x(), 12)
            self.assertEqual(window.sideFooter.height() - window.add.y() - window.add.height(), 12)
            self.assertEqual(
                window.view.parentWidget().height() - window.view.y() - window.view.height(), 12
            )
            self.assertEqual(window.sideFooter.height(), window.footer.height())
            self.assertEqual(window.add.y(), window.view.y())
            window.info.setText("A long status message. " * 6)
            for _ in range(5):
                self.app.processEvents()
            self.assertEqual(window.add.height(), window.view.height())
            self.assertEqual(
                window.add.mapTo(window, window.add.rect().center()).y(),
                window.view.mapTo(window, window.view.rect().center()).y(),
            )
            self.assertEqual(window.layoutSettings.value("sidebarWidth"), side)
        QTest.mouseDClick(window.divider, Qt.LeftButton)
        self.app.processEvents()
        self.assertEqual(window.side.width(), 224)
        self.assertFalse(window.layoutSettings.contains("sidebarWidth"))

    def testFpsCountsPaintedFramesOnly(self):
        window = self.window
        face = window.face
        self.assertTrue(face.fps.isHidden())
        face.startFps(10.0)
        frame = QImage(240, 320, QImage.Format_RGB32)
        frame.fill(Qt.black)
        window.showFrame(frame)
        window.showFrame(frame)
        self.app.processEvents()
        face.repaint()
        face.updateFps(11.0)
        self.assertEqual(face.fps.text(), "1 FPS")
        self.assertEqual(face.fps.x() + face.fps.width(), face.width() - 14)
        self.assertTrue(face.fps.testAttribute(Qt.WA_TransparentForMouseEvents))
        face.updateFps(12.0)
        self.assertEqual(face.fps.text(), "0 FPS")
        window.resize(980, 670)
        self.app.processEvents()
        self.assertEqual(face.fps.x() + face.fps.width(), face.width() - 14)

    def testHelpNavigationAndResize(self):
        dialog = HelpDialog(self.window)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.helpWindow = dialog
        self.window.help.trigger()
        dialog.resize(780, 560)
        self.app.processEvents()
        self.assertTrue(dialog.isVisible())
        self.assertFalse(dialog.isModal())
        self.assertTrue(dialog.isSizeGripEnabled())
        self.assertTrue(dialog.topics.isVisible())
        self.assertFalse(dialog.picker.isVisible())
        self.assertFalse(dialog.previous.isEnabled())
        self.assertIn(
            "Setup Engine.cmd", dialog.scroll.widget().findChild(QLabel, "stepText").text()
        )
        initialWidth = dialog.side.width()
        dialog.split.moveSplitter(initialWidth + 35, 1)
        self.assertGreater(dialog.side.width(), initialWidth)
        dialog.resize(395, 350)
        self.app.processEvents()
        self.assertTrue(dialog.picker.isVisible())
        self.assertFalse(dialog.side.isVisible())
        self.assertGreater(dialog.scroll.verticalScrollBar().maximum(), 0)
        dialog.scroll.verticalScrollBar().setValue(50)
        dialog.next.click()
        self.app.processEvents()
        self.assertEqual(dialog.picker.currentIndex(), 1)
        self.assertEqual(dialog.scroll.verticalScrollBar().value(), 0)
        dialog.previous.click()
        self.assertEqual(dialog.picker.currentIndex(), 0)
        for topicIndex, (topic, title, steps) in enumerate(TOPICS):
            with self.subTest(topic=topic):
                dialog.picker.setCurrentIndex(topicIndex)
                self.app.processEvents()
                self.assertEqual(dialog.topics.currentRow(), topicIndex)
                self.assertEqual(dialog.title.text(), title)
                numbers = dialog.scroll.widget().findChildren(QLabel, "stepNumber")
                self.assertEqual(
                    [numberLabel.text() for numberLabel in numbers],
                    [str(stepIndex + 1) for stepIndex in range(len(steps))],
                )
                self.assertEqual(dialog.scroll.horizontalScrollBar().maximum(), 0)
        self.assertFalse(dialog.next.isEnabled())
        dialog.resize(820, 600)
        self.app.processEvents()
        self.assertTrue(dialog.topics.isVisible())
        self.assertEqual(dialog.topics.currentRow(), len(TOPICS) - 1)
        dialog.close()
        self.assertFalse(dialog.isVisible())
        self.assertTrue(self.window.isVisible())
