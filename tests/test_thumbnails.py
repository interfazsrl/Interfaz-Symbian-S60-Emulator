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
from studio.library import defaultPhoto
from studio.skins import encode, saveJson


class TestThumbnails(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("studio.devices.DATA", self.root))
        self.enterContext(patch("app.poweroff"))
        self.studioWindow = Studio()
        self.studioWindow.list.setCurrentRow(
            next(phoneIndex for phoneIndex, phone in enumerate(PHONES) if phone.code == "RM-320")
        )
        self.addCleanup(self.studioWindow.close)
        self.addCleanup(setattr, self.studioWindow, "worker", None)
        self.studioWindow.setAttribute(Qt.WA_DontShowOnScreen)
        self.list = self.studioWindow.list
        self.defaultRow = self.list.currentRow()
        self.otherRow = next(
            phoneIndex for phoneIndex, phone in enumerate(PHONES) if phone.code == "NHL-10"
        )

    @staticmethod
    def image(color):
        image = QImage(60, 120, QImage.Format_ARGB32)
        image.fill(QColor(color))
        return image

    def loadIcons(self):
        self.studioWindow.show()
        self.app.processEvents()
        for _ in PHONES:
            if not self.studioWindow.thumbnails.timer.isActive():
                break
            self.studioWindow.thumbnails.prepare()
        self.assertEqual(len(self.studioWindow.thumbnails.keypads), len(PHONES))

    def icon(self, row=None):
        if row is None:
            return self.list.item(self.defaultRow).icon()
        else:
            return self.list.item(row).icon()

    def ratio(self, row=None):
        size = self.icon(row).actualSize(QSize(500, 500))
        return size.width() / size.height()

    def paint(self, row):
        image = QImage(198, 55, QImage.Format_ARGB32)
        image.fill(Qt.white)
        painter = QPainter(image)
        opt = QStyleOptionViewItem()
        opt.rect = QRect(0, 0, 198, 55)
        try:
            self.list.itemDelegate().paint(painter, opt, self.list.model().index(row, 0))
        finally:
            painter.end()
        return image

    def testInactiveSavedSkinPrecedesLibraryAndIsCachedForPaint(self):
        saveJson(
            PHONES[self.otherRow].skin,
            dict(schema=1, image=encode(self.image("#589b44")), size=[150, 100], zones={}),
        )
        self.loadIcons()
        self.assertAlmostEqual(self.ratio(self.otherRow), 0.75, delta=0.01)
        with (
            patch("studio.thumbnails.keypadIcon") as read,
            patch("studio.thumbnails.skinIcon") as render,
        ):
            for _ in range(3):
                self.assertEqual(self.paint(self.otherRow).pixelColor(20, 27), QColor("#589b44"))
            read.assert_not_called()
            render.assert_not_called()
        for row, phone in enumerate(PHONES):
            if row == self.otherRow:
                continue
            self.assertEqual(
                self.icon(row).isNull(), defaultPhoto(phone, "Keypad") is None, phone.code
            )

    def testPhotoResizeUndoAndRestoreUpdateActiveIcon(self):
        self.studioWindow.skin.trigger()
        before = self.icon().pixmap(38, 46).toImage()
        file = self.root / "photo.png"
        self.assertTrue(self.image("#8452c4").save(str(file)))
        self.studioWindow.editor.installPhoto(file)
        self.assertEqual(self.paint(self.defaultRow).pixelColor(20, 27), QColor("#8452c4"))
        self.assertAlmostEqual(self.ratio(), 0.5, delta=0.01)
        self.studioWindow.editor.widthField.setValue(150)
        self.assertAlmostEqual(self.ratio(), 0.75, delta=0.01)
        self.studioWindow.face.undo()
        self.assertAlmostEqual(self.ratio(), 0.5, delta=0.01)
        with patch.object(self.studioWindow.editor, "confirm", return_value=True):
            self.studioWindow.editor.reset()
        self.assertEqual(self.icon().pixmap(38, 46).toImage(), before)

    def testActiveMediaModelTurnsAndReturnsToKeypadInList(self):
        self.studioWindow.editor.load(self.image("#495d2c"), {})
        keypad = self.icon().cacheKey()
        self.studioWindow.view.setCurrentText("Media")
        self.studioWindow.editor.load(self.image("#9c6622"), {})
        self.assertAlmostEqual(self.ratio(), 2, delta=0.01)
        self.studioWindow.skin.trigger()
        self.assertAlmostEqual(self.ratio(), 0.5, delta=0.01)
        self.studioWindow.skin.trigger()
        self.assertAlmostEqual(self.ratio(), 2, delta=0.01)
        self.list.setCurrentRow(self.otherRow)
        self.assertEqual(self.icon().cacheKey(), keypad)
        self.assertEqual(self.paint(self.defaultRow).pixelColor(20, 27), QColor("#495d2c"))

    def testMissingStoppedRunningAndOtherModelIndicators(self):
        green, orange = QColor("#18864B"), QColor("#FF4800")
        self.assertEqual(self.paint(self.defaultRow).pixelColor(183, 27), QColor(Qt.white))
        for phone in (self.studioWindow.phone, PHONES[self.otherRow]):
            phone.state.parent.mkdir(parents=True, exist_ok=True)
            phone.state.write_text("{}")
        self.studioWindow.state()
        stopped = self.paint(self.defaultRow)
        self.assertEqual(stopped.pixelColor(183, 27), green)
        self.assertEqual(stopped.pixelColor(181, 24), green)
        self.assertNotEqual(stopped.pixelColor(185, 24), green)
        self.studioWindow.worker = SimpleNamespace(action="run", stopping=False)
        self.studioWindow.state()
        self.assertEqual(self.paint(self.defaultRow).pixelColor(183, 27), orange)
        self.assertEqual(self.paint(self.otherRow).pixelColor(183, 27), green)
        missing = next(
            phoneIndex for phoneIndex, phone in enumerate(PHONES) if not phone.state.exists()
        )
        self.assertEqual(self.paint(missing).pixelColor(183, 27), QColor(Qt.white))
        self.studioWindow.worker = None
        self.studioWindow.state()
        self.assertEqual(self.paint(self.defaultRow).pixelColor(183, 27), green)
