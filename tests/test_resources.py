"""Resource settings and telemetry with synthetic devices and no running emulator."""

import json
import shlex
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from app import Studio
from studio import devices, memory, resources
from studio.memory_dialog import ResourcesDialog
from studio.resource_panel import MISSING
from studio.runner import Runner

MODELS = {candidatePhone.code: candidatePhone for candidatePhone in devices.PHONES}
N95, N93, N808, N6600 = (MODELS[code] for code in ("RM-320", "RM-55", "RM-807", "NHL-10"))


class ResourceTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(devices, "DATA", self.temp))
        self.enterContext(patch.object(memory, "engineLimit", return_value=16384))

    def dialog(self, phone=N95):
        dialog = ResourcesDialog(None, phone)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        return dialog

    def testBadValuesAndIncompatibleOptions(self):
        self.assertEqual(resources.normalize(N93, []), resources.load(N93))
        bad = dict(
            profile="Custom",
            cpu=True,
            priority="admin",
            buffer_ms=25,
            fps=61,
            msaa=0,
            filter="nearest",
            graphics="host",
            volume=-1,
        )
        self.assertEqual(resources.normalize(N93, bad), dict(resources.load(N93), profile="Custom"))
        self.assertEqual(resources.normalize(N808, bad)["msaa"], 0)
        self.assertEqual(resources.normalize(N808, bad)["graphics"], "auto")
        self.assertEqual(resources.normalize(N95, bad)["graphics"], "host")
        self.assertEqual(
            resources.normalize(N95, dict(profile="Original", cpu=20)), resources.load(N95)
        )
        invalid = dict(accelerometer="unknown", angle=360, tilt=True)
        self.assertEqual(resources.normalize(N95, invalid), resources.load(N95))
        manual = dict(accelerometer="manual", angle=90, tilt=-40)
        self.assertEqual(resources.normalize(N93, manual), resources.load(N93))
        self.assertEqual(
            resources.runtime(resources.ORIGINAL), resources.runtime(resources.load(N95))
        )

    def testPoseIsTransientAndScopedToSensorBoards(self):
        for model in (N95, N93, N808, N6600, MODELS["RM-356"], MODELS["RM-159"]):
            worker = Runner(model)
            worker.send = Mock()
            before = worker.controls.copy()
            for angle in (0, 270, 270, 0):
                worker.setPose(angle)
            calls = [sendCall.args for sendCall in worker.send.call_args_list]
            if resources.hasAccelerometer(model):
                self.assertEqual(
                    calls,
                    [("gravity-view", 270), ("gravity-view", 0)],
                )
            else:
                self.assertEqual(
                    calls,
                    [],
                )
            self.assertEqual(before, worker.controls)

    def testPresetsRoundtripAllModels(self):
        for phone in devices.PHONES:
            with self.subTest(phone=phone.code):
                dialog = self.dialog(phone)
                panel = dialog.panel
                self.assertEqual(panel.settings(), resources.load(phone))
                self.assertEqual(panel.renderer.isEnabled(), phone.boardCode == "RM-320")
                self.assertEqual("msaa" in panel.controls, phone.boardCode == "RM-807")
                self.assertEqual(
                    "Sensors" in panel.tabs,
                    phone.boardCode in ("RM-320", "RM-159", "RM-807", "RM-356"),
                )
                self.assertEqual(
                    panel.tabs["Processes"].isHidden(), bool(phone.legacy or not phone.engine)
                )
                panel.volume.setValue(67)
                panel.profile.setCurrentText("Performance")
                self.assertEqual(
                    panel.settings(),
                    dict(
                        resources.preset(phone, "Performance"),
                        volume=67,
                        profile="Performance",
                        **resources.SENSOR_DEFAULTS,
                    ),
                )
                panel.cpu.setValue(34)
                self.assertEqual(panel.profile.currentText(), "Custom")
                panel.profile.setCurrentText("Original")
                self.assertEqual(panel.settings(), dict(resources.load(phone), volume=67))
                dialog.close()
        self.assertFalse((self.temp / "memory.json").exists())

    def testAccelerometerRotationTiltAndTemplatePersistence(self):
        phone = replace(N95, code="RM-1234", template=N95)
        dialog = self.dialog(phone)
        panel = dialog.panel
        panel.tabs["Sensors"].click()
        self.assertEqual(panel.accelerometer.currentData(), "auto")
        self.assertTrue(panel.manual.isHidden())
        panel.accelerometer.setCurrentText("Manual")
        self.app.processEvents()
        self.assertTrue(panel.manual.isVisible())
        centre = QPoint(panel.dial.width() // 2, panel.dial.height() // 2)
        for angle, offset, axis in [
            (0, (0, -80), "Y  1.000 g"),
            (90, (80, 0), "X  -1.000 g"),
            (180, (0, 80), "Y  -1.000 g"),
            (270, (-80, 0), "X  1.000 g"),
        ]:
            QTest.mouseClick(panel.dial, Qt.LeftButton, pos=centre + QPoint(*offset))
            self.assertEqual(panel.angle.value(), angle)
            self.assertIn(axis, panel.gravity.text())
        panel.tiltSlider.setValue(90)
        self.assertEqual(panel.tilt.value(), 90)
        self.assertIn("Z  1.000 g", panel.gravity.text())
        panel.tilt.setValue(-90)
        self.assertEqual(panel.tiltSlider.value(), -90)
        self.assertIn("Z  -1.000 g", panel.gravity.text())
        panel.angle.setValue(359)
        self.assertEqual(panel.dial.value(), 359)
        panel.angle.stepUp()
        self.assertEqual(panel.dial.value(), 0)
        panel.angle.stepDown()
        self.assertEqual(panel.profile.currentText(), "Original")
        panel.profile.setCurrentText("Performance")
        panel.volume.setValue(37)
        dialog.commit()
        self.assertEqual(resources.load(N95)["accelerometer"], "auto")
        again = self.dialog(phone)
        self.assertEqual(again.panel.accelerometer.currentData(), "manual")
        self.assertEqual(again.panel.angle.value(), 359)
        self.assertEqual(again.panel.tilt.value(), -90)
        worker = Runner(phone)
        worker.send = Mock()
        again.bind(worker)
        again.panel.accelerometer.setCurrentText("Off")
        self.assertTrue(again.panel.manual.isHidden())
        again.commit()
        self.assertEqual(worker.controls["profile"], "Performance")
        self.assertEqual(worker.controls["volume"], 37)
        self.assertEqual(worker.controls["accelerometer"], "off")
        self.assertEqual(worker.controls["angle"], 359)
        worker.send.assert_called_with("resources-config", resources.runtime(worker.controls))

    def testLiveGravityPreviewCoalescesDragsAndCloseUndoesOnlyEdits(self):
        dialog = self.dialog()
        panel = dialog.panel
        worker = Runner(N95)
        worker.send = Mock()
        dialog.bind(worker)
        panel.select("Sensors")
        worker.send.assert_called_once_with("resources-watch", True)
        worker.send.reset_mock()
        panel.accelerometer.setCurrentText("Manual")
        for angle in range(260, 272):
            panel.dial.setValue(angle)
        panel.tiltSlider.setValue(3)
        worker.send.assert_not_called()
        QTest.qWait(170)
        saved = dict(accelerometer="manual", angle=271, tilt=3)
        worker.send.assert_called_once_with("gravity-preview", saved)
        self.assertEqual(worker.controls, resources.load(N95))
        self.assertEqual(worker.controls["accelerometer"], "auto")
        dialog.commit()
        worker.send.assert_called_with("resources-config", resources.runtime(worker.controls))
        self.assertEqual(worker.controls, resources.load(N95))
        worker.send.reset_mock()
        panel.profile.setCurrentText("Performance")
        panel.accelerometer.setCurrentText("Off")
        QTest.qWait(170)
        worker.send.assert_called_once_with("gravity-preview", dict(saved, accelerometer="off"))
        self.assertEqual(worker.controls["profile"], "Original")
        panel.accelerometer.setCurrentText("Follow phone")
        dialog.reject()
        self.assertFalse(panel.previewTimer.isActive())
        self.assertEqual(
            [sendCall.args for sendCall in worker.send.call_args_list[1:]],
            [("gravity-preview", saved), ("resources-watch", False)],
        )
        self.assertEqual(resources.load(N95)["angle"], 271)
        self.assertEqual(resources.load(N95)["profile"], "Original")

    def testApplyCancelsPendingSensorUpdateAndRestoresUnchangedValue(self):
        dialog = self.dialog(N808)
        panel = dialog.panel
        panel.select("Sensors")
        panel.accelerometer.setCurrentText("Manual")
        self.assertFalse(panel.previewTimer.isActive())
        worker = Runner(N808)
        worker.send = Mock()
        dialog.bind(worker)
        worker.send.reset_mock()
        panel.angle.setValue(270)
        dialog.commit()
        self.assertFalse(panel.previewTimer.isActive())
        worker.send.assert_called_once_with("resources-config", resources.runtime(worker.controls))
        worker.send.reset_mock()
        panel.angle.setValue(90)
        QTest.qWait(170)
        panel.angle.setValue(270)
        dialog.commit()
        dialog.close()
        self.assertEqual(
            [sendCall.args for sendCall in worker.send.call_args_list],
            [
                ("gravity-preview", dict(accelerometer="manual", angle=90, tilt=0)),
                ("gravity-preview", dict(accelerometer="manual", angle=270, tilt=0)),
                ("resources-watch", False),
            ],
        )

    def testApplySensorsRechecksUnchangedPoseAfterNativeSettingChanged(self):
        dialog = self.dialog()
        worker = Runner(N95)
        worker.send = Mock()
        dialog.bind(worker)
        dialog.panel.select("Sensors")
        worker.send.reset_mock()
        dialog.commit()
        worker.send.assert_called_once_with("gravity-preview", resources.SENSOR_DEFAULTS)
        dialog.panel.select("CPU")
        dialog.commit()
        worker.send.assert_called_once_with("gravity-preview", resources.SENSOR_DEFAULTS)

    def testIndependentProfileAndSharedEngineRam(self):
        custom = replace(N95, code="RM-1234", template=N95)
        dialog = self.dialog(custom)
        memory.save(N95, 220, 6656, 128, 512)
        dialog.panel.cpu.setValue(47)
        dialog.panel.volume.setValue(0)
        dialog.panel.renderer.setCurrentIndex(dialog.panel.renderer.findData("soft"))
        dialog.commit()
        self.assertEqual(memory.engineMb(), 6656)
        self.assertEqual(memory.storageMb(N95), (128, 512))
        self.assertEqual(memory.phoneMb(N95), 220)
        self.assertEqual(resources.load(N95)["cpu"], 0)
        self.assertEqual(Runner(custom).controls["graphics"], "soft")
        self.assertEqual(Runner(custom).audio.volume, 0)
        again = self.dialog(custom)
        self.assertEqual(again.panel.cpu.value(), 47)
        again.panel.profile.setCurrentText("Original")
        again.panel.volume.setValue(100)
        again.commit()
        self.assertNotIn(custom.profileId + ".resources", memory.load())

    def testLiveMetricsProcessesAndEndConfirmation(self):
        dialog = self.dialog()
        runner = Runner(N95)
        runner.send = Mock()
        runner.online = True
        runner.gateway = Mock()
        runner.gateway.stats.return_value = dict(
            rx_bps=1024, tx_bps=512, connections=3, connected=True, rx_bytes=200, tx_bytes=400
        )
        dialog.bind(runner)
        dialog.bind(runner)
        runner.send.assert_called_once_with("resources-watch", True)
        panel = dialog.panel
        panel.tabs["Processes"].click()
        runner.send.assert_called_with("resources-processes", True)
        data = dict(
            cpu_pct=88,
            engine_cpu_pct=45,
            rss_mb=20,
            engine_used_mb=2048,
            engine_total_mb=4096,
            phone_total_mb=100,
            phone_free_mb=30,
            cpu_limit=35,
            priority="high",
            c_total_mb=100,
            c_free_mb=11,
            processes=[
                dict(pid=1, name="System", priority=300, can_end=True),
                dict(pid=22, name="Browser", priority=300, can_end=True, cpu_pct=5.5),
            ],
        )
        packet = b"STUDIO " + json.dumps(["resources", data]).encode() + b"\n"
        runner.readNotifications(packet[:50])
        runner.readNotifications(packet[50:])
        panel.tick()
        self.assertEqual(panel.charts[0].text, "88%")
        self.assertEqual(panel.charts[3].text, "50%")
        self.assertEqual(panel.phoneUsed.text(), "70.0 MB / 100 MB")
        self.assertEqual(panel.space["C"].text(), "11.0 MB / 100 MB")
        self.assertEqual(panel.effective.text(), "35% / High")
        self.assertEqual(panel.link.text(), "Connected")
        self.assertEqual(panel.connections.text(), "3")
        self.assertEqual(panel.receiveChart.text, "1.0 KB/s")
        self.assertEqual(panel.sendChart.text, "512 B/s")
        self.assertFalse(panel.table.isColumnHidden(2))
        self.assertTrue(panel.table.isColumnHidden(3))
        panel.table.setCurrentItem(panel.table.topLevelItem(0))
        self.assertFalse(panel.end.isEnabled())
        panel.table.setCurrentItem(panel.table.topLevelItem(1))
        self.assertTrue(panel.end.isEnabled())
        panel.search.setText("system")
        self.assertFalse(panel.end.isEnabled())
        panel.search.clear()
        runner.resourceSample.emit(data)
        self.assertTrue(panel.end.isEnabled())
        runner.send.reset_mock()
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.No):
            panel.end.click()
        runner.send.assert_not_called()
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.Yes):
            panel.end.click()
        runner.send.assert_called_once_with("resources-kill", 22)
        panel.tabs["Overview"].click()
        runner.send.assert_called_with("resources-processes", False)
        panel.lastSample = panel.lastSample - 6
        panel.tick()
        self.assertEqual(panel.charts[0].text, MISSING)
        self.assertEqual(panel.effective.text(), MISSING)
        dialog.close()
        runner.send.assert_called_with("resources-watch", False)
        self.assertFalse(panel.timer.isActive())
        runner.resourceSample.emit(data)
        self.assertEqual(panel.latest, {})

    def testNumericProcessSortAndConfirmedIdentity(self):
        dialog = self.dialog()
        panel = dialog.panel
        worker = Runner(N95)
        worker.send = Mock()
        dialog.bind(worker)
        panel.select("Processes")
        tasks = [
            dict(pid=10, name="Player", cpu_pct=30, can_end=True),
            dict(pid=101, name="Calendar", cpu_pct=4, can_end=True),
        ]
        panel.populate(tasks)
        panel.table.sortByColumn(2, Qt.DescendingOrder)
        panel.populate(tasks[::-1])
        first = panel.table.topLevelItem(0)
        self.assertEqual(first.text(0), "Player")
        panel.table.setCurrentItem(first)
        worker.send.reset_mock()

        def replaced():
            panel.populate([dict(tasks[0], name="Replacement")])
            return QMessageBox.Yes

        with patch.object(QMessageBox, "exec", side_effect=replaced):
            panel.end.click()
        worker.send.assert_not_called()

    def testResetOneLimitKeepsOtherCustomValues(self):
        panel = self.dialog().panel
        panel.cpu.setValue(70)
        panel.fps.setValue(20)
        self.assertFalse(panel.cpu.resetButton.isHidden())
        panel.cpu.resetButton.click()
        self.assertTrue(panel.cpu.resetButton.isHidden())
        self.assertEqual(panel.settings()["cpu"], 0)
        self.assertEqual(panel.settings()["fps"], 20)
        panel.profile.setCurrentText("Original")
        self.assertTrue(panel.fps.resetButton.isHidden())

    def testLiveApplyAndStoppedState(self):
        dialog = self.dialog(N808)
        panel = dialog.panel
        worker = Runner(N808)
        worker.send = Mock()
        dialog.bind(worker)
        self.assertEqual(dialog.saveButton.text(), "Apply")
        panel.volume.setValue(24)
        panel.profile.setCurrentText("Performance")
        panel.cpu.setValue(80)
        panel.fps.setValue(30)
        dialog.board.custom.click()
        dialog.board.amount.setValue(700)
        dialog.saveButton.click()
        self.assertTrue(dialog.isVisible())
        self.assertIn("Restart", panel.message.text())
        self.assertEqual(worker.memory, 0)
        self.assertEqual(worker.audio.stats()["volume"], 24)
        self.assertEqual(worker.audio.stats()["buffer_ms"], 60)
        worker.send.assert_called_with(
            "resources-config",
            dict(
                cpu=80,
                fps=30,
                priority="high",
                graphics="auto",
                msaa=0,
                filter="auto",
                accelerometer="auto",
                angle=0,
                tilt=0,
            ),
        )
        self.assertEqual(worker.controls, resources.load(N808))
        self.assertEqual(Runner(N808).memory, 700)
        worker.readNotifications(b'STUDIO ["resource-message","Could not verify MSAA."]\n')
        self.assertEqual(panel.message.text(), "Could not verify MSAA.")
        worker.stopping = True
        dialog.bind(worker)
        self.assertEqual(dialog.saveButton.text(), "Save")
        self.assertIsNone(panel.worker)
        self.assertFalse(panel.timer.isActive())
        self.assertEqual(panel.playback.text(), MISSING)
        self.assertEqual(panel.status.text(), "Stopped")

    def testResourceConfigAndOperatorAreSeparateValues(self):
        memory.save(N95, 0, 0, controls=dict(profile="Custom", priority="low", cpu=43, fps=15))
        worker = Runner(N95)
        worker.online = True
        worker.operator = "A & B's"
        worker.upload = Mock()
        ssh = Mock()
        channel = ssh.get_transport.return_value.open_session.return_value
        channel.recv_ready.return_value = channel.recv_stderr_ready.return_value = False
        channel.exit_status_ready.return_value = True
        channel.recv_exit_status.return_value = 0

        def stopWorkerAfterCommand(_):
            return setattr(worker, "stopping", True)

        channel.exec_command.side_effect = stopWorkerAfterCommand
        worker.stream(ssh, None)
        args = shlex.split(channel.exec_command.call_args.args[0])
        self.assertEqual(args.count("env"), 1)
        self.assertIn("IFZ_OPERATOR=" + worker.operator, args)
        config = next(argument for argument in args if argument.startswith("IFZ_RESOURCES="))
        self.assertEqual(json.loads(config.partition("=")[2]), resources.runtime(worker.controls))

    def testModelessSingletonFollowsPhoneStartAndStop(self):
        window = Studio()
        self.addCleanup(window.close)
        window.setAttribute(Qt.WA_DontShowOnScreen)
        window.show()
        window.ram.trigger()
        dialog = window.resourceWindow
        self.assertFalse(dialog.isModal())
        self.assertEqual(dialog.windowTitle(), "Resources")
        window.memoryDialog()
        self.assertIs(window.resourceWindow, dialog)
        worker = Runner(window.phone)
        window.worker = worker
        try:
            window.state()
            self.assertIs(dialog.panel.worker, worker)
            self.assertTrue(window.ram.isEnabled())
            window.record("Resources", "Test marker")
            self.assertIn("Test marker", dialog.panel.log.toPlainText())
        finally:
            window.worker = None
            window.state()
        self.assertIsNone(dialog.panel.worker)
        window.list.setCurrentRow((window.list.currentRow() + 1) % window.list.count())
        self.assertIsNone(window.resourceWindow)
