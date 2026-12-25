"""Exercise real hard-link switches in temporary Qembian profiles without a VM or mtools."""

import os
import subprocess
import sys
import warnings
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

import studio_storage as storage
from studio.devices import ROOT

with patch.object(sys, "path", [str(ROOT / "vendor/qembian/tools"), *sys.path]):
    import device
    import instance


MODEL = "nokia-n95-8gb-rm320"
MIB = 1024 * 1024
INTERNAL_DRIVE_IMAGE, SECONDARY_DRIVE_IMAGE = "nvmemory.img", "nvmemory2.img"


def createDefaultCardImage(image, megabytes):
    return image.touch()


class TestVolumes(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ, QEMBIAN_HOME=str(self.home), SYBORG_INSTANCE="", SYBORG_DEVICE=""
            )
        )
        self.enterContext(warnings.catch_warnings())
        warnings.filterwarnings("ignore", category=ResourceWarning, module="instance")
        self.running = self.enterContext(patch.object(instance, "running", return_value=False))
        self.run = self.enterContext(patch.object(storage.subprocess, "run"))
        self.side = self.profile("phone1")
        self.drives = self.side / "drives"
        self.internal, self.external = (
            self.drives / INTERNAL_DRIVE_IMAGE,
            self.drives / SECONDARY_DRIVE_IMAGE,
        )
        self.library = self.drives / ".volumes"

    def profile(self, name):
        inst = instance.new(name, MODEL, primary=False)
        instance.write(inst)
        side = Path(inst["_dir"])
        self.assertTrue(side.resolve().is_relative_to(self.home.resolve()))
        (side / "drives").mkdir(exist_ok=True)
        return side

    def select(self, internal=0, external=0, **kwargs):
        return storage.selectVolumes(self.side, MODEL, internal, external, **kwargs)

    @staticmethod
    def mark(path, content):
        with path.open("r+b") as out:
            out.write(content)

    def assertMark(self, path, content):
        with path.open("rb") as sourceFile:
            self.assertEqual(sourceFile.read(len(content)), content)

    def testDefaultDoesNothingAndCustomCapacitiesRoundTrip(self):
        self.internal.write_bytes(b"original phone data")
        self.external.write_bytes(b"original card data")
        self.assertFalse(self.select())
        self.assertFalse(self.library.exists())
        self.assertTrue(self.select(32, 33))
        self.assertEqual(self.internal.stat().st_size, 32 * MIB)
        self.assertEqual(self.external.stat().st_size, 33 * MIB)
        self.assertTrue(self.internal.samefile(self.library / INTERNAL_DRIVE_IMAGE / "32MB"))
        self.mark(self.internal, b"phone A")
        self.mark(self.external, b"card A")
        self.assertFalse(self.select(32, 33))
        self.assertTrue(self.select(34, 33))
        self.mark(self.internal, b"phone B")
        self.assertMark(self.external, b"card A")
        self.assertFalse(self.select())
        self.assertEqual(self.internal.read_bytes(), b"original phone data")
        self.assertEqual(self.external.read_bytes(), b"original card data")
        self.assertFalse(self.select(32, 33))
        self.assertMark(self.internal, b"phone A")
        self.assertMark(self.external, b"card A")
        self.assertFalse(self.select(34))
        self.assertMark(self.internal, b"phone B")
        self.assertEqual(self.external.read_bytes(), b"original card data")
        self.assertEqual(self.run.call_count, 6)

    def testOriginalImageLengthControlsDefaultAndMatchingCustomSize(self):
        self.external.touch()
        with self.internal.open("wb") as out:
            out.truncate(36 * MIB)
        self.mark(self.internal, b"original")
        self.assertEqual(storage.defaults(self.side, 0, 0), [36, 0])
        self.assertFalse(self.select(36))
        self.run.assert_not_called()
        self.assertTrue(self.select(32))
        self.assertEqual(storage.defaults(self.side, 32, 0), [36, 0])
        self.assertFalse(self.select(36))
        self.assertMark(self.internal, b"original")

    def testCustomBeforeFirstBootLeavesDefaultInitializationToQembian(self):
        self.external.touch()
        self.assertTrue(self.select(32))
        self.mark(self.internal, b"early custom")
        self.assertEqual(storage.defaults(self.side, 32, 0), [0, 0])
        self.assertFalse(self.select())
        self.assertFalse(self.internal.exists())
        self.assertMark(self.library / INTERNAL_DRIVE_IMAGE / "32MB", b"early custom")
        self.internal.write_bytes(b"initialized by firmware")
        self.assertFalse(self.select(32))
        self.assertMark(self.internal, b"early custom")
        self.select()
        self.assertEqual(self.internal.read_bytes(), b"initialized by firmware")

    def testSelectingTheProfileSizeInitiallyDoesNotFormatOverTheUda(self):
        with patch.object(device, "uda_image", return_value="uda-e.img") as uda:
            self.assertFalse(self.select(64, 1024))
            self.assertFalse(self.select())
            self.assertEqual(uda.call_args.args[1], "E")
        self.assertFalse(self.internal.exists())
        self.assertFalse(self.external.exists())
        self.run.assert_not_called()

    def testNewCardPreformattedOnceForDefaultAndMatchingCustomCapacity(self):
        for index, first in enumerate((0, 1024)):
            with self.subTest(first=first):
                side = self.profile("fresh" + str(index))
                card = side / "drives" / SECONDARY_DRIVE_IMAGE

                def createPreformattedImage(image, megabytes):
                    return image.touch()

                with patch.object(storage, "_format", side_effect=createPreformattedImage) as fmt:
                    self.assertFalse(storage.selectVolumes(side, MODEL, 0, first))
                    self.assertEqual(fmt.call_args.args[1], 1024)
                    self.assertTrue(
                        card.samefile(
                            side / "drives" / ".volumes" / SECONDARY_DRIVE_IMAGE / "default"
                        )
                    )
                    self.assertFalse((side / "drives" / INTERNAL_DRIVE_IMAGE).exists())
                    self.mark(card, b"first")
                    self.assertFalse(storage.selectVolumes(side, MODEL, 0, 0))
                    self.assertMark(card, b"first")
                    self.assertEqual(fmt.call_count, 1)

    def testCardDefaultAndCustomKeepSeparateDataAcrossFirstBoot(self):
        with patch.object(device, "drive_sizes", return_value={"nvmem2": "32M"}):
            self.select(external=33)
            self.mark(self.external, b"custom")
            self.select()
            self.mark(self.external, b"default")
            self.assertEqual(storage.defaults(self.side, 0, 0), [0, 32])
            self.select(external=33)
            self.assertMark(self.external, b"custom")
            self.select(external=32, externalOnly=True)
            self.assertMark(self.external, b"default")
            self.assertTrue(
                self.external.samefile(self.library / SECONDARY_DRIVE_IMAGE / "default")
            )
            self.assertFalse((self.library / SECONDARY_DRIVE_IMAGE / "32MB").exists())
            self.assertEqual(self.run.call_count, 4)

    def testFailedFirstDefaultCardFormatKeepsActiveCustomCard(self):
        self.select(external=33)
        self.mark(self.external, b"custom")
        with patch.object(storage, "_format", side_effect=OSError("format failed")):
            with self.assertRaisesRegex(OSError, "format failed"):
                self.select()
        self.assertMark(self.external, b"custom")
        self.assertTrue(self.external.samefile(self.library / SECONDARY_DRIVE_IMAGE / "33MB"))
        self.assertFalse((self.library / SECONDARY_DRIVE_IMAGE / "default").exists())

    def testDefaultCardCreatedDuringFormatIsNeverOverwritten(self):
        def publishElsewhere(image, megabytes):
            image.write_bytes(b"new")
            self.external.write_bytes(b"concurrent")

        with patch.object(storage, "_format", side_effect=publishElsewhere):
            with self.assertRaises(FileExistsError):
                self.select()
        self.assertFalse((self.library / SECONDARY_DRIVE_IMAGE / "default").exists())
        self.assertFalse(self.select())
        self.assertEqual(self.external.read_bytes(), b"concurrent")

    def testZeroStorageOverridesRestoreBothDrivesAfterAPartialSwitch(self):
        self.internal.write_bytes(b"old phone")
        self.external.write_bytes(b"old card")
        originalReplace = os.replace

        def interruptCard(source, target):
            if Path(target) == self.external:
                raise OSError("card interrupted")
            originalReplace(source, target)

        with patch.object(storage.os, "replace", side_effect=interruptCard):
            with self.assertRaisesRegex(OSError, "card interrupted"):
                self.select(32, 33)
        self.assertEqual(self.external.read_bytes(), b"old card")
        self.select()
        self.assertEqual(self.internal.read_bytes(), b"old phone")
        self.assertEqual(self.external.read_bytes(), b"old card")

    def testExternalOnlyTransferLeavesPhoneDriveUntouched(self):
        self.internal.write_bytes(b"phone")
        self.external.write_bytes(b"card")
        self.assertFalse(self.select(128, 32, externalOnly=True))
        self.assertFalse((self.library / INTERNAL_DRIVE_IMAGE).exists())
        self.assertEqual(self.internal.read_bytes(), b"phone")
        self.assertTrue(self.external.samefile(self.library / SECONDARY_DRIVE_IMAGE / "32MB"))
        self.assertFalse(self.select(externalOnly=True))
        self.assertEqual(self.external.read_bytes(), b"card")

    def testFailedFormatOrFilesystemCheckKeepsOriginal(self):
        for failAt in (0, 1):
            with self.subTest(fail_at=failAt):
                self.internal.write_bytes(b"original")
                self.run.side_effect = [None] * failAt + [
                    subprocess.CalledProcessError(1, "mtools")
                ]
                with self.assertRaises(subprocess.CalledProcessError):
                    self.select(32)
                self.assertEqual(self.internal.read_bytes(), b"original")
                self.assertFalse((self.library / INTERNAL_DRIVE_IMAGE / "32MB").exists())
                self.assertEqual(set(self.drives.iterdir()), {self.internal, self.library})
        self.run.side_effect = None
        self.external.touch()
        self.assertTrue(self.select(32))

    def testInterruptedReplaceCanRetryWithoutLosingEitherImage(self):
        self.internal.write_bytes(b"original")
        with patch.object(storage.os, "replace", side_effect=OSError("interrupted")):
            with self.assertRaisesRegex(OSError, "interrupted"):
                self.select(32)
        self.assertEqual(self.internal.read_bytes(), b"original")
        self.assertEqual(set(self.drives.iterdir()), {self.internal, self.library})
        self.external.touch()
        self.select(32)
        self.mark(self.internal, b"new")
        with patch.object(storage.os, "replace", side_effect=OSError("interrupted")):
            with self.assertRaisesRegex(OSError, "interrupted"):
                self.select()
        self.assertMark(self.internal, b"new")
        self.select()
        self.assertEqual(self.internal.read_bytes(), b"original")
        self.select(32)
        self.assertMark(self.internal, b"new")

    def testUnexpectedReplacementIsNeitherErasedNorMistakenForDefault(self):
        self.external.touch()
        self.internal.write_bytes(b"original")
        self.select(32)
        self.mark(self.internal, b"custom")
        unexpected = self.drives / "other.img"
        unexpected.write_bytes(b"unknown")
        os.replace(unexpected, self.internal)
        with self.assertRaises(ValueError):
            self.select()
        self.assertEqual(self.internal.read_bytes(), b"unknown")
        self.assertEqual(
            (self.library / INTERNAL_DRIVE_IMAGE / "default").read_bytes(), b"original"
        )
        self.assertMark(self.library / INTERNAL_DRIVE_IMAGE / "32MB", b"custom")

    def testIncompleteCustomImageIsRejectedWithoutReformatting(self):
        self.external.touch()
        self.internal.write_bytes(b"original")
        self.select(32)
        self.select()
        saved = self.library / INTERNAL_DRIVE_IMAGE / "32MB"
        saved.write_bytes(b"incomplete")
        self.run.reset_mock()
        with self.assertRaises(ValueError):
            self.select(32)
        self.assertEqual(saved.read_bytes(), b"incomplete")
        self.assertEqual(self.internal.read_bytes(), b"original")
        self.run.assert_not_called()

    def testTruncatedActiveCustomImageIsAlsoRejected(self):
        self.external.touch()
        self.internal.write_bytes(b"original")
        self.select(32)
        self.internal.write_bytes(b"incomplete")
        with self.assertRaises(ValueError):
            self.select(32)
        self.assertEqual(self.internal.read_bytes(), b"incomplete")
        self.assertEqual(
            (self.library / INTERNAL_DRIVE_IMAGE / "default").read_bytes(), b"original"
        )

    def testSeparateInstancesKeepDifferentFilesAtTheSameCapacity(self):
        other = self.profile("phone2")
        self.external.touch()
        (other / "drives" / SECONDARY_DRIVE_IMAGE).touch()
        self.select(32)
        self.mark(self.internal, b"first")
        storage.selectVolumes(other, MODEL, 32, 0)
        self.mark(other / "drives" / INTERNAL_DRIVE_IMAGE, b"second")
        self.assertFalse(self.internal.samefile(other / "drives" / INTERNAL_DRIVE_IMAGE))
        self.assertMark(self.internal, b"first")

    def testWrongProfileLocationOrRunningPhoneDoesNotChangeDrives(self):
        self.internal.write_bytes(b"unchanged")
        with self.assertRaises(ValueError):
            storage.selectVolumes(self.side, "nokia-e71-rm346", 32, 0)
        with self.assertRaises(ValueError):
            storage.selectVolumes(self.home / "elsewhere" / self.side.name, MODEL, 32, 0)
        self.running.return_value = True
        with self.assertRaises(ValueError):
            self.select(32)
        self.assertFalse(self.library.exists())
        self.assertEqual(self.internal.read_bytes(), b"unchanged")
        self.run.assert_not_called()

    def testRangeValidationHappensBeforeWrites(self):
        for bad in (True, False, None, "64", 32.0, -1, 1, 31, 4097, 2**65):
            for args in ((bad, 0), (32, bad)):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    self.select(*args)
        with self.assertRaises(ValueError):
            self.select(2049, 0)
        self.assertFalse(self.library.exists())
        self.run.assert_not_called()
        with patch.object(storage, "_select", return_value=False) as switch:
            self.select(2048, 4096)
            self.assertEqual(
                [switchCall.args[2:] for switchCall in switch.call_args_list],
                [(2048, 64), (4096, 1024)],
            )

    def testDeviceMarkerProtectsExternalOnlyTransfersToo(self):
        self.external.write_bytes(b"card")
        marker = self.side / "device"
        marker.write_text(MODEL + "@other-firmware\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.select(0, 32, externalOnly=True)
        self.assertEqual(self.external.read_bytes(), b"card")
        self.assertFalse(self.library.exists())
        marker.write_text(MODEL + "\n", encoding="utf-8")
        self.select(0, 32, externalOnly=True)
        self.assertTrue(self.external.samefile(self.library / SECONDARY_DRIVE_IMAGE / "32MB"))

    def testDriveMissingFromProfile(self):
        self.internal.write_bytes(b"unchanged")
        with patch.object(device, "drive_sizes", return_value={"nvmem": "64M"}):
            self.assertFalse(self.select())
            with self.assertRaises(ValueError):
                self.select(32, 32)
        self.run.assert_not_called()
        self.assertFalse(self.library.exists())
        self.assertEqual(self.internal.read_bytes(), b"unchanged")

    def testSavedPathMustBeARegularFile(self):
        self.internal.write_bytes(b"original")
        (self.library / INTERNAL_DRIVE_IMAGE / "32MB").mkdir(parents=True)
        with self.assertRaises(ValueError):
            self.select(32)
        self.assertEqual(self.internal.read_bytes(), b"original")
        self.run.assert_not_called()

    @patch.object(storage, "_format", side_effect=createDefaultCardImage)
    def testLargeDefaultCardIsFormattedOnceEvenOnFirstBoot(self, formatter):
        self.drives.rmdir()
        with patch.object(device, "drive_sizes", return_value={"nvmem": "64M", "nvmem2": "8G"}):
            self.assertFalse(self.select())
            self.assertFalse(self.internal.exists())
            self.assertEqual(formatter.call_args.args[1], 8192)
            self.mark(self.external, b"saved")
            self.select()
            self.assertEqual(formatter.call_count, 1)
            self.select(external=64)
            self.assertEqual(formatter.call_args.args[1], 64)
            self.select()
            self.assertMark(self.external, b"saved")
            self.assertEqual(formatter.call_count, 2)

    def testPreformatPreservesFactoryCardAndNeverPublishesPartialImage(self):
        with patch.object(device, "drive_sizes", return_value={"nvmem2": "8G"}):
            with patch.object(device, "uda_image", return_value="uda-e.img"):
                self.select()
                self.assertFalse(self.external.exists())
                self.run.assert_not_called()
            with (
                patch.object(
                    storage, "_format", side_effect=subprocess.CalledProcessError(1, "mformat")
                ),
                self.assertRaises(subprocess.CalledProcessError),
            ):
                self.select()
            self.assertFalse(self.external.exists())
            self.external.write_bytes(b"existing card")
            self.select()
            self.assertEqual(self.external.read_bytes(), b"existing card")

    def testFormatUsesFat32ForLargeImagesAndChecksTheFileSystem(self):
        for megabytes in (32, 511, 512, 4096, 8192):
            image = MagicMock()
            self.run.reset_mock()
            storage._format(image, megabytes)
            image.open.assert_called_once_with("xb")
            image.open.return_value.__enter__.return_value.truncate.assert_called_once_with(
                megabytes * MIB
            )
            first, second = self.run.call_args_list
            self.assertEqual(first.args[0][:3], ["mformat", "-i", image])
            self.assertEqual("-F" in first.args[0], megabytes >= 512)
            self.assertEqual(second.args[0], ["mdir", "-i", image, "::/"])
            self.assertTrue(first.kwargs["check"] and second.kwargs["check"])

    def testSymlinksAreRejectedAtEachDrivePath(self):
        for index, name in enumerate(
            (
                "",
                INTERNAL_DRIVE_IMAGE,
                ".volumes",
                ".volumes/" + INTERNAL_DRIVE_IMAGE,
                ".volumes/" + INTERNAL_DRIVE_IMAGE + "/32MB",
                ".volumes/" + INTERNAL_DRIVE_IMAGE + "/default",
            )
        ):
            with self.subTest(name=name):
                self.run.reset_mock()
                side = self.profile("links" + str(index))
                folder = side / "drives"
                link = folder / name
                directory = name in ("", ".volumes", ".volumes/" + INTERNAL_DRIVE_IMAGE)
                if link == folder:
                    folder.rmdir()
                link.parent.mkdir(parents=True, exist_ok=True)
                outside = self.home / ("outside" + str(index))
                if directory:
                    outside.mkdir()
                else:
                    outside.write_bytes(b"unrelated")
                try:
                    link.symlink_to(outside, target_is_directory=directory)
                except OSError as errorDetails:
                    if getattr(errorDetails, "winerror", None) != 1314:
                        raise
                    # Most Windows accounts cannot create links. Exercise the
                    # same detection branch without elevating the test process.
                    original = Path.is_symlink

                    def isSimulatedSymlink(path, key=link, check=original):
                        return path == key or check(path)

                    self.enterContext(
                        patch.object(
                            Path,
                            "is_symlink",
                            isSimulatedSymlink,
                        )
                    )
                with self.assertRaises(ValueError):
                    if name.endswith("/default"):
                        storage.selectVolumes(side, MODEL, 0, 0)
                    else:
                        storage.selectVolumes(side, MODEL, 32, 0)
                if directory:
                    self.assertFalse(list(outside.iterdir()))
                else:
                    self.assertEqual(outside.read_bytes(), b"unrelated")
                self.run.assert_not_called()
