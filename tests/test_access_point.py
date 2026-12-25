"""Offline checks for the Symbian virtual-SIM runtime and packet-data helper."""

import subprocess
import sys
import threading
import tomllib
from contextlib import chdir
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import studio_live
from guest import access_point as accessPoint
from guest import studio_net


class AccessPointTests(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.side = self.home / "sphone"
        self.side.mkdir()
        self.image = self.side / "drives/nvmemory.img"
        self.device = Mock()
        self.instance = Mock()
        self.instance.read.return_value = {"_dir": str(self.side), "name": self.side.name}
        self.instance.device_id.return_value = "model"
        self.instance.running.return_value = False
        self.fcntl = Mock()
        self.enterContext(
            patch.dict(sys.modules, device=self.device, instance=self.instance, fcntl=self.fcntl)
        )

    def testExistingPhoneDataIsNotFormatted(self):
        self.image.parent.mkdir()
        self.image.write_bytes(b"personal data")
        self.assertFalse(accessPoint.prepareVolume(self.side, "model"))
        self.device.drive_image.assert_not_called()
        self.assertEqual(self.image.read_bytes(), b"personal data")

    def testFirstBootWithoutUdaInstallsIntoNewFatVolume(self):
        self.device.uda_image.return_value = None
        self.device.drive_sizes.return_value = {"nvmem": "64M"}
        self.device.size_bytes.return_value = 64 << 20

        def create(stage, size):
            self.assertEqual(size, 64)
            self.assertFalse(self.image.exists())
            stage.write_bytes(b"fresh FAT")

        with patch("studio_storage._format", create):
            self.assertTrue(accessPoint.prepareVolume(self.side, "model"))
        self.assertEqual(self.image.read_bytes(), b"fresh FAT")

    def testRunningOrMismatchedPhoneIsRejected(self):
        with self.assertRaises(ValueError):
            accessPoint.prepareVolume(self.side, "different")
        self.instance.running.return_value = True
        with self.assertRaises(ValueError):
            accessPoint.prepareVolume(self.side, "model")
        self.assertFalse(self.image.exists())

    def testSimIndicationsAreForTheCurrentBootOnly(self):
        phone = {"overrides": {"modem": {"sim_service_status": {"0x02": 3}}}}
        profile = {
            "modem": {
                "indications": [dict(channel=35, res=9, msg=239, data="05 06", after="09 C0")]
            }
        }
        studio_net._simReady(phone, profile)
        modem = phone["overrides"]["modem"]
        self.assertEqual(modem["sim_service_status"], {"0x01": 1, "0x02": 3})
        self.assertEqual(
            [messageText["data"] for messageText in modem["indications"]],
            ["05 01", "0D 0B 08 00 00"],
        )
        self.assertEqual(profile["modem"]["indications"][0]["data"], "05 06")
        studio_net._simReady(phone, phone["overrides"])
        self.assertEqual(len(modem["indications"]), 2)

    def testIscConnectsExistingPacketQueuesOnlyOnOlderBoards(self):
        source = (
            Path(__file__).resolve().parents[1] / "vendor/qembian/src/standins/_shared/iscpeer.inl"
        ).read_text(encoding="utf-8")
        output = accessPoint.iscDriver(source)
        self.assertIn("case 6: // RIscApi::DataReceive", output)
        self.assertIn("case 18: // RIscApi::DataSend", output)
        self.assertIn("case 34: // RIscApi::DataReceiveCancel", output)
        self.assertIn("case 36: // RIscApi::NotifyFlowControlStatusCancel", output)
        self.assertEqual(output.count("TryDeliverData();"), source.count("TryDeliverData();") + 1)
        self.assertIn("m[12] = 0x6c;", output)
        with self.assertRaises(ValueError):
            accessPoint.iscDriver("unrecognized modem")
        with patch.dict(sys.modules, studio_icons=Mock()):
            self.device.load.return_value = {"standins": [{"name": "other"}]}
            self.assertIsNone(accessPoint.accessRom("sphone", "model", None))

    def modemBuild(self, run, engine):
        project = Path(__file__).resolve().parents[1]
        model = "nokia-n93-rm55"
        profile = tomllib.loads(
            (project / "guest" / model / "model.toml").read_text(encoding="utf-8")
        )
        profile["_model"] = model
        driver = Path("src/standins/_shared/iscpeer.inl")
        (engine / driver).parent.mkdir(parents=True)
        (engine / driver).write_bytes((project / "vendor/qembian" / driver).read_bytes())
        original = engine / "build/roms/rm55"
        (original / "gen").mkdir(parents=True)
        stage = engine / "build/instances/srm55/access/temporary"
        stage.mkdir(parents=True)
        accessPoint._buildModem(stage, original, profile, engine, run)
        return stage

    def testN93ModemUsesOneOfflineNetworkOnUpgradedEngines(self):
        for bundledNetwork in ("", "--network=none --ulimit nofile=4096:4096"):
            with self.subTest(wrapper=bundledNetwork):
                if bundledNetwork:
                    engine = self.home / "installed engine"
                else:
                    engine = self.home / "clean engine"
                wrapper = engine / "scripts/in-container.sh"
                wrapper.parent.mkdir(parents=True)
                script = "exec podman run --arch 386 " + bundledNetwork + " ${CONTAINER_ARGS:-}"
                wrapper.write_text(script)
                run = Mock()
                stage = self.modemBuild(run, engine)
                run.assert_called_once()
                arguments = run.call_args.args
                self.assertEqual(arguments[:2], ("podman", "run"))
                networks = [arg for arg in arguments if arg.startswith("--network")]
                self.assertEqual(networks, ["--network=none"])
                self.assertIn("--pull=never", arguments)
                self.assertIn("--userns=keep-id", arguments)
                self.assertIn("nofile=4096:4096", arguments)
                self.assertIn(f"{engine}:/work:z", arguments)
                self.assertIn(
                    f"{stage / 'iscpeer.inl'}:/work/src/standins/_shared/iscpeer.inl:ro", arguments
                )
                self.assertIn("SYBORG_IN_CONTAINER=1", arguments)
                self.assertIn("SYBORG_BASEPORT=syborg", arguments)
                self.assertIn(
                    "SYBORG_DEVDIR=/work/build/instances/srm55/access/temporary", arguments
                )
                self.assertEqual(
                    arguments[-3:],
                    (
                        "localhost/qembian-legacy:squeeze-i386",
                        "/work/scripts/build-standins.sh",
                        "udeb",
                    ),
                )
                self.assertEqual(wrapper.read_text(), script)

    def testContainerErrorReportsOfflineOptionWithoutMaskingCompilerFailures(self):
        failure = subprocess.CalledProcessError(125, ["podman", "run"])
        with self.assertRaisesRegex(RuntimeError, r"Podman.*125.*Internet") as caught:
            self.modemBuild(Mock(side_effect=failure), self.home / "container")
        self.assertIs(caught.exception.__cause__, failure)
        compiler = subprocess.CalledProcessError(1, ["podman", "run"])
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            self.modemBuild(Mock(side_effect=compiler), self.home / "compiler")
        self.assertIs(caught.exception, compiler)

    def test3250OfflineDisplayCacheTracksBothSources(self):
        model = "nokia-3250-rm38@variant"
        self.instance.device_id.return_value = model
        self.device.ROOT = self.home
        self.device.load.return_value = {"standins": [{"name": "iscdriver"}]}
        self.device.build_dir.return_value = self.home
        lcd = self.home / "models/nokia-3250-rm38/lcd3250.cpp"
        build = self.home / "build3250.py"
        for path in (
            lcd,
            build,
            self.home / "src/standins/_shared/iscpeer.inl",
            self.home / "hybrid.img",
            self.home / "kernel-side.img",
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"original")

        def compose(*args):
            (args[3] / "result/modem.img").write_bytes(b"runtime")

        def runtime():
            return accessPoint.accessRom("sphone", model, compose)

        with (
            patch.dict(sys.modules, studio_icons=Mock()),
            patch.object(accessPoint, "_buildModem") as compileKernel,
        ):
            original = runtime()
            self.assertEqual(original, runtime())
            lcd.write_bytes(b"new rotation")
            updated = runtime()
            self.assertNotEqual(updated, original)
            build.write_bytes(b"new driver")
            self.assertNotEqual(updated, runtime())
            self.assertEqual(compileKernel.call_count, 3)

    def testModemLockSpansSharedBuildAndCompositionAcrossModels(self):
        self.device.ROOT = self.home
        self.device.load.return_value = {"standins": [{"name": "iscdriver"}]}
        self.device.build_dir.return_value = self.home
        for path in ("src/standins/_shared/iscpeer.inl", "hybrid.img", "kernel-side.img"):
            file = self.home / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"engine")

        def lock():
            handle, mode = self.fcntl.flock.call_args.args
            self.assertEqual(mode, self.fcntl.LOCK_EX)
            return handle

        def build(*args):
            self.assertFalse(lock().closed)

        def compose(*args):
            self.assertFalse(lock().closed)
            onlineIcons = args[4] == "nokia-n95-8gb-rm320"
            if onlineIcons:
                self.assertEqual(args[5], "1")
            else:
                self.assertEqual(args[5], "0")
            if onlineIcons:
                imageName = "icons.img"
            else:
                imageName = "modem.img"
            (args[3] / "result" / imageName).write_bytes(b"runtime")

        graphics = Mock(MODEL="nokia-n95-8gb-rm320")
        graphics._paths.return_value = (None, None, Path("sygl-cache"), None)
        with (
            patch.dict(sys.modules, studio_icons=graphics),
            patch.object(accessPoint, "_buildModem", side_effect=build) as compileKernel,
        ):
            for name, model in [("s159", "nokia-n95-rm159"), ("s320", "nokia-n95-8gb-rm320")]:
                side = self.home / name
                side.mkdir()
                self.instance.read.return_value = {"_dir": str(side), "name": name}
                self.instance.device_id.return_value = model
                image = accessPoint.accessRom(name, model, compose)
                self.assertTrue(lock().closed)
                self.assertEqual(image, accessPoint.accessRom(name, model, compose))
            self.assertEqual(self.fcntl.flock.call_count, 2)
            self.assertEqual(
                len({call.args[0].name for call in self.fcntl.flock.call_args_list}), 1
            )
            # A competing process finishes while this caller is waiting.
            image.unlink()

            def simulateConcurrentBuild(*_):
                return image.write_bytes(b"other process")

            self.fcntl.flock.side_effect = simulateConcurrentBuild
            self.assertEqual(
                accessPoint.accessRom(name, model, compose).read_bytes(), b"other process"
            )
            self.assertEqual(compileKernel.call_count, 2)

    def testAccessHelpersAreRecheckedAfterWaiting(self):
        self.enterContext(chdir(self.home))
        sourceFile = Path("studio-guest")
        sourceFile.mkdir()
        for file in ("access_point.cpp", "build_ap.sh"):
            (sourceFile / file).write_bytes(b"input")

        def build(*args):
            folder = args[-1]
            folder.mkdir()
            for file in ("ifzap.exe", "ifzsnap.exe"):
                (folder / file).write_bytes(b"tool")

        run = Mock(side_effect=build)
        folder = accessPoint._tools(run)
        self.assertEqual(folder, accessPoint._tools(run))
        self.fcntl.flock.assert_called_once()
        (folder / "ifzap.exe").write_bytes(b"")

        def restoreAccessHelper(*_):
            return (folder / "ifzap.exe").write_bytes(b"repaired")

        self.fcntl.flock.side_effect = restoreAccessHelper
        self.assertEqual(folder, accessPoint._tools(run))
        self.assertEqual(self.fcntl.flock.call_count, 2)
        run.assert_called_once()

    def testServiceWaitsForGuestResultAndNeverRunsHttpTest(self):
        client = Mock()
        client.call.side_effect = [
            {"ok": True, "state": "idle", "power": "on", "agent": True},
            {"ok": True, "items": [{"name": "Home screen"}]},
            {"ok": True},
            {"ok": True, "last": 7},
            {"ok": True, "pid": "a"},
            {
                "ok": True,
                "last": 9,
                "events": [{"pid": "b", "reason": -1}, {"pid": "a", "reason": 0}],
            },
            {"ok": True},
        ]
        with (
            patch.object(accessPoint, "_tools", return_value=self.home),
            patch.object(studio_live, "notify") as notify,
        ):
            accessPoint.service(
                client, self.side, "nokia-e72-rm530@variant", threading.Event(), StringIO(), None
            )
        requests = [item.args[0] for item in client.call.call_args_list]
        self.assertEqual(Path(requests[2]["local"]).name, "ifzsnap.exe")
        self.assertEqual(requests[4]["args"], [requests[2]["remote"]])
        self.assertNotIn("--test", str(requests))
        self.assertEqual(requests[6]["cmd"], "rm")
        self.assertEqual(requests[6]["args"], [requests[2]["remote"]])
        self.assertIn("Interfaz Internet", notify.call_args.args[1])

    def testShutdownSkipsAccessPointSetup(self):
        done = threading.Event()
        done.set()
        with patch.object(accessPoint, "_tools") as tools:
            accessPoint.service(None, self.side, "nokia-n93-rm55@variant", done, None, None)
            tools.assert_not_called()

    def testS6030EmptySmsAndProviderDisplayRecords(self):
        source = (
            Path(__file__).resolve().parents[1] / "vendor/qembian/src/standins/_shared/iscpeer.inl"
        ).read_text(encoding="utf-8")
        driver = accessPoint._sym91Sim(accessPoint.iscDriver(source))
        self.assertIn("q.iData[9] == 0xbd && q.iData[11] == 0x24", driver)
        self.assertIn("q.iLen = 52;", driver)
        self.assertIn("q.iData[9] == 0x22 && q.iData[10] == 1", driver)
        self.assertIn("q.iData[11] = 0x24;", driver)
        with self.assertRaises(ValueError):
            accessPoint._sym91Sim("unrecognized modem")
