import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app import Studio
from studio.devices import PHONES
from studio.skins import KEYS, loadSkin, readImg, rect


class TestStudio(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        mock = patch("studio.devices.DATA", self.root)
        mock.start()
        self.addCleanup(mock.stop)
        self.studioWindow = Studio()
        self.addCleanup(self.studioWindow.close)
        self.initial = self.studioWindow.phone
        self.choose("RM-320")
        self.studioWindow.setAttribute(Qt.WA_DontShowOnScreen)
        self.studioWindow.show()
        self.app.processEvents()
        self.phoneFace = self.studioWindow.face
        self.skinEditor = self.studioWindow.editor
        self.keylog = []

        def recordStudioKey(keyCode, pressed):
            return self.keylog.append((keyCode, pressed))

        self.phoneFace.key.connect(recordStudioKey)

    def mode(self):
        self.studioWindow.skin.trigger()
        self.app.processEvents()

    def click(self, positionX, positionY):
        QTest.mouseClick(
            self.phoneFace,
            Qt.LeftButton,
            pos=self.phoneFace.local([positionX, positionY]).toPoint(),
        )

    def drag(self, positionX, positionY, targetX, targetY):
        startPoint, endPoint = [
            self.phoneFace.local(skinPoint).toPoint()
            for skinPoint in ([positionX, positionY], [targetX, targetY])
        ]
        QTest.mousePress(self.phoneFace, Qt.LeftButton, pos=startPoint)
        QTest.mouseMove(self.phoneFace, endPoint, 10)
        QTest.mouseRelease(self.phoneFace, Qt.LeftButton, pos=endPoint)

    def select(self, name, tool):
        self.skinEditor.target.setCurrentIndex(self.skinEditor.target.findData(name))
        self.skinEditor.tool(tool)

    def choose(self, code):
        self.studioWindow.list.setCurrentRow(
            next(
                phoneIndex
                for phoneIndex, selectedPhone in enumerate(PHONES)
                if selectedPhone.code == code
            )
        )

    def testPhoneOrderDefaultAndSearch(self):
        phones = self.studioWindow.list
        self.assertIs(self.initial, PHONES[0])
        self.choose(self.initial.code)
        self.studioWindow.resize(877, 582)
        self.app.processEvents()

        def visible():
            return [
                phones.item(rowIndex).text()
                for rowIndex in range(phones.count())
                if not phones.isRowHidden(rowIndex)
            ]

        titles = visible()
        self.assertEqual(
            titles,
            [
                "808 PureView",
                "3250",
                "3650",
                "5800 XpressMusic",
                "6600",
                "6630",
                "7650",
                "E71",
                "E72",
                "N70",
                "N73",
                "N93",
                "N95",
                "N95 8GB",
                "N-Gage",
                "N-Gage QD",
            ],
        )
        self.assertEqual(phones.currentItem().text(), titles[0])
        self.assertEqual(self.studioWindow.phone.code, "RM-807")
        self.studioWindow.search.setText("n95")
        self.assertEqual(visible(), ["N95", "N95 8GB"])
        self.studioWindow.search.setText(" rm-530 ")
        self.assertEqual(visible(), ["E72"])
        phones.setCurrentRow(titles.index("E72"))
        self.assertEqual(self.studioWindow.phone.code, "RM-530")
        self.assertIs(self.skinEditor.model, self.studioWindow.phone)
        self.studioWindow.search.clear()
        self.app.processEvents()
        self.assertEqual(visible(), titles)
        self.assertEqual(phones.currentItem().text(), "E72")
        self.assertTrue(
            phones.viewport().rect().contains(phones.visualItemRect(phones.currentItem()))
        )

    def testMapRoundtrip(self):
        self.mode()
        file = self.root / "front.jpg"
        self.phoneFace.image.save(str(file))
        self.skinEditor.load(readImg(file), {})
        self.drag(0.1, 0.12, 0.87, 0.43)
        self.assertIn("display", self.phoneFace.zones)
        self.select("1", "rect")
        self.drag(0.1, 0.72, 0.28, 0.8)
        self.select("f6", "ellipse")
        self.drag(0.39, 0.5, 0.61, 0.6)
        self.select("f7", "poly")
        for skinPoint in [(0.65, 0.52), (0.93, 0.55), (0.78, 0.64), (0.65, 0.52)]:
            self.click(*skinPoint)
        self.assertEqual(len(self.phoneFace.zones["f7"]), 3)
        skin = self.studioWindow.phone.skin
        data = loadSkin(skin)
        self.assertEqual(data[1], self.phoneFace.zones)
        self.skinEditor.load(*data)
        self.mode()
        self.studioWindow.resize(910, 631)
        self.app.processEvents()
        self.click(0.2, 0.76)
        self.click(0.5, 0.55)
        self.click(0.77, 0.57)
        self.assertEqual(
            self.keylog,
            [(keyCode, pressed) for keyCode in ("1", "f6", "f7") for pressed in (True, False)],
        )
        self.phoneFace.zoom = 1.6
        self.phoneFace.pan = QPointF(8, -30)
        self.click(0.5, 0.55)
        self.assertEqual(self.keylog[-2:], [("f6", True), ("f6", False)])
        self.choose("NHL-10")
        self.choose("RM-320")
        self.assertEqual(self.phoneFace.zones, data[1])

    def testAdjustmentUndo(self):
        self.mode()
        self.select("f6", "move")
        buttonZone = self.phoneFace.zones["f6"]
        skinPoint = self.phoneFace.points(buttonZone).boundingRect().center()
        positionX, positionY = self.phoneFace.normal(skinPoint)
        self.drag(positionX, positionY, positionX + 0.03, positionY + 0.02)
        self.assertNotEqual(buttonZone, self.phoneFace.zones["f6"])
        self.phoneFace.undo()
        self.assertEqual(buttonZone, self.phoneFace.zones["f6"])
        self.phoneFace.removeZone()
        self.assertNotIn("f6", self.phoneFace.zones)
        self.phoneFace.undo()
        self.assertIn("f6", self.phoneFace.zones)

    def testTouch(self):
        self.choose("RM-356")
        self.app.processEvents()
        touchEvents = []

        def recordStudioTouch(*args):
            return touchEvents.append(args)

        self.phoneFace.touch.connect(recordStudioTouch)
        skinPoint = self.phoneFace.points(self.phoneFace.zones["display"]).boundingRect().center()
        self.click(*self.phoneFace.normal(skinPoint))
        self.assertEqual([touchEvent[-1] for touchEvent in touchEvents], [True, False])
        for coordinate in touchEvents[0][:2]:
            self.assertLess(abs(16384 - coordinate), 150)

    def testAllDefaultZones(self):
        for index, selectedPhone in enumerate(PHONES):
            self.studioWindow.list.setCurrentRow(index)
            self.assertIs(self.studioWindow.phone, selectedPhone)
            self.assertEqual(self.studioWindow.list.currentItem().text(), selectedPhone.title)
            for keyCode, zone in self.phoneFace.zones.items():
                self.assertIn(keyCode, KEYS)
                poly = self.phoneFace.points(zone)
                zoneBounds = poly.boundingRect()
                # A concave softkey may wrap around another key's center.
                point = zoneBounds.center()
                if not poly.containsPoint(point, Qt.OddEvenFill):
                    candidatePoints = (
                        QPointF(
                            zoneBounds.left() + index * zoneBounds.width() / 10,
                            zoneBounds.top() + rowIndex * zoneBounds.height() / 10,
                        )
                        for index in range(1, 10)
                        for rowIndex in range(1, 10)
                    )
                    point = next(
                        samplePoint
                        for samplePoint in candidatePoints
                        if poly.containsPoint(samplePoint, Qt.OddEvenFill)
                    )
                self.assertEqual(keyCode, self.phoneFace.hit(point), (selectedPhone.code, keyCode))
            if selectedPhone.engine:
                self.assertTrue(selectedPhone.files)

    def testInvalidProfiles(self):
        profilePath = self.root / "bad.json"
        profilePath.write_text(json.dumps({"schema": 1, "zones": {"f6": rect(-1, 0.2, 0.3, 0.3)}}))
        with self.assertRaises(ValueError):
            loadSkin(profilePath)
        for code in ("RM-320", "RM-530"):
            phone = next(selectedPhone for selectedPhone in PHONES if selectedPhone.code == code)
            with self.assertRaises(ValueError):
                phone.match([profilePath])

    def testDeviceSpecificFront(self):
        self.assertIn("multimedia", self.phoneFace.zones)
        self.choose("RM-346")
        self.assertTrue(set("qwertyuiopasdfghjklzxcvbnm") <= self.phoneFace.zones.keys())
        self.choose("NEM-4")
        self.assertGreater(self.phoneFace.image.width(), self.phoneFace.image.height())
        self.assertLess(self.phoneFace.zones["f6"][0][0], self.phoneFace.zones["display"][0][0])
        self.assertGreater(self.phoneFace.zones["1"][0][0], self.phoneFace.zones["display"][1][0])

    def testLongPressAndRelease(self):
        skinPoint = (
            self.phoneFace.points(self.phoneFace.zones["f8"]).boundingRect().center().toPoint()
        )
        QTest.mousePress(self.phoneFace, Qt.LeftButton, pos=skinPoint)
        self.assertEqual(self.phoneFace.down, {"f8"})
        QTest.mouseRelease(self.phoneFace, Qt.LeftButton, pos=skinPoint)
        self.assertEqual(self.phoneFace.down, set())
        self.assertEqual(self.keylog, [("f8", True), ("f8", False)])
        QTest.keyPress(self.phoneFace, Qt.Key_0)
        self.assertEqual(self.phoneFace.down, {"0"})
        self.studioWindow.release()
        self.assertEqual(self.phoneFace.down, set())

    def testMoveEachCornerAddAndRemove(self):
        self.mode()
        box = rect(0.17, 0.18, 0.45, 0.42)
        self.skinEditor.load(self.phoneFace.image, {"f6": box})
        self.select("f6", "move")
        self.drag(0.17, 0.18, 0.24, 0.13)
        after = self.phoneFace.zones["f6"]
        self.assertNotEqual(box[0], after[0])
        self.assertEqual(box[1:], after[1:])
        self.assertEqual(loadSkin(self.skinEditor.skinfile)[1], self.phoneFace.zones)
        self.assertFalse(self.phoneFace.hit(self.phoneFace.local([0.18, 0.19])))
        self.assertEqual(self.phoneFace.hit(self.phoneFace.local([0.27, 0.23])), "f6")
        skinPoint = self.phoneFace.local([0.62, 0.39]).toPoint()
        QTest.mouseDClick(self.phoneFace, Qt.LeftButton, pos=skinPoint)
        self.assertEqual(len(self.phoneFace.zones["f6"]), 5)
        QTest.mouseClick(self.phoneFace, Qt.LeftButton, Qt.AltModifier, pos=skinPoint)
        self.assertEqual(len(self.phoneFace.zones["f6"]), 4)
        self.phoneFace.undo()
        self.assertEqual(len(self.phoneFace.zones["f6"]), 5)
        self.phoneFace.undo()
        self.phoneFace.undo()
        self.assertEqual(self.phoneFace.zones["f6"], box)

    def testEllipseSinglePoint(self):
        self.mode()
        ring = rect(0.2, 0.2, 0.5, 0.5, True)
        self.skinEditor.load(self.phoneFace.image, {"play": ring})
        self.select("play", "move")
        self.drag(0.70, 0.45, 0.80, 0.49)
        self.assertNotEqual(self.phoneFace.zones["play"][0], ring[0])
        self.assertEqual(self.phoneFace.zones["play"][1:], ring[1:])

    def testNoButtonPixelsDuringPress(self):
        self.app.processEvents()
        skinPoint = (
            self.phoneFace.points(self.phoneFace.zones["f6"]).boundingRect().center().toPoint()
        )
        idle = self.phoneFace.grab().toImage()
        QTest.mousePress(self.phoneFace, Qt.LeftButton, pos=skinPoint)
        self.assertIn("f6", self.phoneFace.down)
        self.assertEqual(idle, self.phoneFace.grab().toImage())
        QTest.mouseRelease(self.phoneFace, Qt.LeftButton, pos=skinPoint)
        self.mode()
        self.assertNotEqual(idle, self.phoneFace.grab().toImage())

    def testChooseGroupsAndIndependentSlides(self):
        self.mode()
        self.skinEditor.group.setCurrentText("Media")
        self.assertGreaterEqual(self.skinEditor.target.findData("play"), 0)
        self.assertEqual(self.skinEditor.target.findData("f15"), -1)
        self.skinEditor.pick("f15")
        self.assertEqual(self.skinEditor.group.currentText(), "Camera")
        self.assertEqual(self.phoneFace.target, "f15")
        self.skinEditor.save()
        stored = self.skinEditor.skinfile.read_bytes()
        self.studioWindow.view.setCurrentText("Media")
        self.assertNotEqual(self.skinEditor.skinfile, self.studioWindow.phone.skin)
        self.skinEditor.load(
            self.phoneFace.image,
            {"display": rect(0.25, 0.3, 0.5, 0.5), "play": rect(0.2, 0.1, 0.1, 0.1)},
        )
        self.skinEditor.save()
        self.assertEqual(stored, self.studioWindow.phone.skin.read_bytes())
        self.mode()
        self.assertTrue(self.phoneFace.turned())
        self.assertGreater(
            self.phoneFace.skinBounds().width(), self.phoneFace.skinBounds().height()
        )
        self.click(0.25, 0.15)
        self.assertEqual(self.keylog[-2:], [("play", True), ("play", False)])
        QTest.keyClick(self.phoneFace, Qt.Key_F14)
        self.assertEqual(self.skinEditor.view, "Keypad")
        self.assertFalse(self.phoneFace.turned())
        QTest.keyClick(self.phoneFace, Qt.Key_F13)
        self.assertEqual(self.skinEditor.view, "Media")
        self.assertEqual(self.phoneFace.zones["play"], rect(0.2, 0.1, 0.1, 0.1))
        self.studioWindow.view.setCurrentText("Closed")
        self.assertFalse(self.phoneFace.turned())
        self.assertNotIn("play", self.phoneFace.zones)

    def testN93FlipPositionsControlTheRunningBoard(self):
        from unittest.mock import Mock

        from PySide6.QtGui import QColor, QImage

        self.choose("RM-55")
        self.assertEqual(self.studioWindow.view.currentText(), "Open")
        self.assertEqual(self.phoneFace.native, (240, 320))
        QTest.keyClick(self.phoneFace, Qt.Key_F13)
        self.assertEqual(self.studioWindow.view.currentText(), "Landscape")
        worker = Mock(action="run", stopping=False)
        self.studioWindow.worker = worker
        try:
            frame = QImage(240, 320, QImage.Format_RGB32)
            frame.fill(Qt.black)
            frame.setPixelColor(0, 0, QColor("red"))
            self.studioWindow.showFrame(frame)
            self.assertEqual(self.phoneFace.frame.size(), frame.size().transposed())
            self.assertEqual(self.phoneFace.frame.pixelColor(319, 0), QColor("red"))
            self.studioWindow.installReady(True)
            self.studioWindow.installReady(False)
            self.studioWindow.installReady(True)
            QTest.keyClick(self.phoneFace, Qt.Key_F17)
            self.assertEqual(self.skinEditor.view, "Camera 90")
            self.assertEqual(self.phoneFace.frame.pixelColor(0, 239), QColor("red"))
            self.studioWindow.view.setCurrentText("Open")
            self.assertEqual(self.phoneFace.frame, frame)
            self.studioWindow.key("display-left", True)
            self.studioWindow.key("display-left", False)
            self.assertEqual(
                [sendCall.args for sendCall in worker.send.call_args_list],
                [
                    ("key", keyCode, pressed)
                    for keyCode in ("f13", "f17", "f14", "f5")
                    for pressed in (True, False)
                ],
            )
        finally:
            self.studioWindow.worker = None

    def testN93FlipSoftkeys(self):
        from unittest.mock import Mock

        from PySide6.QtGui import QImage

        self.choose("RM-55")
        worker = Mock(action="run", stopping=False)
        self.studioWindow.worker = worker
        try:
            frame = QImage(240, 320, QImage.Format_RGB32)
            frame.fill(Qt.black)
            for view, lcd, pad in (
                ("Open", ((175, 129), (549, 129)), ((506, 1342), (216, 1342))),
                ("Landscape", ((1240, 127), (1240, 444)), ((550, 575), (550, 806))),
                ("Camera 90", ((154, 117), (154, 430)), ()),
            ):
                with self.subTest(view=view):
                    self.studioWindow.view.setCurrentText(view)
                    self.app.processEvents()
                    self.studioWindow.showFrame(frame)
                    worker.reset_mock()
                    for positionX, positionY in lcd + pad:
                        self.click(
                            positionX / self.phoneFace.image.width(),
                            positionY / self.phoneFace.image.height(),
                        )
                    QTest.keyClick(self.phoneFace, Qt.Key_F5)
                    QTest.keyClick(self.phoneFace, Qt.Key_F7)
                    if pad:
                        repetitions = 2
                    else:
                        repetitions = 1
                    expected = ("f7", "f5") * repetitions + ("f5", "f7")
                    self.assertEqual(
                        [sendCall.args for sendCall in worker.send.call_args_list],
                        [
                            ("key", keyCode, pressed)
                            for keyCode in expected
                            for pressed in (True, False)
                        ],
                    )
        finally:
            self.studioWindow.worker = None

    def testN93SavedFlipKeyUpgradePreservesEdits(self):
        self.choose("RM-55")
        for view in ("Open", "Landscape", "Camera 90"):
            with self.subTest(view=view):
                self.studioWindow.view.setCurrentText(view)
                zones = self.phoneFace.zones
                left, right = "display-left", "display-right"
                old = {
                    **zones,
                    left: zones[right],
                    right: zones[left],
                    "f8": rect(0.18, 0.18, 0.04, 0.04),
                }
                self.skinEditor.load(self.phoneFace.image, old, (110, 120))
                self.assertEqual(self.phoneFace.zones, {**zones, "f8": old["f8"]})
                self.assertEqual(self.phoneFace.skinSize, (110, 120))
                custom = {**old, left: rect(0.1, 0.2, 0.04, 0.04)}
                self.skinEditor.load(self.phoneFace.image, custom)
                self.assertEqual(self.phoneFace.zones, custom)

    def testN93PadAndKeyboardDispatchTheSameDirections(self):
        from unittest.mock import Mock

        from PySide6.QtGui import QImage

        self.choose("RM-55")
        worker = Mock(action="run", stopping=False)
        self.studioWindow.worker = worker
        try:
            frame = QImage(240, 320, QImage.Format_RGB32)
            frame.fill(Qt.black)
            self.studioWindow.showFrame(frame)
            for view in ("Open", "Landscape", "Camera 90", "Open"):
                self.studioWindow.view.setCurrentText(view)
                self.app.processEvents()
                worker.reset_mock()
                for keyCode, button in zip(
                    ("up", "right", "down", "left"),
                    (Qt.Key_Up, Qt.Key_Right, Qt.Key_Down, Qt.Key_Left),
                ):
                    points = self.phoneFace.zones[keyCode]
                    self.click(*(sum(coords) / len(coords) for coords in zip(*points)))
                    QTest.keyClick(self.phoneFace, button)
                self.assertEqual(
                    [sendCall.args for sendCall in worker.send.call_args_list],
                    [
                        ("key", keyCode, pressed)
                        for keyCode in ("up", "right", "down", "left")
                        for _ in range(2)
                        for pressed in (True, False)
                    ],
                    view,
                )
        finally:
            self.studioWindow.worker = None

    def testSwitchDispatchAndShutter(self):
        from unittest.mock import Mock

        from PySide6.QtGui import QImage

        self.phoneFace.frame = QImage(240, 320, QImage.Format_RGB32)
        worker = Mock(action="run", stopping=False)
        self.studioWindow.worker = worker
        try:
            self.studioWindow.view.setCurrentText("Media")
            self.studioWindow.key("f15", True)
            self.studioWindow.key("f15", False)
            self.studioWindow.key("f16", True)
            self.studioWindow.key("f16", False)
            self.studioWindow.view.setCurrentText("Keypad")
            self.assertEqual(
                [sendCall.args for sendCall in worker.send.call_args_list],
                [
                    ("key", keyCode, pressed)
                    for keyCode in ("f13", "f15")
                    for pressed in (True, False)
                ]
                + [
                    ("key", "f15", True),
                    ("key", "f16", True),
                    ("key", "f16", False),
                    ("key", "f15", False),
                    ("key", "f14", True),
                    ("key", "f14", False),
                ],
            )
        finally:
            self.studioWindow.worker = None

    def testLightFileDialog(self):
        from PySide6.QtGui import QColor, QPalette
        from PySide6.QtWidgets import QFileDialog, QListView, QTreeView

        from studio.design import applyStyle

        old = self.app.palette()
        dark = self.app.palette()
        dark.setColor(QPalette.Base, QColor("#222222"))
        self.app.setPalette(dark)
        applyStyle(self.app)
        dialogWindow = QFileDialog(self.studioWindow, "Choose a front photo", str(self.root))
        dialogWindow.setOption(QFileDialog.DontUseNativeDialog, True)
        dialogWindow.setAttribute(Qt.WA_DontShowOnScreen)
        dialogWindow.show()
        self.app.processEvents()
        views = dialogWindow.findChildren(QTreeView) + dialogWindow.findChildren(QListView)
        self.assertGreaterEqual(len(views), 3)
        for view in views:
            self.assertGreater(view.palette().color(QPalette.Base).lightness(), 220)
            self.assertLess(view.palette().color(QPalette.Text).lightness(), 80)
        dialogWindow.close()
        self.app.setPalette(old)

    def testImportNeverBrowsesAutomatically(self):
        from PySide6.QtWidgets import QPushButton

        from app import QDesktopServices, QDialog, QFileDialog

        def dismiss(dialog):
            buttons = {
                dialogButton.text(): dialogButton
                for dialogButton in dialog.findChildren(QPushButton)
            }
            browse.assert_not_called()
            buttons["Open archive"].click()
            self.assertEqual(browse.call_args.args[0].host(), "vintagephonesarchive.go.ro")
            return QDialog.Rejected

        with (
            patch.object(QDesktopServices, "openUrl", return_value=True) as browse,
            patch.object(QDialog, "exec", dismiss),
            patch.object(QFileDialog, "getOpenFileNames") as choose,
        ):
            self.studioWindow.importRom()
            choose.assert_not_called()
            self.assertIsNone(self.studioWindow.worker)
