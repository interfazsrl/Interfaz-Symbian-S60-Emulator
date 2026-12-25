"""Tools operate on synthetic frames and local signals only."""

import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app import Studio
from studio import developer, devices
from studio.internet import _Traffic
from studio.phone_menu import DrawerItem
from studio.runner import Runner
from studio_debug import DebugPort


def packet(inbound=False, flags=2):
    data = bytearray(54)
    data[12:15] = bytes([8, 0, 69])
    data[23] = 6
    sourceFile = bytes([10, 0, 2, 15])
    destinationPath = bytes([192, 0, 2, 2])
    if inbound:
        data[26:34] = destinationPath + sourceFile
    else:
        data[26:34] = sourceFile + destinationPath
    if inbound:
        data[34:38] = bytes([1, 187, 4, 0])
    else:
        data[34:38] = bytes([4, 0, 1, 187])
    data[47] = flags
    return bytes(data)


class DeveloperTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(devices, "DATA", self.root))
        self.studioWindow = window = Studio()
        self.addCleanup(window.close)
        self.addCleanup(setattr, window, "worker", None)
        window.setAttribute(Qt.WA_DontShowOnScreen)
        window.show()
        self.worker = Runner(window.phone)
        self.app.processEvents()

    def tool(self, key):
        self.studioWindow.workspace.tool(key)
        dialog = self.studioWindow.workspace.dialogs[key]
        self.app.processEvents()
        return dialog

    def testDrawerClickAndGlobalVisibility(self):
        window = self.studioWindow
        menu = window.menu
        window.menuButton.click()
        menu.animation.setCurrentTime(menu.animation.duration())
        self.app.processEvents()
        self.assertEqual(window.face.x(), menu.width())
        sections = [
            drawerItem.text()
            for drawerItem in menu.findChildren(DrawerItem)
            if not drawerItem.child
        ]
        self.assertEqual(
            sections,
            [
                "Import ROM",
                "Files",
                "Resources",
                "Controls",
                "Skin",
                "Hardware",
                "Game Profiler",
                "Session Recorder",
                "Developer Options",
            ],
        )
        next(
            drawerItem
            for drawerItem in menu.findChildren(DrawerItem)
            if drawerItem.defaultAction() == window.profiler
        ).click()
        menu.animation.setCurrentTime(menu.animation.duration())
        self.app.processEvents()
        self.assertEqual(window.face.x(), 0)
        self.assertFalse(menu.opened)
        self.assertIn("profiler", window.workspace.dialogs)
        for key, widget in [
            ("Header", window.header),
            ("Footer", window.footer),
            ("Sidebar", window.side),
        ]:
            window.workspace.toggles[key].trigger()
            self.assertTrue(widget.isHidden())
            window.workspace.toggles[key].trigger()
            self.assertFalse(widget.isHidden())
        window.workspace.changeTheme(True)
        try:
            self.assertTrue(window.workspace.theme.isChecked())
            self.assertFalse(window.grab().isNull())
        finally:
            window.workspace.changeTheme(False)

    def testInitialAndRememberedSelection(self):
        self.assertIs(self.studioWindow.phone, devices.PHONES[0])
        self.studioWindow.list.setCurrentRow(3)
        self.studioWindow.workspace.project(self.root)
        self.studioWindow.close()
        other = Studio()
        self.addCleanup(other.close)
        self.assertIs(other.phone, devices.PHONES[3])
        self.assertEqual(other.projectDir, self.root)
        other.layoutSettings.setValue("rememberPhone", False)
        self.assertEqual(other.workspace.initialRow(), 0)

    def testProfileAndStatsShareOneSubscription(self):
        worker = self.worker
        self.studioWindow.worker = worker
        self.studioWindow.workspace.session(worker)
        profiler = self.tool("profiler")
        stats = self.tool("stats")
        self.assertEqual(worker.watchers["resources-watch"], 2)
        worker.resourceSample.emit(
            dict(
                cpu_pct=22, rss_mb=55, processes=[dict(name="Game", pid=23, cpu_pct=4, ram_kb=1024)]
            )
        )
        stats.tick()
        self.assertEqual(stats.grid.topLevelItem(0).text(3), "22.0%")
        self.assertEqual(profiler.process.count(), 2)
        profiler.process.setCurrentIndex(1)
        now = developer.monotonic()
        with patch.object(
            developer, "monotonic", side_effect=[now, now + 0.01, now + 0.09, now + 1]
        ):
            profiler.frame()
            profiler.frame()
            profiler.frame()
            profiler.tick()
        self.assertEqual(profiler.rows[-1][-3:], (1, 4, 1))
        self.assertAlmostEqual(profiler.rows[-1][4], 80, places=2)
        with patch.object(
            developer.QFileDialog, "getSaveFileName", return_value=(str(self.root / "game.csv"), "")
        ):
            profiler.write()
        self.assertIn("Game", (self.root / "game.csv").read_text(encoding="utf-8-sig"))
        stats.close()
        self.assertEqual(worker.watchers["resources-watch"], 1)
        profiler.close()
        self.assertEqual(worker.watchers["resources-watch"], 0)
        self.assertEqual(worker.watchers["resources-processes"], 0)
        self.assertEqual(
            [worker.pending.get_nowait() for _ in range(4)],
            [
                ("resources-watch", True),
                ("resources-processes", True),
                ("resources-watch", False),
                ("resources-processes", False),
            ],
        )

    def testNetworkDetailsOnlyWhileInspecting(self):
        traffic = _Traffic()
        traffic.record(packet(), False)
        self.assertEqual(traffic.endpoints(), [])
        self.worker.online = True

        def readTrafficStats():
            return traffic.stats(True)

        self.worker.gateway = SimpleNamespace(traffic=traffic, stats=readTrafficStats)
        self.studioWindow.workspace.session(self.worker)
        inspector = self.tool("inspector")
        for sampleIndex in range(54):
            traffic.record(packet()[:sampleIndex], False)
        traffic.record(packet(), False)
        traffic.record(packet(True, 18), True)
        inspector.tick()
        self.assertEqual(
            inspector.rows[0][:6], ["192.0.2.2:443", "10.0.2.15:1024", "TCP", 54, 54, 2]
        )
        inspector.filter.setText("UDP")
        self.assertFalse(inspector.rows)
        inspector.close()
        self.assertIsNone(traffic.details)
        self.assertEqual(traffic.endpoints(), [])
        self.assertNotIn("192.0.2.2", str(traffic.stats(True)))

    def testDebuggerCommandsAndFilter(self):
        debugger = self.tool("debugger")
        self.assertFalse(debugger.pause.isEnabled())
        self.studioWindow.workspace.session(self.worker)
        self.assertEqual(self.worker.pending.get_nowait(), ("debug", "open"))
        self.worker.readNotifications(b'STUDIO ["debug-lines",["ready","app panic"]]\n')
        self.assertIn("ready", debugger.output.toPlainText())
        debugger.errors.setChecked(True)
        self.assertIn("app panic", debugger.output.toPlainText())
        self.assertNotIn("ready", debugger.output.toPlainText())
        debugger.pause.click()
        self.assertEqual(self.worker.pending.get_nowait(), ("debug", "pause"))
        self.worker.readNotifications(b'STUDIO ["debug-paused",true]\n')
        self.assertEqual(debugger.pause.text(), "Resume phone")
        debugger.pause.click()
        self.assertEqual(self.worker.pending.get_nowait(), ("debug", "resume"))
        self.worker.readNotifications(b'STUDIO ["debug-paused",false]\n')
        debugger.onPanic.setChecked(True)
        self.worker.readNotifications(b'STUDIO ["debug-panic",true]\n')
        self.assertEqual(self.worker.pending.get_nowait(), ("debug", "pause"))
        debugger.close()
        self.assertEqual(self.worker.pending.get_nowait(), ("debug", "close"))

    def testSessionExitReleasesGlobalSubscriptions(self):
        self.studioWindow.worker = self.worker
        stats = self.tool("stats")
        self.tool("network")
        self.worker.finished.emit()
        self.assertFalse(stats.samples)
        self.assertEqual(self.worker.watchers["resources-watch"], 0)

    def testDebugPortBoundedTailAndResume(self):
        log = self.root / "serial.log"
        log.write_bytes(b"hello\npart")
        command = Mock(return_value="R0=1\nR1=2")
        notify = Mock()
        port = DebugPort(self.root, threading.Event(), notify, command)
        port.watching.set()
        port.read()
        notify.assert_called_once_with("debug-lines", ["hello"])
        with log.open("ab") as out:
            out.write(b"ial\n")
        port.read()
        notify.assert_called_with("debug-lines", ["partial"])
        port.handle("registers")
        command.assert_called_with("human-monitor-command", {"command-line": "info registers"})
        port.handle("pause")
        command.assert_called_with("stop", {})
        port.handle("close")
        command.assert_called_with("cont", {})
        self.assertFalse(port.paused)

    def testPanicDetectionIgnoresOldEventsOnLegacyUart(self):
        log = self.root / "serial"
        log.write_bytes(b"1.200 Thread Test Panic USER 2\n")
        notify = Mock()
        port = DebugPort(self.root, threading.Event(), notify, Mock())
        port.baseline = log.stat().st_size
        port.watching.set()
        port.read()
        self.assertEqual(notify.call_count, 1)
        with log.open("ab") as out:
            out.write(b"1.300 Thread Test Panic KERN-EXEC 3\n")
        port.read()
        notify.assert_called_with("debug-panic", True)
