"""Use synthetic process records only. No emulator or imported profile needed."""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

import studio_resources as resources


class TestSystemdScope(TestCase):
    @skipUnless(
        sys.platform == "linux" and os.environ.get("INTERFAZ_TEST_CPU_SCOPE") == "1",
        "Opt-in test for a temporary Linux appliance",
    )
    def testLimitOneSyntheticProcess(self):
        socket = Path.cwd() / "build/instances/stest/qmp.sock"
        args = [
            "qemu-synthetic",
            "-c",
            "import time; time.sleep(60)",
            "-qmp",
            "unix:" + str(socket),
        ]
        with subprocess.Popen(args, executable=sys.executable) as child:
            try:
                status = {"qemu_pid": child.pid}
                proc, birth, _ = resources._instance("stest", status)
                self.assertNotEqual(
                    resources._group(proc).name, "interfaz-phone-%s-%s.scope" % (child.pid, birth)
                )
                initial = resources._group(resources.PROC / "self")
                for cpu, priority in ((25, "low"), (100, "high"), (0, "normal")):
                    resources._control(proc, birth, cpu, priority)
                    self.assertIsNone(child.poll())
                    self.assertEqual(resources._group(resources.PROC / "self"), initial)
            except subprocess.CalledProcessError as error:
                self.fail(error.stderr.decode(errors="replace"))
            finally:
                child.terminate()


class TestGuestResources(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(Path, "cwd", return_value=root))
        self.enterContext(patch.object(resources, "PROC", root / "proc"))
        self.enterContext(patch.object(resources, "CGROUP", root / "group"))
        self.proc = resources.PROC / "22"
        self.proc.mkdir(parents=True)
        self.socket = root / "build/instances/stest/qmp.sock"
        self.setArgv(self.socket)
        self.stat(42)
        (self.proc / "io").write_text("read_bytes: 4096\nwrite_bytes: 1024\n")
        (self.proc / "statm").write_text("1024 512 0 0 0 0 0\n")
        (resources.PROC / "meminfo").write_text("MemTotal: 1048576 kB\nMemAvailable: 524288 kB\n")
        (resources.PROC / "stat").write_text("cpu  100 0 0 200 0 0 0 0\n")
        self.state = dict(qemu_pid=22, state="idle", power="on", agent={"pid": "0x6"})
        self.notify = Mock()
        self.client = Mock()

        def readMonitorState():
            return self.state

        self.monitor = resources.ResourceMonitor(
            "stest",
            threading.Event(),
            self.notify,
            readMonitorState,
            client=self.client,
            stats=False,
        )

    def setArgv(self, socket):
        (self.proc / "cmdline").write_bytes(
            b"qemu-studio-camera\0-qmp\0unix:" + os.fsencode(socket) + b",server=on,wait=off\0"
        )

    def stat(self, ticks):
        fields = ["0"] * 25
        fields[11], fields[19] = str(ticks), "54321"
        (self.proc / "stat").write_text("22 (qemu (main)) " + " ".join(fields))

    def testIdentifiesExactPhone(self):
        self.assertEqual(resources._instance("stest", self.state), (self.proc, 54321, 42))
        with self.assertRaises(ValueError):
            resources._instance("sother", self.state)
        folder = Path.cwd() / "build/ngage/sess-phone-stest"
        folder.mkdir(parents=True)
        (folder / "qemu.pid").write_text("22")
        self.setArgv(folder / "qmp")
        self.assertEqual(resources._instance("stest", {"state": "running"}), (self.proc, 54321, 42))
        self.monitor.requested = (30, "low")
        with patch.object(resources, "_bus") as bus, self.assertRaises(ValueError):
            self.monitor._poll()
        bus.assert_not_called()

    def testUsageDeltaAndIdentityChange(self):
        self.enterContext(patch.object(resources.time, "monotonic", side_effect=[11, 13, 14]))
        usage = resources._Usage()
        first = usage.sample(self.proc, 54321, 42)
        self.assertNotIn("cpu_pct", first)
        self.assertEqual(first["engine_used_mb"], 512)
        (self.proc / "io").write_text("read_bytes: 8192\nwrite_bytes: 3072\n")
        (resources.PROC / "stat").write_text("cpu  150 0 0 350 0 0 0 0\n")
        data = usage.sample(self.proc, 54321, 42 + resources.TICKS)
        self.assertEqual(data["engine_cpu_pct"], 25)
        self.assertEqual(data["cpu_pct"], 50)
        self.assertEqual(data["read_bps"], 2048)
        self.assertEqual(data["write_bps"], 1024)
        self.assertNotIn("cpu_pct", usage.sample(self.proc, 54322, 12))

    def testCpuScopeIsPerProcessAndReversible(self):
        scope = "interfaz-phone-22-54321.scope"
        group = resources.CGROUP / scope
        group.mkdir(parents=True)
        (self.proc / "cgroup").write_text("0::/session-7.scope\n")

        def fakeBus(method, *args):
            if method == "StartTransientUnit":
                self.assertIn("PIDs", args)
                self.assertEqual(args[args.index("PIDs") + 3], self.proc.name)
                (self.proc / "cgroup").write_text("0::/" + scope + "\n")
            self.assertIn(scope, args)
            quota = int(args[args.index("CPUQuotaPerSecUSec") + 2])
            if quota == 2**64 - 1:
                quotaLabel = "max"
            else:
                quotaLabel = str(quota // 50)
            (group / "cpu.max").write_text(quotaLabel + " 20000")
            (group / "cpu.weight").write_text(args[args.index("CPUWeight") + 2])

        with patch.object(resources, "_bus", side_effect=fakeBus) as bus:
            self.monitor._poll()
            bus.assert_not_called()
            self.monitor.requested = (25, "high")
            self.monitor._poll()
            self.assertEqual(self.monitor.applied, (25, "high"))
            self.monitor.requested = resources.DEFAULT
            self.monitor._poll()
            self.assertEqual(self.monitor.applied, resources.DEFAULT)
            self.assertEqual(
                [call.args[0] for call in bus.call_args_list],
                ["StartTransientUnit", "SetUnitProperties"],
            )

    def testInputValidationAndNoBlockingCalls(self):
        for value in (True, -3, 5, 200, "40"):
            self.monitor.handle("resources-config", {"cpu": value})
        self.monitor.handle("resources-config", {"priority": "root"})
        self.monitor.handle("resources-kill", "app*")
        self.assertTrue(self.monitor.events.empty())
        self.monitor.handle("resources-config", {"cpu": 60, "priority": "low", "fps": 0})
        self.assertEqual(self.monitor.events.get_nowait(), ("resources-config", (60, "low")))
        self.client.call.assert_not_called()

    def testExpiredPidAndUnverifiedSettings(self):
        (self.proc / "cgroup").write_text("0::/session-7.scope\n")
        with patch.object(resources, "_bus") as bus:
            with self.assertRaises(RuntimeError):
                resources._control(self.proc, 222, 30, "low")
            bus.assert_not_called()
        self.monitor.requested = (30, "low")
        self.monitor.watching = True
        self.state["agent"] = None
        with patch.object(resources, "_bus", side_effect=PermissionError()):
            self.monitor._poll()
        sample = self.notify.call_args.args[1]
        self.assertNotIn("cpu_limit", sample)
        self.assertTrue(sample["control_status"])
        self.assertIn("rss_mb", sample)
        self.client.call.assert_not_called()

    def testStockConfigStaysIdleUntilWatched(self):
        watched = threading.Event()
        self.monitor.status = Mock(return_value={**self.state, "agent": None})

        def markMonitorActive(event, data):
            return watched.set()

        self.monitor.notify = markMonitorActive
        self.monitor.handle("resources-config", {"cpu": 0, "priority": "normal"})
        self.monitor.handle("resources-watch", True)
        self.monitor.start()
        self.addCleanup(self.monitor.done.set)
        self.assertTrue(watched.wait(2))
        self.monitor.done.set()
        self.monitor.status.assert_called_once()

    def testControlErrorReportedOnceAndUnlimitedCanRecover(self):
        (self.proc / "cgroup").write_text("0::/session-7.scope\n")
        self.monitor.requested = (30, "low")
        with patch.object(resources, "_bus", side_effect=PermissionError()):
            self.monitor._poll()
            self.monitor.nextControl = 0
            self.monitor._poll()
        self.notify.assert_called_once_with("resource-message", self.monitor.controlStatus)
        self.assertIsNone(self.monitor.applied)
        self.monitor.requested, self.monitor.nextControl = resources.DEFAULT, 0
        self.monitor._poll()
        self.assertEqual(self.monitor.applied, resources.DEFAULT)
        self.assertEqual(self.monitor.controlStatus, "")

    def testAgentSnapshotAndStaleAppGuard(self):
        task = dict(
            pid="0x2a", name="Player[20001122]0001", uid3="0x20001122", exit="pending", prio=300
        )
        service = dict(pid="0x3", name="SysAp", uid3="0x10000003", exit="pending", prio=350)
        windows = [{"name": "40|20001122|Player|"}, {"name": "40|10000003|System|"}]
        replies = dict(
            ps={"items": [task, service]},
            wg={"items": windows},
            kill={},
            mem={"ram_kb": 65536, "free_kb": 10240},
        )
        commands = []

        def call(req, timeout):
            commands.append((req["cmd"], req["args"]))
            return dict(ok=True, **replies[req["cmd"]])

        self.client.call.side_effect = call

        def readProcessStats(client):
            return dict(
                c_free_kb=20480, c_total_kb=32768, processes={42: dict(cpu_us=410000, ram_kb=360)}
            )

        self.monitor.stats = readProcessStats
        self.monitor.watching = self.monitor.details = True
        self.monitor._poll()
        sample = self.notify.call_args.args[1]
        self.assertEqual(sample["phone_free_mb"], 10)
        self.assertEqual(sample["c_free_mb"], 20)
        self.assertEqual(sample["c_total_mb"], 32)
        self.assertEqual(sample["processes"][0]["ram_kb"], 360)
        self.assertEqual(self.monitor.tasks[42]["cpu_us"], 410000)
        self.assertEqual([row["can_end"] for row in sample["processes"]], [True, False])
        self.monitor._end(3)
        self.monitor._end(99)
        task["name"] = "another process"
        self.monitor._end(42)
        self.assertFalse(any(commandArguments == "kill" for commandArguments, args in commands))
        task["name"] = "Player[20001122]0001"
        self.monitor._end(42)
        self.assertEqual(commands[-1], ("kill", ["2a"]))

    def testBoundedPayloadAndCpuDelta(self):
        task = dict(pid=1, uid=2, name="Player", priority=300, can_end=False, cpu_us=120000)
        tasks = {
            processId: dict(task, pid=processId, name="λ" * 90) for processId in range(1, 2000)
        }
        rows = resources._rows(tasks, {1: dict(task, cpu_us=20000)}, 2)
        self.assertEqual(rows[0]["cpu_pct"], 5)
        self.assertLess(len(json.dumps(rows)), 60000)
