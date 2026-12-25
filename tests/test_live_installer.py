import json
import subprocess
import sys
from contextlib import chdir
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

import studio_live
from guest import access_point
from studio.devices import DEFAULT_PHONE, PHONES
from studio.runner import Runner


class LiveInstaller(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.sis = self.home / "ifz_0123456789abcdef0123.sisx"
        self.sis.write_bytes(b"package")
        self.client = Mock()
        self.stop = Mock()
        self.stop.is_set.return_value = False
        self.stop.wait.return_value = False
        self.notice = self.enterContext(patch("studio_live.notify"))

    def helperBuild(self, *args):
        names = {
            ("bash", "studio-guest/build.sh", "agent"): ("devagent", "boothook", "dafs"),
            ("bash", "studio-guest/build.sh"): ("ifzopen",),
        }
        for name in names[args]:
            (self.tools / (name + ".exe")).write_bytes(b"test binary")

    def helperTree(self):
        self.enterContext(chdir(self.home))
        self.tools = self.home / "build/n95apps"
        self.tools.mkdir(parents=True)
        source = self.home / "studio-guest"
        source.mkdir()
        (source / "build.sh").write_bytes(b"engine-local builder")
        (source / "open_package.cpp").write_bytes(b"test opener")

    def testCleanEngineUsesLocalBuilderAndReusesCachedTools(self):
        self.helperTree()
        (self.tools / "devagent.exe").touch()
        build = Mock(side_effect=self.helperBuild)
        for _ in range(2):
            self.assertEqual(
                studio_live.prepare(self.home, "model", build, StringIO(), fresh=True),
                (["--install"], True),
            )
        self.assertEqual(build.call_count, 2)

    def testBuildFailureDoesNotAbortBootOrRequestMissingBinaries(self):
        self.helperTree()
        log = StringIO()
        build = Mock(
            side_effect=subprocess.CalledProcessError(1, ["bash", "studio-guest/build.sh"])
        )
        self.assertEqual(
            studio_live.prepare(self.home, "model", build, log, fresh=True), (None, False)
        )
        self.assertIn("Phone agent unavailable", log.getvalue())
        self.assertEqual(
            studio_live.prepare(self.home, "model", Mock(), log, fresh=True), (None, False)
        )
        self.assertIn("incomplete", log.getvalue())

    def testOpenerFailureDoesNotDisableAccessPointAgent(self):
        self.helperTree()

        def build(*args):
            if args[-1] == "agent":
                self.helperBuild(*args)
            else:
                raise OSError("opener failed")

        log = StringIO()
        self.assertEqual(
            studio_live.prepare(self.home, "model", build, log, fresh=True), (["--install"], False)
        )
        self.assertIn("opener failed", log.getvalue())
        self.assertFalse((self.tools / "ifzopen.version").exists())

    def testExistingAgentDoesNotRequireRebuildingEmptyCache(self):
        self.helperTree()
        (self.home / "drives").mkdir()
        (self.home / "drives/nvmemory.img").write_bytes(b"phone")
        build = Mock()
        with patch.object(studio_live.subprocess, "run", return_value=Mock(returncode=0)):
            self.assertEqual(studio_live.prepareAgent(self.home, build), [])
        build.assert_not_called()
        self.assertFalse((self.home / "recovery").exists())

    def testStartupHelpersForEveryProfileWithAndWithoutVirtualSim(self):
        helpers = {
            "engine/access_point.py",
            "engine/modern_operator.py",
            "engine/studio_live.py",
            "engine/studio-guest/build.sh",
            "engine/studio-guest/open_package.cpp",
        }
        sim = {"engine/studio-guest/build_ap.sh", "engine/studio-guest/access_point.cpp"}
        for phone in PHONES:
            for online in (False, True):
                with self.subTest(model=phone.boardCode, online=online):
                    runner = Runner(phone)
                    runner.online = online
                    with patch("studio.runner.publishHelper") as publish:
                        runner.upload(MagicMock())
                    uploads = [call.args[2] for call in publish.call_args_list]
                    self.assertEqual(
                        "engine/keyboard_e72.py" in uploads,
                        phone.boardCode in ("RM-346", "RM-530"),
                    )
                    for path in helpers:
                        self.assertEqual(uploads.count(path), int(not phone.legacy), path)
                    for path in sim:
                        self.assertEqual(
                            uploads.count(path), int(online and not phone.legacy), path
                        )
                    self.assertEqual(
                        "engine/legacy_network.py" in uploads, bool(online and phone.legacy)
                    )

    def testFirstOfflineBootWithoutUdaInstallsOnceOnNewC(self):
        self.helperTree()
        device, instance = Mock(), Mock()
        device.uda_image.return_value = None
        device.drive_sizes.return_value = {"nvmem": "64M"}
        device.size_bytes.return_value = 64 << 20
        instance.read.return_value = {"_dir": str(self.home), "name": self.home.name}
        instance.device_id.return_value = "model"
        instance.running.return_value = False
        image = self.home / "drives/nvmemory.img"

        def writeFormattedDrive(path, size):
            return path.write_bytes(b"FAT")

        with (
            patch.dict(sys.modules, device=device, instance=instance, access_point=access_point),
            patch("studio_storage._format", side_effect=writeFormattedDrive) as fmt,
            patch.object(studio_live.subprocess, "run", return_value=Mock(returncode=0)) as mdir,
        ):
            self.assertEqual(
                studio_live.prepare(self.home, "model", self.helperBuild, StringIO()),
                (["--install"], True),
            )
            mdir.assert_not_called()
            self.assertEqual(image.read_bytes(), b"FAT")
            image.write_bytes(b"phone with agent")
            self.assertEqual(
                studio_live.prepare(self.home, "model", self.helperBuild, StringIO()), ([], True)
            )
            fmt.assert_called_once()
            self.assertEqual(image.read_bytes(), b"phone with agent")
        self.assertFalse((self.home / "recovery").exists())

    def testMissingFormatterAllowsBootButUnsafeVolumeDoesNot(self):
        helper, build = Mock(), Mock()
        with patch.dict(sys.modules, access_point=helper):
            helper.prepareVolume.side_effect = FileNotFoundError("mformat")
            self.assertEqual(
                studio_live.prepare(self.home, "model", build, StringIO()), (None, False)
            )
            for error in (ValueError("wrong instance"), FileExistsError("concurrent drive")):
                helper.prepareVolume.side_effect = error
                with self.assertRaises(type(error)):
                    studio_live.prepare(self.home, "model", build, StringIO())
        build.assert_not_called()
        self.assertFalse((self.home / "drives").exists())

    def testUnreadableDriveNeverRequestsInstallOrCreatesBackup(self):
        self.helperTree()
        image = self.home / "drives/nvmemory.img"
        image.parent.mkdir()
        image.write_bytes(b"not mounted")
        log, build = StringIO(), Mock()
        with patch.object(studio_live.subprocess, "run", return_value=Mock(returncode=1)) as mdir:
            self.assertEqual(studio_live.prepare(self.home, "model", build, log), (None, False))
        mdir.assert_called_once()
        self.assertEqual(mdir.call_args.args[0], ["mdir", "-i", image, "::/"])
        self.assertIn("Cannot read", log.getvalue())
        build.assert_not_called()
        self.assertFalse((self.home / "recovery").exists())
        self.assertEqual(image.read_bytes(), b"not mounted")

    def testRetryAfterFailedFirstBootPreservesExistingDrive(self):
        self.helperTree()
        (self.home / "drives").mkdir()
        image = self.home / "drives/nvmemory.img"
        image.write_bytes(b"original drive")

        # A previous build failure left a new C: with no agent installed.
        def mdir(args, **options):
            if args[-1] == "::/":
                return Mock(returncode=0)
            else:
                return Mock(returncode=1)

        with patch.object(studio_live.subprocess, "run", side_effect=mdir):
            self.assertEqual(
                studio_live.prepare(self.home, "model", self.helperBuild, StringIO()),
                (["--install"], True),
            )
        self.assertEqual(image.read_bytes(), b"original drive")
        self.assertEqual(
            (self.home / "recovery/before-installer.img").read_bytes(), b"original drive"
        )

    def testConflictingComponentsStillPreventAgentInstallation(self):
        self.helperTree()
        (self.home / "drives").mkdir()
        (self.home / "drives/nvmemory.img").write_bytes(b"phone")
        build = Mock()
        log = StringIO()
        with patch.object(
            studio_live.subprocess,
            "run",
            side_effect=[Mock(returncode=exitCode) for exitCode in (0, 1, 1, 0, 1)],
        ):
            self.assertEqual(studio_live.prepare(self.home, "model", build, log), (None, False))
        build.assert_not_called()
        self.assertIn("Conflicting phone components", log.getvalue())

    def test808KeepawakeStillRunsWhenPackageOpenerFailed(self):
        self.client.call.side_effect = [
            dict(ok=True, agent={"version": 7}, power="on", state="idle"),
            dict(ok=True),
        ]
        self.stop.is_set.side_effect = [False, True]
        studio_live.service(
            self.client, self.home, Mock(), self.stop, StringIO(), bluetooth808=True, opener=False
        )
        self.assertEqual(self.client.call.call_count, 2)
        self.assertEqual(self.client.call.call_args.args[0]["cmd"], "keepawake")
        self.notice.assert_not_called()

    def test808BluetoothPreventsIdleLockWithoutForcingAnUnlock(self):
        online = dict(ok=True, agent={"version": 7}, power="on", state="booting")
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                requests = []
                statuses = iter([online, online, dict(online, agent=None), online])

                def call(request, timeout):
                    if request["op"] == "status":
                        return next(statuses)
                    requests.append(request)
                    return {"ok": True}

                self.client.call.side_effect = call
                self.stop.is_set.side_effect = [False] * 4 + [True]
                studio_live.service(
                    self.client, self.home, Mock(), self.stop, StringIO(), bluetooth808=enabled
                )
                if enabled:
                    self.assertEqual(
                        requests,
                        [{"op": "agent", "cmd": "keepawake", "args": ["on"]}] * 2,
                    )
                else:
                    self.assertEqual(
                        requests,
                        [{"op": "agent", "cmd": "keepawake", "args": ["on"]}] * 0,
                    )

    def testInteractiveFlow(self):
        self.client.call.side_effect = [
            {"ok": True, "items": []},
            {"ok": True},
            {"ok": True, "last": 0},
            {"ok": True, "pid": 20},
            {"ok": True, "last": 2, "events": [{"pid": 2, "reason": -4}, {"pid": 20, "reason": 0}]},
            {"ok": True, "items": [{"name": "40|101F875A|Installer|"}]},
            {"ok": True, "items": []},
            {"ok": True},
        ]
        studio_live.install(self.client, self.sis, self.stop)
        calls = [request.args[0] for request in self.client.call.call_args_list]
        self.assertEqual(
            [request["op"] for request in calls],
            ["agent", "put", "events", "agent", "events", "agent", "agent", "agent"],
        )
        self.assertEqual(calls[3]["args"], [studio_live.OPENER])
        self.assertEqual(calls[3]["raw"], "E:\\Install\\" + self.sis.name)
        self.assertEqual(calls[-1]["args"], [calls[3]["raw"]])
        self.assertEqual(calls[-1]["cmd"], "rm")
        self.assertFalse(self.sis.exists())

    def testRejectsBadTokenAndConflictingInstaller(self):
        for name in ["other.sis", "test.exe", "ifz_0123456789abcdef0123.jar"]:
            file = self.home / name
            file.write_bytes(b"test")
            with self.assertRaises(ValueError):
                studio_live.install(self.client, file, self.stop)
            self.assertTrue(file.exists())
        self.client.call.assert_not_called()
        self.client.call.return_value = {"ok": True, "items": [{"name": "40|101f875a|Installer|"}]}
        with self.assertRaisesRegex(RuntimeError, "Finish"):
            studio_live.install(self.client, self.sis, self.stop)
        self.assertFalse(self.sis.exists())
        self.assertEqual(self.client.call.call_count, 1)

    def testFailedTransferDoesNotOpenFile(self):
        self.client.call.side_effect = [
            {"ok": True, "items": []},
            {"ok": False, "error": "Card is full"},
        ]
        with self.assertRaisesRegex(RuntimeError, "Card is full"):
            studio_live.install(self.client, self.sis, self.stop)
        self.assertEqual(self.client.call.call_count, 2)
        self.assertFalse(self.sis.exists())

    def testStopDoesNotLaunch(self):
        self.client.call.side_effect = [{"ok": True, "items": []}, {"ok": True}]
        self.stop.is_set.return_value = True
        studio_live.install(self.client, self.sis, self.stop)
        self.assertNotIn(
            "run", [clientCall.args[0].get("cmd") for clientCall in self.client.call.call_args_list]
        )

    def testReadyMessageAcrossReadsAndDoubleSend(self):
        runner = Runner(DEFAULT_PHONE)
        ready = []
        runner.installReady.connect(ready.append)
        self.assertFalse(runner.install(self.sis))
        runner.readNotifications(b"noise\nSTU")
        runner.readNotifications(b"DIO " + json.dumps(["ready", True]).encode() + b"\n")
        self.assertTrue(runner.install(self.sis))
        self.assertFalse(runner.install(self.sis))
        self.assertEqual(ready, [True, False])
        self.assertEqual(runner.pending.get_nowait(), ("stage", self.sis))
        runner.stop()
        runner.readNotifications(b'STUDIO ["ready",true]\n')
        self.assertFalse(runner.install(self.sis))
        self.assertTrue(self.sis.is_file())
