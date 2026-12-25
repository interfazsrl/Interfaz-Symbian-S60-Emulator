"""Drive discovery against a synthetic instance and a simulated Symbian agent."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import studio_phone_files as files


class PhoneDrives(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        side = root / "build/instances/sdemo"
        self.folder = side / "drives"
        self.folder.mkdir(parents=True)
        (side / "instance.toml").touch()
        self.client = Mock()
        self.client.alive.return_value = False
        self.instance = Mock()
        self.instance.read.return_value = {"_dir": str(side)}
        self.instance.device_id.return_value = "model"
        self.instance.running.return_value = False
        sydb = Mock()
        sydb.Client.return_value = self.client
        self.enterContext(patch.dict(sys.modules, sydb=sydb, instance=self.instance))
        self.enterContext(patch.object(Path, "cwd", return_value=root))
        self.enterContext(patch.object(sys, "path", sys.path.copy()))
        self.enterContext(patch.dict("os.environ", {}))
        self.overview = dict(
            engine="model",
            instance="sdemo",
            live=False,
            storage=[0, 0],
            drive="",
            op="list",
            parts=[],
            records=[],
        )

    def testOfflineListsOnlyExistingImagesWithoutSelectingStorage(self):
        with patch("studio_storage.selectVolumes") as select:
            self.assertEqual(files.dispatch(self.overview), {"drives": []})
            self.assertEqual(list(self.folder.iterdir()), [])
            (self.folder / "nvmemory2.img").write_bytes(b"card")
            internal = self.folder / "nvmemory.img"
            internal.mkdir()
            self.assertEqual(files.dispatch(self.overview), {"drives": ["E"]})
            internal.rmdir()
            internal.write_bytes(b"phone")
            self.assertEqual(files.dispatch(self.overview), {"drives": ["C", "E"]})
            select.assert_not_called()
        self.instance.running.return_value = True
        with self.assertRaisesRegex(ValueError, "stopped"):
            files.dispatch(self.overview)

    def testOfflineNeverRoutesLiveOnlyDrivesToACard(self):
        (self.folder / "nvmemory2.img").write_bytes(b"card")
        with (
            patch("studio_storage.selectVolumes") as select,
            patch.object(files, "offline") as handle,
        ):
            for drive in "DYZ":
                with (
                    self.subTest(drive=drive),
                    self.assertRaisesRegex(ValueError, "Start the phone"),
                ):
                    files.dispatch(dict(self.overview, drive=drive))
            select.assert_not_called()
            handle.assert_not_called()

    def testStoppedDriveListingNeedsNoTransferDirectory(self):
        for letter, name in [("C", "nvmemory.img"), ("E", "nvmemory2.img")]:
            image = self.folder / name
            image.touch()
            with (
                self.subTest(drive=letter),
                patch("studio_storage.selectVolumes"),
                patch(
                    "studio_files._run",
                    side_effect=["::/Apps/\n", "APPS  <DIR>  2026-01-01 10:00\n"],
                ) as run,
            ):
                listing = files.dispatch(dict(self.overview, drive=letter))
                self.assertEqual(listing["entries"][0]["name"], "Apps")
                self.assertEqual(run.call_args.args[0], image)

    def testLiveRootsIncludeEmptyDrivesAndSkipUnmountedOnes(self):
        def call(data, timeout):
            if data["op"] == "status":
                return dict(ok=True, power="on", agent=True)
            self.assertEqual(data["cmd"], "ls")
            roots.append(data["args"][0])
            if data["args"][0][0] not in mounted:
                code = {"Y": -46, "E": -20}.get(data["args"][0][0], -18)
                return dict(ok=False, error=f"ls: error {code} GetDir failed")
            return dict(ok=True, items=[])

        self.client.call.side_effect = call
        for mounted in ("CDEYZ", "CDZ", "CE"):
            roots = []
            result = files.dispatch(dict(self.overview, live=True))
            self.assertEqual(result, {"drives": list(mounted)})
            self.assertEqual(roots, [letter + ":\\" for letter in "CDEYZ"])
        for drive in "DY":
            mounted = drive
            result = files.dispatch(dict(self.overview, live=True, drive=drive, parts=["Apps"]))
            self.assertEqual(result, {"entries": []})
            self.assertEqual(roots[-1], drive + ":\\Apps\\")

    def testLiveFailuresAreReported(self):
        self.client.call.side_effect = [
            dict(ok=True, power="on", agent=True),
            dict(ok=True, items=[]),
            dict(ok=False, error="timeout (ls)"),
        ]
        with self.assertRaisesRegex(RuntimeError, "timeout"):
            files.dispatch(dict(self.overview, live=True))

    def testOnlyOverviewAcceptsAnEmptyDrive(self):
        for change in (
            dict(parts=["Apps"]),
            dict(records=[dict(path=["file"])]),
            dict(op="mkdir", records=[dict(path=["Apps"])]),
            dict(drive="CD"),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                files.validate(dict(self.overview, **change), None)
        with self.assertRaises(ValueError):
            files.remote("", [])

    def testRamIsWritableButSystemFoldersAndRomStayProtected(self):
        request = dict(
            self.overview, drive="D", live=True, op="mkdir", records=[dict(path=["Games"])]
        )
        files.validate(request, None)
        for change in (
            dict(drive="Y"),
            dict(drive="Z"),
            dict(parts=["Sys"]),
            dict(parts=["PRIVATE"]),
            dict(parts=["resource"]),
        ):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "read-only"):
                files.validate(dict(request, **change), None)
