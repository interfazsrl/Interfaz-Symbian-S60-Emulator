"""Exercise local readiness and comparisons without installed phone data."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication, QMainWindow

from studio import engine_panel, environment, runner


def referenceValues():
    return {key: value for key, (_, value) in environment.REFERENCE.items()}


class EnvironmentTests(TestCase):
    def testVersionBuildAndChipsetDifferencesStaySeparateFromFailures(self):
        facts = referenceValues()
        self.assertEqual(engine_panel.summary(environment.compare(facts)), "Matches reference")
        facts["hostQemu"] = "10.1.0"
        facts["guestLegacySha256"] = "0" * 64
        facts["machine"] = "pc"
        self.assertEqual(engine_panel.summary(environment.compare(facts)), "3 differences")
        facts["compiler"] = "Failed"
        self.assertEqual(engine_panel.summary(environment.compare(facts)), "Engine check failed")

    def testFailedCompilerDoesNotBlockTheLegacyProbe(self):
        facts = {}

        def verifyTools(client, *, legacy, building):
            self.assertTrue(building)
            if not legacy:
                raise RuntimeError("Missing build tools")
            return ["EKA1 QEMU 11.1.3"]

        with (
            patch.object(environment, "readGuestFacts", return_value={"guestCpus": "4"}),
            patch.object(
                environment.installation,
                "verifyEngine",
                side_effect=verifyTools,
            ) as verify,
        ):
            errors = environment.checkAll(object(), facts)
        self.assertEqual(errors, {"compiler": "Missing build tools"})
        self.assertEqual(facts["compiler"], "Failed")
        self.assertEqual(facts["legacy"], "Passed")
        self.assertEqual(facts["guestCpus"], "4")
        self.assertEqual(verify.call_count, 2)

    def testEmptyCatalogChecksHostOnlyUntilExplicitCheck(self):
        with (
            patch.object(runner, "_warmup", None),
            patch.object(runner.machine, "ready", return_value=True),
            patch.object(environment, "hostFacts", return_value={"hostQemu": "10.1.0"}),
            patch.object(runner.installation, "verifyLocal") as verify,
            patch.object(runner, "connect") as connect,
            patch.object(environment, "checkAll", return_value={}) as check,
        ):
            report = Mock()
            self.assertFalse(runner.warmEngine([], report))
            runner._warmup.join(3)
            verify.assert_called_once()
            connect.assert_not_called()
            report.assert_called_once_with({"hostQemu": "10.1.0", "local": "Passed"}, {})
            self.assertTrue(runner.warmEngine([], report, force=True))
            runner._warmup.join(3)
            connect.assert_called_once()
            check.assert_called_once()
            self.assertEqual(report.call_args.args[0]["space"], "Passed")

    def testMissingHostFilesStopBeforeBootAndDoNotReadStaleAcceleration(self):
        phone = SimpleNamespace(engine="sample", state=Mock())
        with (
            patch.object(runner, "_warmup", None),
            patch.object(runner.machine, "ready", return_value=True),
            patch.object(environment, "hostFacts", return_value={"acceleration": "Pending"}),
            patch.object(
                runner.installation, "verifyLocal", side_effect=RuntimeError("Missing file")
            ),
            patch.object(runner, "connect") as connect,
            self.assertLogs(level="ERROR"),
        ):
            report = Mock()
            self.assertTrue(runner.warmEngine([phone], report))
            runner._warmup.join(3)
            connect.assert_not_called()
            report.assert_called_once_with({"local": "Failed"}, {"local": "Missing file"})


class PanelTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.host = QMainWindow()
        self.addCleanup(self.host.close)
        self.host.used = False
        self.panel = engine_panel.EnginePanel(self.host)
        self.addCleanup(self.panel.close)

    def testWarningOpensTheLocalComparisonAndClearsAfterRepair(self):
        self.assertTrue(self.panel.indicator.isHidden())
        facts = referenceValues()
        facts.update(acceleration="TCG", apic="Unknown")
        self.panel.complete(facts, {})
        self.assertFalse(self.panel.indicator.isHidden())
        self.assertIn("TCG", self.panel.indicator.text())
        self.panel.indicator.click()
        table = self.panel.dialog.table
        self.assertEqual(table.topLevelItemCount(), len(environment.REFERENCE))
        first = table.topLevelItem(0)
        self.assertEqual(
            [first.text(index) for index in range(4)], ["Acceleration", "WHPX", "TCG", "Different"]
        )
        self.panel.complete(referenceValues(), {})
        self.assertTrue(self.panel.indicator.isHidden())
        self.assertEqual(self.panel.dialog.title.text(), "Matches reference")

    def testPhoneCheckPreservesUnrelatedFailures(self):
        self.panel.complete({"compiler": "Failed"}, {"compiler": "Missing tools"})
        self.panel.receive({"legacy": "Passed"}, {})
        self.panel.open()
        self.assertEqual(self.panel.dialog.problem.text(), "Missing tools")
        self.panel.receive({"compiler": "Passed"}, {})
        self.assertTrue(self.panel.dialog.problem.isHidden())
        self.assertEqual(self.panel.dialog.title.text(), "Partial check")

    def testRepeatedClickDoesNotStartConcurrentChecks(self):
        with patch.object(engine_panel, "warmEngine", return_value=True) as warm:
            self.panel.open()
            self.panel.dialog.retry.click()
            self.panel.dialog.retry.click()
            warm.assert_called_once()
            self.assertTrue(warm.call_args.kwargs["force"])
            self.assertTrue(self.host.used)
            self.assertFalse(self.panel.dialog.retry.isEnabled())
            self.panel.publish(referenceValues(), {})
            self.assertTrue(self.panel.dialog.retry.isEnabled())
