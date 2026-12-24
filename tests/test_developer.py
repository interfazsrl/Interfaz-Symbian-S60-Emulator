"""Tools operate on synthetic frames and local signals only."""
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from app import Studio
from studio import devices, developer
from studio.internet import _Traffic
from studio.runner import Runner
from studio.phone_menu import DrawerItem
from studio_debug import DebugPort


def packet(inbound=False, flags=2):
    data = bytearray(54)
    data[12:15] = bytes([8, 0, 69])
    data[23] = 6
    src = bytes([10, 0, 2, 15])
    dst = bytes([192, 0, 2, 2])
    data[26:34] = dst + src if inbound else src + dst
    data[34:38] = bytes([1, 187, 4, 0]) if inbound else bytes([4, 0, 1, 187])
    data[47] = flags
    return bytes(data)


class DeveloperTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(devices, 'DATA', self.root))
        self.w = w = Studio()
        self.addCleanup(w.close)
        self.addCleanup(setattr, w, 'worker', None)
        w.setAttribute(Qt.WA_DontShowOnScreen)
        w.show()
        self.worker = Runner(w.phone)
        self.app.processEvents()

    def tool(self, key):
        self.w.workspace.tool(key)
        dialog = self.w.workspace.dialogs[key]
        self.app.processEvents()
        return dialog

    def test_drawer_click_and_global_visibility(self):
        w = self.w
        menu = w.menu
        w.menu_button.click()
        menu.animation.setCurrentTime(menu.animation.duration())
        self.app.processEvents()
        self.assertEqual(w.face.x(), menu.width())
        sections = [b.text() for b in menu.findChildren(DrawerItem) if not b.child]
        self.assertEqual(sections, ['Import ROM','Files','Resources','Controls','Skin','Hardware',
                                    'Game Profiler','Session Recorder','Developer Options'])
        next(b for b in menu.findChildren(DrawerItem) if b.defaultAction() == w.profiler).click()
        menu.animation.setCurrentTime(menu.animation.duration())
        self.app.processEvents()
        self.assertEqual(w.face.x(), 0)
        self.assertFalse(menu.opened)
        self.assertIn('profiler', w.workspace.dialogs)
        for key, widget in [('Header', w.header), ('Footer', w.footer), ('Sidebar', w.side)]:
            w.workspace.toggles[key].trigger()
            self.assertTrue(widget.isHidden())
            w.workspace.toggles[key].trigger()
            self.assertFalse(widget.isHidden())
        w.workspace.change_theme(True)
        try:
            self.assertTrue(w.workspace.theme.isChecked())
            self.assertFalse(w.grab().isNull())
        finally:
            w.workspace.change_theme(False)

    def test_initial_and_remembered_selection(self):
        self.assertIs(self.w.phone, devices.PHONES[0])
        self.w.list.setCurrentRow(3)
        self.w.workspace.project(self.root)
        self.w.close()
        other = Studio()
        self.addCleanup(other.close)
        self.assertIs(other.phone, devices.PHONES[3])
        self.assertEqual(other.project_dir, self.root)
        other.layout_settings.setValue('rememberPhone', False)
        self.assertEqual(other.workspace.initial_row(), 0)

    def test_profile_and_stats_share_one_subscription(self):
        worker = self.worker
        self.w.worker = worker
        self.w.workspace.session(worker)
        profiler = self.tool('profiler')
        stats = self.tool('stats')
        self.assertEqual(worker.watchers['resources-watch'], 2)
        worker.resource_sample.emit(dict(cpu_pct=22, rss_mb=55, processes=[
            dict(name='Game', pid=23, cpu_pct=4, ram_kb=1024)]))
        stats.tick()
        self.assertEqual(stats.grid.topLevelItem(0).text(3), '22.0%')
        self.assertEqual(profiler.process.count(), 2)
        profiler.process.setCurrentIndex(1)
        now = developer.monotonic()
        with patch.object(developer,'monotonic', side_effect=[now, now+.01, now+.09, now+1]):
            profiler.frame()
            profiler.frame()
            profiler.frame()
            profiler.tick()
        self.assertEqual(profiler.rows[-1][-3:], (1, 4, 1))
        self.assertAlmostEqual(profiler.rows[-1][4],80,places=2)
        with patch.object(developer.QFileDialog,'getSaveFileName', return_value=(str(self.root/'game.csv'),'')):
            profiler.write()
        self.assertIn('Game', (self.root/'game.csv').read_text(encoding='utf-8-sig'))
        stats.close()
        self.assertEqual(worker.watchers['resources-watch'], 1)
        profiler.close()
        self.assertEqual(worker.watchers['resources-watch'], 0)
        self.assertEqual(worker.watchers['resources-processes'], 0)
        self.assertEqual([worker.pending.get_nowait() for _ in range(4)],
                         [('resources-watch',True), ('resources-processes',True),
                          ('resources-watch',False), ('resources-processes',False)])

    def test_network_details_only_while_inspecting(self):
        traffic = _Traffic()
        traffic.record(packet(), False)
        self.assertEqual(traffic.endpoints(), [])
        self.worker.online = True
        self.worker.gateway = SimpleNamespace(traffic=traffic, stats=lambda: traffic.stats(True))
        self.w.workspace.session(self.worker)
        inspector = self.tool('inspector')
        for n in range(54):
            traffic.record(packet()[:n], False)
        traffic.record(packet(), False)
        traffic.record(packet(True,18), True)
        inspector.tick()
        self.assertEqual(inspector.rows[0][:6], ['192.0.2.2:443','10.0.2.15:1024','TCP',54,54,2])
        inspector.filter.setText('UDP')
        self.assertFalse(inspector.rows)
        inspector.close()
        self.assertIsNone(traffic.details)
        self.assertEqual(traffic.endpoints(), [])
        self.assertNotIn('192.0.2.2', str(traffic.stats(True)))

    def test_debugger_commands_and_filter(self):
        debugger = self.tool('debugger')
        self.assertFalse(debugger.pause.isEnabled())
        self.w.workspace.session(self.worker)
        self.assertEqual(self.worker.pending.get_nowait(), ('debug','open'))
        self.worker.read_notifications(b'STUDIO ["debug-lines",["ready","app panic"]]\n')
        self.assertIn('ready', debugger.output.toPlainText())
        debugger.errors.setChecked(True)
        self.assertIn('app panic', debugger.output.toPlainText())
        self.assertNotIn('ready', debugger.output.toPlainText())
        debugger.pause.click()
        self.assertEqual(self.worker.pending.get_nowait(), ('debug','pause'))
        self.worker.read_notifications(b'STUDIO ["debug-paused",true]\n')
        self.assertEqual(debugger.pause.text(), 'Resume phone')
        debugger.pause.click()
        self.assertEqual(self.worker.pending.get_nowait(), ('debug','resume'))
        self.worker.read_notifications(b'STUDIO ["debug-paused",false]\n')
        debugger.on_panic.setChecked(True)
        self.worker.read_notifications(b'STUDIO ["debug-panic",true]\n')
        self.assertEqual(self.worker.pending.get_nowait(), ('debug','pause'))
        debugger.close()
        self.assertEqual(self.worker.pending.get_nowait(), ('debug','close'))

    def test_session_exit_releases_global_subscriptions(self):
        self.w.worker = self.worker
        stats = self.tool('stats')
        self.tool('network')
        self.worker.finished.emit()
        self.assertFalse(stats.samples)
        self.assertEqual(self.worker.watchers['resources-watch'], 0)

    def test_debug_port_bounded_tail_and_resume(self):
        log = self.root/'serial.log'
        log.write_bytes(b'hello\npart')
        command = Mock(return_value='R0=1\nR1=2')
        notify = Mock()
        port = DebugPort(self.root, threading.Event(), notify, command)
        port.watching.set()
        port.read()
        notify.assert_called_once_with('debug-lines', ['hello'])
        with log.open('ab') as out:
            out.write(b'ial\n')
        port.read()
        notify.assert_called_with('debug-lines', ['partial'])
        port.handle('registers')
        command.assert_called_with('human-monitor-command', {'command-line':'info registers'})
        port.handle('pause')
        command.assert_called_with('stop', {})
        port.handle('close')
        command.assert_called_with('cont', {})
        self.assertFalse(port.paused)

    def test_panic_detection_ignores_old_events_on_legacy_uart(self):
        log = self.root/'serial'
        log.write_bytes(b'1.200 Thread Test Panic USER 2\n')
        notify = Mock()
        port = DebugPort(self.root, threading.Event(), notify, Mock())
        port.baseline = log.stat().st_size
        port.watching.set()
        port.read()
        self.assertEqual(notify.call_count, 1)
        with log.open('ab') as out:
            out.write(b'1.300 Thread Test Panic KERN-EXEC 3\n')
        port.read()
        notify.assert_called_with('debug-panic', True)
