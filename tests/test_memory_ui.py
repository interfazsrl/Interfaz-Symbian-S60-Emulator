import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

import machine
from app import Studio, applyStyle
from studio import devices, memory
from studio.memory_dialog import MemoryDialog
from studio.runner import Runner

MODELS = {phone.code: phone for phone in devices.PHONES}
N95, N70, N73, NGAGE = [MODELS[code] for code in ("RM-320", "RM-84", "RM-132", "NEM-4")]


class MemoryTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(devices, "DATA", self.temp))
        self.enterContext(patch.object(memory, "engineLimit", return_value=16384))

    def testDefaultAndCustomOnlyApplyOnNextSession(self):
        current = Runner(N95)
        dialog = MemoryDialog(None, N95)
        self.assertIn("168 MB", dialog.board.default.text())
        self.assertTrue(dialog.engine.default.isChecked())
        self.assertFalse(dialog.board.amount.isEnabled())
        dialog.board.custom.click()
        dialog.board.amount.setValue(256)
        dialog.engine.custom.click()
        dialog.engine.amount.setValue(6144)
        dialog.saveButton.click()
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
        self.assertEqual(memory.load(), {N73.profileId: 192})

    def testFixedPhonesAndSkins(self):
        for phone in (
            N70,
            NGAGE,
            *(candidatePhone for candidatePhone in devices.PHONES if not candidatePhone.engine),
        ):
            dialog = MemoryDialog(None, phone)
            self.assertIsNone(dialog.board)
            with self.assertRaises(ValueError):
                memory.save(phone, 512, 0)
            dialog.engine.custom.click()
            dialog.engine.amount.setValue(7168)
            dialog.commit()
            self.assertEqual(memory.engineMb(), 7168)
            self.assertEqual(Runner(phone).memory, 0)

    def testBadValuesAndCancel(self):
        for value in (
            "[]",
            "{",
            '{"engine": 999999, "srm320": 64}',
            '{"engine": "7777", "srm320": true}',
        ):
            (self.temp / "memory.json").write_text(value)
            self.assertEqual(memory.phoneMb(N95), 0)
            self.assertEqual(memory.engineMb(), 0)
        dialog = MemoryDialog(None, N95)
        dialog.board.custom.click()
        dialog.board.amount.setValue(8000)
        self.assertEqual(dialog.board.value(), 896)
        dialog.reject()
        self.assertEqual(memory.phoneMb(N95), 0)

    def testExistingOversizedPhoneRamFallsBackWithoutResettingOtherSettings(self):
        settings = self.temp / "memory.json"
        settings.write_text(
            '{"srm320":1024,"srm320.external":1024,"engine":8192,"srm132":1024,'
            '"srm320.resources":{"graphics":"host"}}'
        )
        original = settings.read_bytes()
        self.assertEqual(Runner(N95).memory, 0)
        self.assertEqual(memory.engineMb(), 8192)
        self.assertEqual(memory.storageMb(N95)[1], 1024)
        self.assertEqual(Runner(N73).memory, 1024)
        dialog = MemoryDialog(None, N95)
        self.assertTrue(dialog.board.default.isChecked())
        self.assertEqual(dialog.board.amount.value(), 168)
        self.assertEqual(dialog.board.amount.maximum(), 896)
        dialog.reject()
        with self.assertRaises(ValueError):
            memory.save(N95, 897, 8192)
        self.assertEqual(settings.read_bytes(), original)
        memory.save(N95, 896, 8192)
        self.assertEqual(Runner(N95).memory, 896)
        self.assertEqual(memory.load()["srm320.resources"], {"graphics": "host"})

    def testN93UsesItsOwnRamRange(self):
        phone = MODELS["RM-55"]
        (self.temp / "memory.json").write_text('{"srm55":512,"srm320":512}')
        self.assertEqual(Runner(phone).memory, 0)
        self.assertEqual(Runner(N95).memory, 512)
        dialog = MemoryDialog(None, phone)
        self.assertTrue(dialog.board.default.isChecked())
        self.assertEqual(dialog.board.amount.value(), 128)
        self.assertEqual(dialog.board.amount.maximum(), 256)
        dialog.board.custom.click()
        dialog.board.amount.setValue(256)
        dialog.commit()
        self.assertEqual(Runner(phone).memory, 256)
        self.assertEqual(Runner(N95).memory, 512)

    def testBridgeInvocation(self):
        memory.save(N95, 256, 0)
        ssh = Mock()
        channel = ssh.get_transport.return_value.open_session.return_value
        channel.recv_ready.return_value = channel.recv_stderr_ready.return_value = False
        channel.exit_status_ready.return_value = True
        channel.recv_exit_status.return_value = 0
        runner = Runner(N95)
        runner.upload = Mock()

        def end(commandArguments):
            self.assertTrue(commandArguments.endswith("run nokia-n95-8gb-rm320 srm320 256 0 0"))
            runner.stopping = True

        channel.exec_command.side_effect = end
        runner.stream(ssh, None)
        channel.exec_command.assert_called_once()

    def testOperatorSentAsOneValueOnlyWhenOnline(self):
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
                self.assertEqual("IFZ_OPERATOR=" + runner.operator in args, online)
                self.assertEqual("--internet" in args, online)
                runner.stopping = True

            channel.exec_command.side_effect = end
            runner.stream(ssh, None)
            channel.exec_command.assert_called_once()

    def testEngineUsesSavedAllocationAndHasDefault(self):
        self.enterContext(patch.object(machine.engine_disk, "prepareDisk"))
        self.enterContext(patch.object(machine.host_check, "hasWhpx", return_value=True))
        self.enterContext(
            patch.object(machine.host_check, "selectMachine", return_value="pc-i440fx-11.2")
        )
        (self.temp / "work.qcow2").touch()
        self.enterContext(patch.object(machine, "ENGINE_DIRECTORY", self.temp))
        sock = self.enterContext(patch.object(machine.socket, "socket"))
        sock.return_value.__enter__.return_value.connect_ex.return_value = 1
        self.enterContext(patch.object(machine.time, "sleep"))
        popen = self.enterContext(patch.object(machine.subprocess, "Popen"))
        popen.return_value.poll.return_value = None
        popen.return_value.pid = 1
        for saved, expected in ((6144, "6144"), (0, "5120")):
            memory.save(N95, 256, saved)
            machine.startEngine()
            args = popen.call_args.args[0]
            self.assertEqual(args[args.index("-m") + 1], expected)
            self.assertEqual(args[args.index("-accel") + 1], "whpx,kernel-irqchip=on")
            self.assertEqual(args.count("-accel"), 1)
            self.assertEqual(args[args.index("-machine") + 1], "pc-i440fx-11.2")

    def testButtonAccessibleAtBothWidths(self):
        applyStyle(self.app)
        window = Studio()
        self.addCleanup(window.close)
        window.setAttribute(Qt.WA_DontShowOnScreen)
        window.show()
        for width in (877, 1170, 878):
            window.resize(width, 630)
            self.app.processEvents()
            self.assertTrue(window.menuButton.isVisible())
            self.assertTrue(window.start.isVisible())
            self.assertFalse(window.menuButton.geometry().intersects(window.start.geometry()))
            self.assertTrue(
                {window.ram, window.rom, window.package, window.skin, window.explorer}.issubset(
                    set(window.menu.actions())
                )
            )
            self.assertNotIn("Memory card", [action.text() for action in window.menu.actions()])
            if self.app.platformName() == "windows":
                self.assertGreaterEqual(window.detail.width(), window.detail.sizeHint().width())
