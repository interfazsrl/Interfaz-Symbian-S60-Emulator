"""Host-side memory card workflows with temporary files and in-memory SFTP."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio.card_transfer import CardJob, batch, hostName


class CardWorkflowTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.output = self.root / "out"
        self.output.mkdir()
        self.job = CardJob(None, "export", destination=self.output)
        self.decide = self.enterContext(patch.object(self.job, "decide", return_value="cancel"))
        self.remote = {
            "stage/00000001": b"first",
            "stage/00000002": b"second",
            "stage/00000003": b"third",
        }
        self.sftp = Mock(spec=["get", "stat"])

        def downloadRemoteFile(key, dest):
            return Path(dest).write_bytes(self.remote[key])

        self.sftp.get.side_effect = downloadRemoteFile

        def readRemoteMetadata(key):
            return SimpleNamespace(st_size=len(self.remote[key]), st_mtime=1700000000)

        self.sftp.stat.side_effect = readRemoteMetadata

    def testDeepRoundTripKeepsEmptyFoldersAndRepeatedBasenames(self):
        album = self.root / "Music"
        deep = album.joinpath(*(["d"] * 40))
        (deep / "Empty").mkdir(parents=True)
        (album / "Empty").mkdir()
        sources = [self.root / "track", album / "track", deep / "track"]
        for sourceIndex, file in enumerate(sources):
            file.write_bytes(bytes([sourceIndex]) * sourceIndex)
        records, files = batch("upload", [album, sources[0]])
        self.assertCountEqual(files.values(), sources)
        self.assertEqual(len(files), 3)
        expected = [sources[0], album, *album.rglob("*")]
        self.assertCountEqual([self.root.joinpath(*row["path"]) for row in records], expected)
        for row in records:
            path = self.root.joinpath(*row["path"])
            if path.is_file():
                self.assertEqual(files[row["id"]], path)
            else:
                self.assertTrue(path.is_dir())
                self.assertNotIn("id", row)
        self.remote = {"stage/" + token: source.read_bytes() for token, source in files.items()}
        self.job.export(self.sftp, "stage", records)
        self.decide.assert_not_called()
        self.assertEqual(self.sftp.get.call_count, 3)
        for name in (album / "Empty", deep / "Empty"):
            self.assertEqual(list((self.output / name.relative_to(self.root)).iterdir()), [])
        for source in sources:
            dest = self.output / source.relative_to(self.root)
            self.assertEqual(dest.read_bytes(), source.read_bytes())
            self.assertEqual(int(dest.stat().st_mtime), 1700000000)

    def testSelectionRecordsDoNotFlattenFoldersOrMoveDestinations(self):
        names = ["Photos", "notes.txt"]
        for action in ("export", "delete"):
            self.assertEqual(batch(action, names), ([{"path": [name]} for name in names], {}))
        self.assertEqual(batch("rename", [("old", "new")]), ([{"path": ["old"], "new": "new"}], {}))
        self.assertEqual(
            batch("move", [("Photos", ("Images", "2026"))]),
            ([{"path": ["Photos"], "destination": ["Images", "2026"]}], {}),
        )

    def link(self, name, target):
        try:
            name.symlink_to(target, target_is_directory=target.is_dir())
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"Symlinks unavailable on this host: {error}")

    def testUploadRejectsNestedLinksAndMissingInputs(self):
        album = self.root / "Album"
        album.mkdir()
        link = album / "linked"
        with self.assertRaises(ValueError):
            batch("upload", [album / "missing"])
        self.link(link, self.output)
        for path in (album, link):
            with self.subTest(path=path), self.assertRaises(ValueError):
                batch("upload", [path])

    def testExportRejectsFolderAndFileLinksBeforeDownloading(self):
        target = self.root / "outside"
        target.write_bytes(b"original")
        self.link(self.output / "file", target)
        self.link(self.output / "folder", self.root)
        for item in ({"path": ["file"], "id": "00000002"}, {"path": ["folder"]}):
            with self.subTest(item=item), self.assertRaises(ValueError):
                self.job.export(self.sftp, "stage", [{"path": ["first"], "id": "00000001"}, item])
        self.assertEqual(target.read_bytes(), b"original")
        self.assertFalse((self.output / "first").exists())
        self.sftp.get.assert_not_called()
        self.decide.assert_not_called()

    def testExportMergesFoldersAndAsksOnceForAllConflicts(self):
        manifest = [
            {"path": ["Album"]},
            {"path": ["Album", "track"], "id": "00000001"},
            {"path": ["track"], "id": "00000002"},
            {"path": ["new"], "id": "00000003"},
            {"path": ["Empty"]},
        ]
        for policy in ("skip", "replace", "cancel"):
            with self.subTest(policy=policy):
                dest = self.output / policy
                (dest / "Album").mkdir(parents=True)
                (dest / "track").write_bytes(b"old")
                (dest / "Album" / "track").write_bytes(b"older")
                (dest / "Album" / "other").touch()
                job = CardJob(None, "export", destination=dest)
                self.sftp.reset_mock()
                with patch.object(job, "decide", return_value=policy) as decide:
                    job.export(self.sftp, "stage", manifest)
                    decide.assert_called_once_with([["Album", "track"], ["track"]])
                if policy == "replace":
                    self.assertEqual(
                        (dest / "Album" / "track").read_bytes(),
                        b"first",
                    )
                else:
                    self.assertEqual(
                        (dest / "Album" / "track").read_bytes(),
                        b"older",
                    )
                if policy == "replace":
                    self.assertEqual((dest / "track").read_bytes(), b"second")
                else:
                    self.assertEqual((dest / "track").read_bytes(), b"old")
                self.assertTrue((dest / "Album" / "other").exists())
                expected = {"Album", "track"}
                if policy == "cancel":
                    self.assertTrue(job.stats["cancelled"])
                    self.sftp.get.assert_not_called()
                else:
                    expected.update(("Empty", "new"))
                    self.assertTrue((dest / "Empty").is_dir())
                    self.assertEqual((dest / "new").read_bytes(), b"third")
                    if policy == "skip":
                        self.assertEqual(job.stats.get("skipped", 0), 2)
                    else:
                        self.assertEqual(job.stats.get("skipped", 0), 0)
                    if policy == "skip":
                        self.assertEqual(self.sftp.get.call_count, 1)
                    else:
                        self.assertEqual(self.sftp.get.call_count, 3)
                self.assertEqual({outputPath.name for outputPath in dest.iterdir()}, expected)

    def testWindowsBasenameValidationAlsoAppliesToDirectoryComponents(self):
        for name in ("music", "album [2].m4a", "café.ogg", "com10.txt", "no extension"):
            self.assertEqual(hostName(name), name)
        for name in (
            "",
            ".",
            "..",
            "a/b",
            r"a\b",
            "C:tmp",
            "a:b",
            "a*",
            "a?",
            "a|b",
            'a"b',
            "a<b",
            "a>b",
            "a.",
            "a ",
            "a\n",
            "con.txt",
            "nul",
            "COM1.mp3",
            "LPT9",
        ):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    hostName(name)
                with self.assertRaises(ValueError):
                    self.job.export(
                        self.sftp, "stage", [{"path": [name, "file"], "id": "00000001"}]
                    )
        self.sftp.get.assert_not_called()
        self.assertEqual(list(self.output.iterdir()), [])

    def testManifestValidationPrecedesDecisionsAndWrites(self):
        (self.output / "exists").touch()
        (self.output / "folder").mkdir()
        first = {"path": ["exists"], "id": "00000001"}
        for invalid in (
            {"path": []},
            {"path": ["exists"]},
            {"path": ["folder"], "id": "00000002"},
            {"path": ["bad"], "id": "../1"},
            {"path": ["bad"], "id": "00000a01"},
            {"path": ["exists"], "id": "00000002"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.job.export(self.sftp, "stage", [first, invalid])
        self.decide.assert_not_called()
        self.sftp.get.assert_not_called()

    def testIncompleteReplacementPreservesOriginalAndCleansTempFiles(self):
        dest = self.output / "track"
        dest.write_bytes(b"original")
        self.decide.return_value = "replace"

        def writePartialDownload(_, local):
            return Path(local).write_bytes(b"x")

        self.sftp.get.side_effect = writePartialDownload
        with self.assertRaises(OSError):
            self.job.export(self.sftp, "stage", [{"path": ["track"], "id": "00000001"}])
        self.assertEqual(list(self.output.iterdir()), [dest])
        self.assertEqual(dest.read_bytes(), b"original")

    def testFileAppearingDuringDownloadIsNotOverwritten(self):
        dest = self.output / "track"

        def receive(remote, local):
            Path(local).write_bytes(self.remote[remote])
            dest.write_bytes(b"new local file")

        self.sftp.get.side_effect = receive
        with self.assertRaises(FileExistsError):
            self.job.export(self.sftp, "stage", [{"path": ["track"], "id": "00000001"}])
        self.decide.assert_not_called()
        self.assertEqual(dest.read_bytes(), b"new local file")
        self.assertEqual(list(self.output.iterdir()), [dest])
