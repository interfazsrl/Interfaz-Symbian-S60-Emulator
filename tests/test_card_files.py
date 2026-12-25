"""Memory card operations with no VM or real phone images."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from studio_files import execute


class CardFiles(unittest.TestCase):
    def setUp(self):
        self.stage = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.drive = "test.img@@32256"

    def testListingUsesBareNamesAndDetailedSizes(self):
        bare = "::/Music/\n::/Studio Test.mp3\n::/Café [1].txt\n::/ZERO.DAT\n"
        details = (
            " Volume in drive : is NGAGE\n Directory for ::/\n\n"
            "MUSIC        <DIR>     2026-12-22   5:16  Music\n"
            "STUDIO~1 MP3    224949 2026-12-22   5:16  Studio Test.mp3\n"
            "CAFE~1   TXT        34 12/22/2026  15:02  Café [1].txt\n"
            "ZERO     DAT         0 2026-12-22   5:16\n"
            "        4 files            224 983 bytes\n"
        )
        with patch("studio_files.subprocess.run") as run:
            run.side_effect = [
                subprocess.CompletedProcess([], 0, text.encode(), b"") for text in (bare, details)
            ]
            items = execute(self.drive, "list", [], [], self.stage)
            self.assertEqual(
                items[0],
                {"name": "Music", "dir": True, "size": None, "modified": "2026-12-22 05:16"},
            )
            self.assertEqual(
                {fileEntry["name"]: fileEntry["modified"] for fileEntry in items[1:]},
                {
                    "Studio Test.mp3": "2026-12-22 05:16",
                    "Café [1].txt": "2026-12-22 15:02",
                    "ZERO.DAT": "2026-12-22 05:16",
                },
            )
            self.assertEqual(
                {fileEntry["name"]: fileEntry["size"] for fileEntry in items[1:]},
                {"Studio Test.mp3": 224949, "Café [1].txt": 34, "ZERO.DAT": 0},
            )
            self.assertEqual(json.loads(json.dumps(items)), items)
            self.assertIn("-b", run.call_args_list[0].args[0])
            self.assertIn("-a", run.call_args_list[0].args[0])
            self.assertIn(self.drive, run.call_args_list[0].args[0])
            self.assertEqual(run.call_args.kwargs["env"]["LC_ALL"], "C.UTF-8")

    def testListingWithoutTransferFolder(self):
        run = self.memoryCard({("Data",): None, ("Data", "game.txt"): b"test"})
        stats = {}
        root = execute(self.drive, "list", [], [], None, stats=stats)
        self.assertEqual(root, [dict(name="Data", dir=True, size=None)])
        self.assertEqual(stats["free"], 1024)
        self.assertEqual(
            execute(self.drive, "list", ["Data"], [], None),
            [dict(name="game.txt", dir=False, size=4)],
        )
        run.assert_not_called()

    def testTransfersStillRequireAStagingFolder(self):
        with patch("studio_files._run") as run:
            for operation in ("upload", "download", "export"):
                with (
                    self.subTest(operation=operation),
                    self.assertRaisesRegex(ValueError, "staging folder"),
                ):
                    record = dict(path=["game.txt"])
                    if operation != "export":
                        record["id"] = "00000000"
                    execute(self.drive, operation, [], [record], None, stats={})
            run.assert_not_called()

    def testListingEmptyFolderExcludesDots(self):
        with patch(
            "studio_files._run",
            side_effect=[
                "::/Sub/\n",
                "SUB          <DIR>  2026-01-01   1:00\n",
                "::/Sub/.\n::/Sub/..\n",
                ".           <DIR>  2026-01-01   1:00\n..          <DIR>  2026-01-01   1:00\n",
            ],
        ):
            self.assertEqual(execute(self.drive, "list", ["Sub"], [], self.stage), [])

    def testExportPreservesDatesAndOmitsInvalidTimestamps(self):
        with patch(
            "studio_files._run",
            side_effect=[
                "::/Sub/\n::/Unset/\n",
                "SUB       <DIR>  22.12.2026  5:18p\nUNSET      <DIR>  1980-00-00   0:00\n",
                "",
                "",
                "",
                "",
            ],
        ):
            stats = {}
            records = [{"path": ["Sub"]}, {"path": ["Unset"]}]
            execute(self.drive, "export", [], records, self.stage, stats=stats)
            self.assertEqual(
                stats["manifest"],
                [{"path": ["Sub"], "modified": "2026-12-22 17:18"}, {"path": ["Unset"]}],
            )

    def testEmptyFoldersNestedUploadAndDownload(self):
        files = {"::/": None}

        def tool(drive, command, *args):
            self.assertEqual(drive, self.drive)
            dest = args[-1].replace("[[]", "[")
            if command == "mdir":
                self.assertTrue(dest.endswith("/"))
            if command in ("mmd", "mcopy") and dest.startswith("::/Folder [1]/"):
                self.assertTrue(args[-1].startswith("::/Folder [[]1]/"))
            if command == "mdir":
                prefix = dest.rstrip("/") + "/"
                rows = []
                for name, value in files.items():
                    if (
                        name.startswith(prefix)
                        and name != prefix
                        and "/" not in name[len(prefix) :]
                    ):
                        if "-b" in args:
                            if value is None:
                                rows.append(name + "/")
                            else:
                                rows.append(name + "")
                        else:
                            if value is None:
                                size = "<DIR>"
                            else:
                                size = str(len(value))
                            rows.append(f"ENTRY{len(rows)}     {size} 2026-12-22   5:16")
                return "\n".join(rows)
            if command == "mmd":
                self.assertNotIn(dest, files)
                files[dest] = None
            elif command == "mcopy" and dest.startswith("::/"):
                self.assertNotIn(dest, files)
                self.assertEqual(args[:3], ("-m", "-D", "s"))
                files[dest] = Path(args[-2]).read_bytes()
            elif command == "mcopy":
                self.assertEqual(args[0], "-m")
                Path(dest).write_bytes(files[args[1].replace("[[]", "[")])
            else:
                self.fail(command)

        records = [
            {"path": ["Résumé", "Data [1].dat"], "id": "00000001"},
            {"path": ["Résumé", "Empty"]},
            {"path": ["Résumé"]},
            {"path": ["Zero.txt"], "id": "00000002"},
        ]
        (self.stage / "00000001").write_bytes(b"\0\xffdata")
        (self.stage / "00000002").touch()
        with patch("studio_files._run", side_effect=tool):
            execute(self.drive, "mkdir", [], [{"path": ["Folder [1]"]}], self.stage)
            execute(self.drive, "mkdir", [], [{"path": ["Folder [1]", "Sub"]}], self.stage)
            with self.assertRaises(FileExistsError):
                execute(self.drive, "mkdir", [], [{"path": ["Folder [1]", "Sub"]}], self.stage)
            saved = execute(self.drive, "upload", ["Folder [1]"], records, self.stage)
            self.assertEqual(
                [fileEntry["name"] for fileEntry in saved], ["Résumé", "Sub", "Zero.txt"]
            )
            self.assertIn("::/Folder [1]/Résumé/Empty", files)
            out = self.stage / "download"
            self.assertEqual(
                execute(self.drive, "download", ["Folder [1]"], [records[0], records[3]], out),
                saved,
            )
            self.assertEqual((out / "00000001").read_bytes(), b"\0\xffdata")
            self.assertEqual((out / "00000002").stat().st_size, 0)
            with self.assertRaises(FileExistsError):
                execute(self.drive, "download", ["Folder [1]"], [records[0]], out)

    def testNameOrShortAliasConflictPreventsTheEntireBatch(self):
        (self.stage / "00000001").touch()
        for name in ("studio test.MP3", "STUDIO~1.MP3"):
            with patch(
                "studio_files._run",
                side_effect=[
                    "::/Studio Test.mp3\n",
                    "STUDIO~1 MP3   224949 2026-12-22   5:16  Studio Test.mp3\n",
                ],
            ) as run:
                with self.assertRaises(FileExistsError):
                    execute(
                        self.drive,
                        "upload",
                        [],
                        [{"path": ["New"]}, {"path": [name], "id": "00000001"}],
                        self.stage,
                    )
                self.assertEqual(run.call_count, 2)

    def testRejectsBadNamesAndTokensBeforeRunningTools(self):
        with patch("studio_files._run") as run:
            for name in [
                ".",
                "..",
                "",
                "../bad",
                "C:x",
                r"a\b",
                "x*",
                "?",
                "end.",
                "\n",
                "a" * 256,
            ]:
                with self.assertRaises(ValueError):
                    execute(self.drive, "mkdir", [], [{"path": [name]}], self.stage)
                with self.assertRaises(ValueError):
                    execute(self.drive, "list", [name], [], self.stage)
            for token in ["../stage", "1234567", "0000000x", "", 1, None]:
                with self.assertRaises(ValueError):
                    execute(self.drive, "download", [], [{"path": ["a"], "id": token}], self.stage)
            run.assert_not_called()

    def testToolErrorIsNotAnEmptyDirectory(self):
        with patch(
            "studio_files.subprocess.run",
            return_value=subprocess.CompletedProcess([], 1, b"", b"Bad FAT"),
        ):
            with self.assertRaisesRegex(OSError, "Bad FAT"):
                execute(self.drive, "list", [], [], self.stage)

    def memoryCard(self, files, free=1024):
        """A FAT tree keyed by tuples, where a directory has the value None."""

        def listing(drive, folder):
            entries = {}
            for path, data in files.items():
                if path[:-1] == folder:
                    if data is None:
                        fileSize = None
                    else:
                        fileSize = len(data)
                    entries[path[-1].casefold()] = dict(
                        name=path[-1], dir=data is None, size=fileSize
                    )
            return entries, set(), free

        def remote(name):
            self.assertTrue(name.startswith("::/"))
            return tuple(name[3:].replace("[[]", "[").split("/"))

        def copy(drive, command, *args):
            if command == "mmd":
                path = remote(args[-1])
                self.assertNotIn(path, files)
                files[path] = None
                return
            self.assertEqual(command, "mcopy")
            self.assertEqual(args[0], "-m")
            args = args[1:]
            if args[0].startswith("::/"):
                Path(args[1]).write_bytes(files[remote(args[0])])
                return
            path = remote(args[-1])
            if path in files:
                self.assertIsNotNone(files[path])
                self.assertEqual(args[:-2], ("-o",))
            else:
                self.assertEqual(args[:-2], ("-D", "s"))
            files[path] = Path(args[-2]).read_bytes()

        self.enterContext(patch("studio_files._listing", side_effect=listing))
        return self.enterContext(patch("studio_files._run", side_effect=copy))

    def upload(self, number, path, data):
        token = f"{number:08d}"
        (self.stage / token).write_bytes(data)
        return {"path": path, "id": token}

    def testAskReportsEveryDuplicateBeforeWritingThenReplacesOnlyFiles(self):
        files = {
            ("Root",): None,
            ("Root", "Sub"): None,
            ("Root", "Sub", "One"): b"old one",
            ("Root", "2.dat"): b"old two",
            ("Root", "Other"): b"keep",
        }
        run = self.memoryCard(files, free=1)
        records = [
            self.upload(1, ["New", "File"], b"new"),
            {"path": ["Sub"]},
            self.upload(2, ["Sub", "one"], b"1"),
            self.upload(3, ["2.dat"], b"2"),
        ]
        stats = {}
        items = execute(
            self.drive, "upload", ["Root"], records, self.stage, stats=stats, conflict="ask"
        )
        self.assertEqual([listedItem["name"] for listedItem in items], ["Sub", "2.dat", "Other"])
        self.assertEqual(stats["conflicts"], [["Sub", "one"], ["2.dat"]])
        self.assertEqual(stats["free"], 1)
        run.assert_not_called()
        execute(
            self.drive, "upload", ["Root"], records, self.stage, stats=stats, conflict="replace"
        )
        self.assertEqual(stats, dict(free=1, skipped=0, replaced=2, uploaded=1, conflicts=[]))
        self.assertEqual(files["Root", "Sub", "One"], b"1")
        self.assertEqual(files["Root", "2.dat"], b"2")
        self.assertEqual(files["Root", "New", "File"], b"new")
        self.assertEqual(files["Root", "Other"], b"keep")

    def testAskWithoutConflictsMergesExistingDirectoriesAndSkipKeepsFiles(self):
        files = {("Music",): None}
        self.memoryCard(files, free=3)
        records = [{"path": ["Music"]}, self.upload(1, ["Music", "Track"], b"old")]
        stats = {}
        execute(self.drive, "upload", [], records, self.stage, stats=stats, conflict="ask")
        self.assertEqual(stats, dict(free=3, skipped=0, replaced=0, uploaded=1, conflicts=[]))
        records = [
            self.upload(2, ["Music", "Track"], b"much larger"),
            self.upload(3, ["Music", "New"], b"new"),
        ]
        execute(self.drive, "upload", [], records, self.stage, stats=stats, conflict="skip")
        self.assertEqual(stats, dict(free=3, skipped=1, replaced=0, uploaded=1, conflicts=[]))
        self.assertEqual(files["Music", "Track"], b"old")
        self.assertEqual(files["Music", "New"], b"new")

    def testTypeMismatchesNeverOverwriteAndSkipWholeBlockedSubtree(self):
        files = {("Folder",): None, ("Folder", "Old"): b"keep", ("File",): b"keep"}
        run = self.memoryCard(files)
        records = [
            self.upload(1, ["New"], b"good"),
            self.upload(2, ["Folder"], b"blocked"),
            self.upload(3, ["File", "Sub", "Child"], b"blocked"),
        ]
        stats = {}
        execute(self.drive, "upload", [], records, self.stage, stats=stats, conflict="ask")
        self.assertEqual(stats["conflicts"], [["Folder"], ["File"]])
        with self.assertRaises(FileExistsError):
            execute(self.drive, "upload", [], records, self.stage, conflict="replace")
        run.assert_not_called()
        execute(self.drive, "upload", [], records, self.stage, stats=stats, conflict="skip")
        self.assertEqual(stats["skipped"], 2)
        self.assertEqual(stats["uploaded"], 1)
        self.assertEqual(
            files,
            {("Folder",): None, ("Folder", "Old"): b"keep", ("File",): b"keep", ("New",): b"good"},
        )

    def testExportFilesAndNestedFoldersRelativeToCurrentDirectory(self):
        files = {
            ("Root",): None,
            ("Root", "Résumé"): None,
            ("Root", "Résumé", "Empty"): None,
            ("Root", "Résumé", "Sub"): None,
            ("Root", "Résumé", "Sub", "A [1]"): b"\xff\0",
            ("Root", "Other"): b"ignore",
            ("Root", "Second"): b"",
        }
        self.memoryCard(files)
        records = [{"path": ["Résumé"]}, {"path": ["Second"]}]
        stats = {}
        out = self.stage / "download"
        items = execute(self.drive, "export", ["Root"], records, out, stats=stats)
        self.assertEqual(len(items), 3)
        self.assertEqual(
            stats["manifest"],
            [
                {"path": ["Résumé"]},
                {"path": ["Résumé", "Empty"]},
                {"path": ["Résumé", "Sub"]},
                {"path": ["Résumé", "Sub", "A [1]"], "id": "00000001"},
                {"path": ["Second"], "id": "00000002"},
            ],
        )
        self.assertEqual((out / "00000001").read_bytes(), b"\xff\0")
        self.assertEqual((out / "00000002").read_bytes(), b"")
        self.assertEqual(len(list(out.iterdir())), 2)
        with self.assertRaises(FileExistsError):
            execute(self.drive, "export", ["Root"], records, out, stats={})

    def testExportRejectsNonTopLevelDuplicateAndMissingSelections(self):
        run = self.memoryCard({("Sub",): None})
        for records in [
            [{"path": ["Sub", "file"]}],
            [{"path": ["Sub"]}, {"path": ["SUB"]}],
            [{"path": ["Sub"], "id": "00000002"}],
            [{"path": [".."]}],
        ]:
            with self.assertRaises(ValueError):
                execute(self.drive, "export", [], records, self.stage, stats={})
        with self.assertRaises(FileNotFoundError):
            execute(self.drive, "export", [], [{"path": ["missing"]}], self.stage, stats={})
        run.assert_not_called()

    @unittest.skipUnless(
        all(shutil.which(listedItem) for listedItem in ("mformat", "mcopy", "mmd", "mdir")),
        "requires local mtools",
    )
    def testRealMtoolsRoundTrip(self):
        drive = self.stage / "blank.img"
        with drive.open("wb") as stream:
            stream.truncate(16 << 20)
        subprocess.run(["mformat", "-i", drive, "::"], check=True)
        (self.stage / "00000001").write_bytes(b"\0\xffxyz")
        modified = datetime(2023, 5, 6, 14, 22, 38).timestamp()
        os.utime(self.stage / "00000001", (modified, modified))
        record = {"path": ["Pictures [1]", "Résumé [1].dat"], "id": "00000001"}
        execute(drive, "upload", [], [record], self.stage)
        self.assertEqual(
            execute(drive, "list", ["Pictures [1]"], [], self.stage),
            [{"name": "Résumé [1].dat", "size": 5, "dir": False, "modified": "2023-05-06 14:22"}],
        )
        out = self.stage / "out"
        execute(drive, "download", [], [record], out)
        self.assertEqual((out / "00000001").read_bytes(), b"\0\xffxyz")
        self.assertEqual((out / "00000001").stat().st_mtime, modified)
        stats = {}
        records = [self.upload(2, record["path"], b"replaced"), {"path": ["Pictures [1]", "Empty"]}]
        execute(drive, "upload", [], records, self.stage, stats=stats, conflict="ask")
        self.assertEqual(stats["conflicts"], [record["path"]])
        execute(drive, "upload", [], records, self.stage, stats=stats, conflict="replace")
        self.assertEqual(stats["replaced"], 1)
        target = self.stage / "export"
        execute(drive, "export", [], [{"path": ["Pictures [1]"]}], target, stats=stats)
        self.assertIn(
            ["Pictures [1]", "Empty"],
            [manifestEntry["path"] for manifestEntry in stats["manifest"]],
        )
        self.assertEqual((target / "00000001").read_bytes(), b"replaced")
