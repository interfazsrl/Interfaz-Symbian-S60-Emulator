"""NHL-8 and NHL-2NA profile selection without a VM or personal firmware."""

from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio.devices import PHONES
from studio.keymap import qcode
from studio.memory import storageLayout
from studio.variants import firmwareVersion, identify, prepare, roles, route, variantId
from studio_card import cardOptions
from studio_memory import configure
from studio_variants_legacy import buildLegacy, legacyOptions

N3650, N7650 = (
    next(candidatePhone for candidatePhone in PHONES if candidatePhone.title == title)
    for title in ("3650", "7650")
)


class ClassicImport(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(chdir(self.root))
        self.enterContext(patch("studio.devices.DATA", self.root))
        self.inbox = self.root / "incoming"
        self.inbox.mkdir()

    def files(self, *names):
        paths = []
        for name in names:
            path = self.inbox / name
            path.write_bytes(b"fixture")
            paths.append(path)
        return paths

    def testExactProfilesAndLinuxCase(self):
        cases = (
            (N3650, "nokia3650", "4.17", "snhl8", "nhl8", ("NHL83041.7C1", "NHL83041.726")),
            (N7650, "nokia7650", "5.06", "snhl2na", "nhl2", ("NHL23250.6C1", "NHL23250.677")),
        )
        for phone, machine, version, name, folder, files in cases:
            with self.subTest(model=phone.code):
                self.assertEqual(route(phone, version, ""), (machine, name))
                self.assertEqual(roles(phone), [("core", False), ("ppm", False)])
                self.assertEqual(phone.version, version)
                paths = self.files(*(fileName.lower() for fileName in files))
                self.assertEqual(phone.match(reversed(paths)), list(zip(paths, files)))
                self.assertEqual(firmwareVersion(phone, {"ppm": paths[1]}), version)
                self.files(*files)
                with patch("studio_variants_legacy._extract") as extract:
                    buildLegacy(machine, name, self.inbox, files, None)
                    stage = extract.call_args.args[0]
                    self.assertEqual(stage.parent.parent, self.root / "eka1")
                    self.assertFalse(stage.parent.exists())
                    self.assertTrue((self.root / "eka1" / folder).is_dir())
                    extract.assert_called_once_with(
                        stage, machine, [self.inbox / fileName for fileName in files], None, True
                    )
                self.assertEqual(legacyOptions(machine, name), [])

    def testPhoenixLanguagesPreserveTheSelectedNamesAndUseDistinctDrives(self):
        for phone, pack in (
            (N3650, "Nhl83041.702"),
            (N3650, "NHL83041.728"),
            (N7650, "NHL23250.601"),
        ):
            with self.subTest(ppm=pack):
                files = self.files(phone.legacy[0], pack)
                pairs = phone.match(files)
                self.assertEqual(pairs[-1][1], pack)
                self.assertEqual(firmwareVersion(phone, {"ppm": files[-1]}), phone.version)
                tag = variantId(phone, phone.version, pairs)
                model, name = route(phone, phone.version, tag)
                self.assertEqual(name, phone.profileId + "v" + tag)

                def extract(stage, modelName, paths, run, stock):
                    self.assertFalse(stock)
                    self.assertEqual(paths, files)
                    (stage / "output/rom").mkdir(parents=True)
                    (stage / "output/rom/ROM.bin").write_bytes(b"test")
                    (stage / "extracted" / pack).mkdir(parents=True)
                    (stage / "extracted" / pack / "segment_01_00700000.bin").write_bytes(
                        b"language"
                    )

                with patch("studio_variants_legacy._extract", side_effect=extract):
                    buildLegacy(
                        model, name, self.inbox, [selectedName for _, selectedName in pairs], None
                    )
                folder = self.root / "build/legacy-variants" / name
                self.assertEqual(
                    legacyOptions(model, name),
                    [
                        "--rom",
                        str(folder / "output/rom/ROM.bin"),
                        "--ppm",
                        str(folder / "extracted" / pack),
                    ],
                )
                self.assertFalse((self.root / "eka1").exists())

    def testOldVersionsAndReadableFilenames(self):
        for phone, core, ppm, release in (
            (N3650, "NHL83031.6C1", "NHL83031.601", "3.16"),
            (N3650, "NHL-08_04.17.mcu", "Nokia 3650 4.17.ppm", "4.17"),
            (N7650, "NHL-2NA_5.06.mcu", "NHL-2_5.06.ppm", "5.06"),
        ):
            with self.subTest(core=core):
                files = self.files(core, ppm)
                self.assertEqual(firmwareVersion(phone, {"core": files[0]}), release)
                self.assertEqual(firmwareVersion(phone, {"ppm": files[1]}), release)
                self.assertEqual(phone.match(files), list(zip(files, (core, ppm))))

    def testModelAndReleaseMismatchesEvenWhenRolesAreAssignedManually(self):
        for phone, foreign in (
            (N3650, "NHL83050.826"),
            (N3650, "NHL-8X_5.08.ppm"),
            (N3650, "NHL23250.677"),
            (N7650, "NHL83041.726"),
            (N7650, "NHL105530.26"),
            (N7650, "RM84_51003301.V05"),
        ):
            with self.subTest(foreign=foreign):
                core, ppm = self.files(phone.legacy[0], foreign)
                self.assertIsNone(identify(phone, ppm))
                with self.assertRaises(ValueError):
                    prepare(phone, {"core": core, "ppm": ppm}, phone.version)
        for pack in ("NHL83041.626", "NHL83031.601", "NHL83041.7C1"):
            with self.subTest(pack=pack), self.assertRaises(ValueError):
                N3650.match(self.files(N3650.legacy[0], pack))

    def testRejectsConfigurationFilesTruncatedHeadersAndDuplicateLanguage(self):
        core, ppm, second = self.files(*N3650.legacy, "NHL83041.702")
        with self.assertRaises(ValueError):
            N3650.match([core, ppm, second])
        for filename in ("0508391.ini", "8413553.pp", "readme.txt"):
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                prepare(N3650, {"core": core, "ppm": self.files(filename)[0]})
        for payload in (b"", b"\xa2\x00\x00\x00\xea", b"\xb2\x00\x00\x00", b"PK\x03\x04"):
            ppm.write_bytes(payload)
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                N3650.match([core, ppm])

    def testKeyboardsAndVolumes(self):
        for phone in (N3650, N7650):
            self.assertEqual(configure(phone.profileId, phone.engine, 0), 16)
            self.assertEqual(
                [qcode(phone, key) for key in ("f5", "f6", "f7", "f8", "f9", "f10")],
                ["f1", "ret", "f2", "f5", "kp_multiply", "f10"],
            )
        self.assertEqual(qcode(N7650, "slide"), "f7")
        self.assertEqual(qcode(N7650, "voice"), "f6")
        self.assertIsNone(qcode(N3650, "slide"))
        self.assertEqual(storageLayout(N7650)[0].default, 4)
        self.assertIsNone(storageLayout(N7650)[1])
        self.assertEqual(cardOptions(N7650.engine, N7650.profileId), [])
        self.assertEqual(storageLayout(N3650)[1].default, 64)
        with patch("studio_card._card", return_value=(Path("3650.img"), "spec")):
            self.assertEqual(cardOptions(N3650.engine, N3650.profileId), ["--mmc", "3650.img"])
