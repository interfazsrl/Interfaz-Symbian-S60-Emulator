"""Verify the responsive help and first-run branding without using a real engine."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from app import Studio, apply_style
from studio import __version__, devices
from studio.help_dialog import AboutDialog, HelpDialog, TOPICS


class InterfaceTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_style(cls.app)

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(devices, 'DATA', root))
        self.engine = self.enterContext(patch('machine.ready', return_value=False))
        self.window = Studio()
        self.addCleanup(self.window.close)
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.show()
        self.app.processEvents()

    def test_brand_version_and_first_run(self):
        tag = 'v' + __version__
        self.assertIn(tag, self.window.windowTitle())
        word = self.window.side.findChild(QLabel, 'brand')
        version = self.window.side.findChild(QLabel, 'version')
        self.assertEqual(version.text(), tag)
        self.assertLess(word.geometry().right(), version.x())
        self.assertTrue(word.y() <= version.geometry().center().y() <= word.geometry().bottom())
        brand_y = word.mapTo(self.window, word.rect().topLeft()).y()
        title_y = self.window.title.mapTo(self.window, self.window.title.rect().topLeft()).y()
        self.assertLessEqual(abs(brand_y - title_y), 1)
        self.assertIn('Setup Engine.cmd', self.window.info.text())
        self.assertTrue(self.window.add.isEnabled())
        self.assertTrue(self.window.skin.isEnabled())
        self.engine.return_value = True
        self.window.state()
        self.assertNotIn('Setup Engine.cmd', self.window.info.text())

    def test_phone_menu_and_about(self):
        w = self.window
        self.assertEqual(w.camera.text(),'Host camera')
        self.assertNotIn('Windows',str(TOPICS))
        self.assertFalse(any('Windows' in action.text()+action.toolTip() for action in w.menu.actions()))
        menu = w.menu
        menu.setAttribute(Qt.WA_DontShowOnScreen)
        self.assertEqual(menu.actions()[-2:], [w.help, w.about])
        for width in (877, 1170):
            w.resize(width, 630)
            w.move(700 - w.width(), 20)
            self.app.processEvents()
            menu.popup(menu.anchor())
            self.app.processEvents()
            self.assertTrue(menu.isVisible())
            tip = menu.mapFromGlobal(menu.anchor())
            self.assertGreater(tip.x(), menu.width() // 2)
            self.assertEqual(tip.y(), 0)
            self.assertGreater(menu.actionGeometry(w.ram).top(), 15)
            self.assertTrue(menu.rect().contains(menu.actionGeometry(w.about)))
            QTest.keyClick(menu, Qt.Key_Escape)
            self.assertFalse(menu.isVisible())
        w.about_window = AboutDialog(w)
        w.about_window.setAttribute(Qt.WA_DontShowOnScreen)
        w.about.trigger()
        self.assertTrue(w.about_window.isVisible())
        labels = [x.text() for x in w.about_window.findChildren(QLabel)]
        self.assertIn('Version ' + __version__, labels)
        self.assertIn('Created by INTERFAZ SRL', labels)
        QTest.keyClick(w.about_window, Qt.Key_Escape)
        self.assertFalse(w.about_window.isVisible())

    def test_sidebar_footer_alignment_and_reset(self):
        w = self.window
        self.assertEqual(w.splitter.handleWidth(),1)
        self.assertTrue(w.side.isAncestorOf(w.add))
        self.assertEqual(w.view.parentWidget().objectName(),'bottom')
        self.assertFalse(hasattr(w,'uptime'))
        self.assertFalse(hasattr(w,'note'))
        self.assertFalse(any('NOKIA PHONES' in x.text() for x in w.findChildren(QLabel)))
        for width, side in [(1170, 340), (877, 206), (1170, 288)]:
            w.resize(width, 676)
            w.splitter.moveSplitter(side, 1)
            w.info.setText('Ready')
            for _ in range(5):
                self.app.processEvents()
            self.assertEqual(w.side.width(), side)
            self.assertEqual(w.add.width(), side-24)
            self.assertEqual(w.add.x(),12)
            self.assertEqual(w.view.x(),12)
            self.assertEqual(w.side_footer.height()-w.add.y()-w.add.height(),12)
            self.assertEqual(w.view.parentWidget().height()-w.view.y()-w.view.height(),12)
            self.assertEqual(w.side_footer.height(),w.footer.height())
            self.assertEqual(w.add.y(),w.view.y())
            w.info.setText('A long status message. ' * 6)
            for _ in range(5):
                self.app.processEvents()
            self.assertEqual(w.add.height(), w.view.height())
            self.assertEqual(w.add.mapTo(w,w.add.rect().center()).y(),
                             w.view.mapTo(w,w.view.rect().center()).y())
            self.assertEqual(w.layout_settings.value('sidebarWidth'),side)
        QTest.mouseDClick(w.divider, Qt.LeftButton)
        self.app.processEvents()
        self.assertEqual(w.side.width(), 224)
        self.assertFalse(w.layout_settings.contains('sidebarWidth'))

    def test_fps_counts_painted_frames_only(self):
        w = self.window
        face = w.face
        self.assertTrue(face.fps.isHidden())
        face.start_fps(10.0)
        frame = QImage(240,320,QImage.Format_RGB32)
        frame.fill(Qt.black)
        w.show_frame(frame)
        w.show_frame(frame)
        self.app.processEvents()
        face.repaint()
        face.update_fps(11.0)
        self.assertEqual(face.fps.text(), '1 FPS')
        self.assertEqual(face.fps.x()+face.fps.width(),face.width()-14)
        self.assertTrue(face.fps.testAttribute(Qt.WA_TransparentForMouseEvents))
        face.update_fps(12.0)
        self.assertEqual(face.fps.text(), '0 FPS')
        w.resize(980,670)
        self.app.processEvents()
        self.assertEqual(face.fps.x()+face.fps.width(),face.width()-14)

    def test_help_navigation_and_resize(self):
        dialog = HelpDialog(self.window)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.help_window = dialog
        self.window.help.trigger()
        dialog.resize(780, 560)
        self.app.processEvents()
        self.assertTrue(dialog.isVisible())
        self.assertFalse(dialog.isModal())
        self.assertTrue(dialog.isSizeGripEnabled())
        self.assertTrue(dialog.topics.isVisible())
        self.assertFalse(dialog.picker.isVisible())
        self.assertFalse(dialog.previous.isEnabled())
        self.assertIn('Setup Engine.cmd', dialog.scroll.widget().findChild(QLabel, 'stepText').text())
        initial_width = dialog.side.width()
        dialog.split.moveSplitter(initial_width + 35, 1)
        self.assertGreater(dialog.side.width(), initial_width)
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
        for i, (topic, title, steps) in enumerate(TOPICS):
            with self.subTest(topic=topic):
                dialog.picker.setCurrentIndex(i)
                self.app.processEvents()
                self.assertEqual(dialog.topics.currentRow(), i)
                self.assertEqual(dialog.title.text(), title)
                numbers = dialog.scroll.widget().findChildren(QLabel, 'stepNumber')
                self.assertEqual([n.text() for n in numbers], [str(j + 1) for j in range(len(steps))])
                self.assertEqual(dialog.scroll.horizontalScrollBar().maximum(), 0)
        self.assertFalse(dialog.next.isEnabled())
        dialog.resize(820, 600)
        self.app.processEvents()
        self.assertTrue(dialog.topics.isVisible())
        self.assertEqual(dialog.topics.currentRow(), len(TOPICS) - 1)
        dialog.close()
        self.assertFalse(dialog.isVisible())
        self.assertTrue(self.window.isVisible())
