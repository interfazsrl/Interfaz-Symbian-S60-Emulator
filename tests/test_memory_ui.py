from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch, Mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog
from app import Studio, apply_style
import machine
from studio import memory, devices
from studio.memory_dialog import MemoryDialog
from studio.runner import Runner

MODELS = {phone.code: phone for phone in devices.PHONES}
N95, N70, N73, NGAGE = [MODELS[code] for code in ('RM-320', 'RM-84', 'RM-132', 'NEM-4')]


class MemoryTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(devices, 'DATA', self.temp))
        self.enterContext(patch.object(memory, 'engine_limit', return_value=16384))

    def test_default_and_custom_only_apply_on_next_session(self):
        current = Runner(N95)
        dialog = MemoryDialog(None, N95)
        self.assertIn('168 MB', dialog.board.default.text())
        self.assertTrue(dialog.engine.default.isChecked())
        self.assertFalse(dialog.board.amount.isEnabled())
        dialog.board.custom.click()
        dialog.board.amount.setValue(256)
        dialog.engine.custom.click()
        dialog.engine.amount.setValue(6144)
        dialog.save_button.click()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertEqual(current.memory, 0)
        self.assertEqual(Runner(N95).memory, 256)
        self.assertEqual(Runner(N73).memory, 0)
        other = MemoryDialog(None, N73)
        self.assertEqual(other.engine.amount.value(), 6144)
        self.assertEqual(other.board.amount.value(), 68)
        other.board.custom.click()
        other.board.amount.setValue(192)
        other.commit()
        reset = MemoryDialog(None, N95)
        self.assertTrue(reset.board.custom.isChecked())
        self.assertEqual(reset.board.amount.value(), 256)
        reset.board.default.click()
        reset.engine.default.click()
        reset.commit()
        self.assertEqual(memory.load(), {N73.id: 192})

    def test_fixed_phones_and_skins(self):
        for phone in (N70, NGAGE, *(p for p in devices.PHONES if not p.engine)):
            dialog = MemoryDialog(None, phone)
            self.assertIsNone(dialog.board)
            with self.assertRaises(ValueError):
                memory.save(phone, 512, 0)
            dialog.engine.custom.click()
            dialog.engine.amount.setValue(7168)
            dialog.commit()
            self.assertEqual(memory.engine_mb(), 7168)
            self.assertEqual(Runner(phone).memory, 0)

    def test_bad_values_and_cancel(self):
        for value in ('[]', '{', '{"engine": 999999, "srm320": 64}', '{"engine": "7777", "srm320": true}'):
            (self.temp / 'memory.json').write_text(value)
            self.assertEqual(memory.phone_mb(N95), 0)
            self.assertEqual(memory.engine_mb(), 0)
        dialog = MemoryDialog(None, N95)
        dialog.board.custom.click()
        dialog.board.amount.setValue(8000)
        self.assertEqual(dialog.board.value(), 1024)
        dialog.reject()
        self.assertEqual(memory.phone_mb(N95), 0)

    def test_bridge_invocation(self):
        memory.save(N95, 256, 0)
        ssh = Mock()
        channel = ssh.get_transport.return_value.open_session.return_value
        channel.recv_ready.return_value = channel.recv_stderr_ready.return_value = False
        channel.exit_status_ready.return_value = True
        channel.recv_exit_status.return_value = 0
        runner = Runner(N95)
        runner.upload = Mock()
        def end(cmd):
            self.assertTrue(cmd.endswith('run nokia-n95-8gb-rm320 srm320 256 0 0'))
            runner.stopping = True
        channel.exec_command.side_effect = end
        runner.stream(ssh, None)
        channel.exec_command.assert_called_once()

    def test_operator_sent_as_one_value_only_when_online(self):
        import shlex
        for online in (False, True):
            runner = Runner(N95)
            runner.online = online
            runner.operator = "D'Art & Co"
            runner.upload = Mock()
            ssh = Mock()
            channel = ssh.get_transport.return_value.open_session.return_value
            channel.recv_ready.return_value = channel.recv_stderr_ready.return_value = False
            channel.exit_status_ready.return_value = True
            channel.recv_exit_status.return_value = 0
            def end(command):
                args = shlex.split(command)
                self.assertEqual('IFZ_OPERATOR=' + runner.operator in args, online)
                self.assertEqual('--internet' in args, online)
                runner.stopping = True
            channel.exec_command.side_effect = end
            runner.stream(ssh, None)
            channel.exec_command.assert_called_once()

    def test_engine_uses_saved_allocation_and_has_default(self):
        self.enterContext(patch.object(machine.engine_disk, 'prepare_disk'))
        (self.temp / 'work.qcow2').touch()
        self.enterContext(patch.object(machine, 'VM', self.temp))
        sock = self.enterContext(patch.object(machine.socket, 'socket'))
        sock.return_value.__enter__.return_value.connect_ex.return_value = 1
        self.enterContext(patch.object(machine.time, 'sleep'))
        popen = self.enterContext(patch.object(machine.sp, 'Popen'))
        popen.return_value.poll.return_value = None
        popen.return_value.pid = 1
        for saved, expected in ((6144, '6144'), (0, '5120')):
            memory.save(N95, 256, saved)
            machine.up()
            args = popen.call_args.args[0]
            self.assertEqual(args[args.index('-m') + 1], expected)
            self.assertEqual(args[args.index('-accel') + 1], 'whpx,kernel-irqchip=on')
            self.assertIn('whpx,kernel-irqchip=off', args)

    def test_button_accessible_at_both_widths(self):
        apply_style(self.app)
        w = Studio()
        self.addCleanup(w.close)
        w.setAttribute(Qt.WA_DontShowOnScreen)
        w.show()
        for width in (877, 1170, 878):
            w.resize(width, 630)
            self.app.processEvents()
            self.assertTrue(w.menu_button.isVisible())
            self.assertTrue(w.start.isVisible())
            self.assertFalse(w.menu_button.geometry().intersects(w.start.geometry()))
            self.assertTrue({w.ram,w.rom,w.package,w.skin,w.explorer}.issubset(set(w.menu.actions())))
            self.assertNotIn('Memory card', [action.text() for action in w.menu.actions()])
            if self.app.platformName() == 'windows':
                self.assertGreaterEqual(w.detail.width(), w.detail.sizeHint().width())
