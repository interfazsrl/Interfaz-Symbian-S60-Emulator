"""Verify the EStart map passed to Qembian's ROM composer without a VM."""

import os
import sys
import warnings
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from guest.startup_rom import startupRom

TOOLS = Path(__file__).resolve().parents[1] / "vendor/qembian/tools"
with patch.object(sys, "path", [str(TOOLS), *sys.path]):
    import device

E72 = "nokia-e72-rm530"
VARIANT = E72 + "@091.003-ifz-012345abcdef"


class StartupRomTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.side = self.root / "instances/example"
        self.side.mkdir(parents=True)
        self.original = self.root / "original"
        self.original.mkdir()
        self.maps = self.root / "maps"
        self.maps.mkdir()
        self.map = self.maps / "ESTARTCOMP.TXT"
        self.map.write_bytes(b"# Test\nC: 1 ELOCAL FAT\r\nZ: 9 EROFS ROFS\n")
        for name in (
            "hybrid.img",
            "kernel-side.img",
            "core-flat.img",
            "rofs1.img",
            "rofs2.img",
            "rofs3.img",
        ):
            (self.original / name).write_bytes(b"original")
        (self.original / "core.json").write_text('{"files":[]}')
        self.profiles = {
            modelName: device.load(modelName)
            for modelName in (E72, "nokia-e71-rm346", "nokia-n95-rm159")
        }
        self.instance = Mock()
        self.instance.read.return_value = {"_dir": str(self.side), "name": "example"}
        self.instance.device_id.return_value = VARIANT
        self.instance.running.return_value = False
        self.enterContext(patch.dict(sys.modules, instance=self.instance))
        self.enterContext(patch.object(sys, "path", [str(TOOLS / "fw"), str(TOOLS), *sys.path]))
        self.enterContext(patch.object(device, "ROOT", str(self.root)))
        self.enterContext(patch.object(device, "build_dir", return_value=str(self.original)))
        self.enterContext(patch.object(device, "load", side_effect=self.profile))
        self.enterContext(patch.object(device, "firmware_facts", side_effect=self.facts))
        self.run = self.enterContext(patch.object(device, "_run", side_effect=self.compose))
        self.enterContext(warnings.catch_warnings())
        warnings.filterwarnings("ignore", category=ResourceWarning, module=r"device$")

    def profile(self, model):
        base = self.profiles[model.partition("@")[0]]
        return dict(base, _id=model, _dirs=[str(self.maps), *base["_dirs"]])

    def facts(self, folder):
        model = self.instance.device_id.return_value.partition("@")[0]
        return self.profiles[model]["firmware"]["identity"]

    def compose(self, commandArguments, log):
        # Exercise the real device.build argument generation and file resolution.
        self.assertIn("tools/romcompose.py", commandArguments)
        self.assertEqual(
            Path(commandArguments[commandArguments.index("--ours") + 1]),
            self.original / "kernel-side.img",
        )
        dest = Path(commandArguments[commandArguments.index("-o") + 1])
        rom, sourceFile = commandArguments[commandArguments.index("--file") + 1].split("=", 1)
        self.assertEqual(rom, "Sys/Data/ESTARTCOMP.TXT")
        self.assertEqual(Path(sourceFile).parent, dest.parent)
        self.assertTrue(dest.is_relative_to(self.side))
        print("composer diagnostics")
        dest.write_bytes(Path(sourceFile).read_bytes())
        dest.with_suffix(".img.rofs").write_bytes(b"flash")

    def start(self):
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(StringIO()):
            result = startupRom("example", self.instance.device_id.return_value)
        self.assertEqual(output.getvalue(), "")
        return result

    def testComposesOnlyForAffectedModelsAndKeepsSourceBytes(self):
        original = self.map.read_bytes()
        self.enterContext(patch.dict(os.environ, SYBORG_DEVICE="old", SYBORG_BASEPORT="previous"))
        outputs = set()
        for model in (*self.profiles, VARIANT):
            with self.subTest(model=model):
                self.instance.device_id.return_value = model
                result = self.start()
                self.assertIsInstance(result, str)
                self.assertEqual(
                    Path(result).read_bytes(),
                    original.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"),
                )
                self.assertEqual(Path(result + ".rofs").read_bytes(), b"flash")
                self.assertEqual(self.map.read_bytes(), original)
                self.assertEqual((self.original / "hybrid.img").read_bytes(), b"original")
                self.assertEqual(os.environ["SYBORG_DEVICE"], "old")
                self.assertEqual(os.environ["SYBORG_BASEPORT"], "previous")
                outputs.add(result)
        self.assertEqual(len(outputs), 4)

    def testExistingCrlfAndUnaffectedModelsUseDefaultImage(self):
        self.map.write_bytes(b"# Drive map\r\nC: 1 ELOCAL FAT\r\n")
        self.assertIsNone(self.start())
        for model in ("nokia-n95-8gb-rm320", "nokia-5800-rm356", "nokia-n95-rm159other"):
            self.assertIsNone(startupRom("example", model))
        self.run.assert_not_called()
        self.assertEqual(list(self.side.iterdir()), [])

    def testCachedImageIsReusedAndRefreshedAfterChanges(self):
        first = self.start()
        self.assertEqual(self.start(), first)
        self.run.assert_called_once()
        Path(first + ".rofs").write_bytes(b"")
        self.assertEqual(self.start(), first)
        self.assertEqual(Path(first + ".rofs").read_bytes(), b"flash")
        self.map.write_bytes(b"D: 0 ELOCAL FAT\n")
        second = self.start()
        self.assertNotEqual(first, second)
        (self.original / "kernel-side.img").write_bytes(b"rebuilt kernel")
        self.assertNotEqual(second, self.start())
        self.assertEqual(self.run.call_count, 4)

    def testMismatchAndRunningPhoneNeverBuild(self):
        with self.assertRaises(ValueError):
            startupRom("example", E72)
        self.instance.running.return_value = True
        with self.assertRaises(ValueError):
            self.start()
        self.run.assert_not_called()
        self.assertEqual(list(self.side.iterdir()), [])

    def testIncompleteBuildIsNotPublished(self):
        self.run.side_effect = None
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            self.start()
        self.assertEqual(list((self.side / "startup").iterdir()), [])
        self.run.side_effect = self.compose
        self.assertTrue(Path(self.start()).is_file())
