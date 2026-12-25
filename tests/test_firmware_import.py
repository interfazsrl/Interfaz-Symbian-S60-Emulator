"""Filename and profile checks. No ROM data, toolchain or VM required."""

import fnmatch
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from studio.devices import PHONES, ROOT

FILES = {
    "NHL-8": ("NHL83041.7C1", "NHL83041.726"),
    "NHL-2NA": ("NHL23250.6C1", "NHL23250.677"),
    "RM-1": ("RM1_6.050340_B4.C0R", "RM1_6.050340.v27"),
    "RM-38": ("rm38_04.60_prod_core.fpsx", "rm38_04.60_prod_variant_01_euro1.fpsx"),
    "RM-55": ("RM55PE110034.C0", "RM55PE110034.V01"),
    "RM-530": (
        "rm530_091.003_prd.core.fpsx",
        "rm530_091.003_07.01_German_QW3_prd.rofs2.fpsx",
        "rm530_091.003_C00.01_DEFAULT_prd.rofs3.fpsx",
    ),
    "RM-320": ("RM-320_35.0.001_PR.C0R", "RM-320_35.0.001_PR.v13"),
    "RM-132": ("N73_3.0717.1.4.1_western_C00_PRD_cc.fpsx", "N73_rofx_3.0717.1.4.1_PRD.V16"),
    "RM-159": ("RM-159_35.0.002_PR.C0R", "RM-159_35.0.002_PR.v17"),
    "RM-346": ("rm346_300.21.012_prd.c00", "rm346_300.21.012_prd.v14"),
    "RM-356": (
        "RM-356_31.0.101_prd.core.C00",
        "RM-356_31.0.101_prd.rofs2.V05",
        "RM-356_31.0.101_C01_prd.rofs3.fpsx",
    ),
    "RM-807": (
        "RM-807_113.010.1508_79u_prd.core.fpsx",
        "RM-807_113.010.1508_04.01_Russian_79u_prd.rofs2.fpsx",
        "RM-807_113.010.1508_C00.01_79u_prd.rofs3.fpsx",
    ),
    "RM-84": ("RM84_51003301.C0", "RM84_51003301.V05"),
    "NHL-10": ("NHL105530.C1", "NHL105530.26"),
    "NEM-4": ("nem440.3c1", "nem440.326"),
    "RH-29": ("RH2941.0C1", "RH2941.026"),
}
OPTIONAL = {
    "RM-38": "rm38_04.60_LFFS_Image_EMEA.fpsx",
    "RM-55": "rm55_8495417_V2.00.fpsx",
    "RM-530": "rm530_091.003_U008.000_prd.uda.fpsx",
    "RM-320": "RM320_31.0.002_025_xxx_U01_uda.fpsx",
    "RM-346": "rm346_300.21.012.01U",
    "RM-356": "RM356_31.0.101_U01.uda.fpsx",
    "RM-807": "RM-807_113.010.1508_U11.01_79u.uda.fpsx",
}
MODELS = {candidatePhone.code: candidatePhone for candidatePhone in PHONES if candidatePhone.engine}


class FirmwareImport(TestCase):
    def setUp(self):
        temporaryPath = TemporaryDirectory()
        self.addCleanup(temporaryPath.cleanup)
        self.directory = Path(temporaryPath.name) / "Phoenix" / "Products"
        self.directory.mkdir(parents=True)

    def inputs(self, names):
        files = [self.directory / name for name in names]
        for path in files:
            path.write_bytes(b"fixture")
        return files

    def testEveryEnabledPhone(self):
        self.assertEqual(MODELS.keys(), FILES.keys())
        for code, phone in MODELS.items():
            with self.subTest(model=code):
                paths = self.inputs(FILES[code])
                self.assertEqual(phone.match(reversed(paths)), list(zip(paths, FILES[code])))

    def testUppercaseSelectionWorksWithCaseSensitiveLinuxGlobs(self):
        for code, phone in MODELS.items():
            with self.subTest(model=code):
                if code in OPTIONAL:
                    optionalFiles = (OPTIONAL[code],)
                else:
                    optionalFiles = ()
                names = FILES[code] + optionalFiles
                paths = self.inputs([name.upper() for name in names])
                result = phone.match(paths)
                self.assertEqual([firmwarePath for firmwarePath, _ in result], paths)
                if phone.legacy:
                    patterns = phone.legacy
                elif code in ("RM-38", "RM-55"):
                    # These boards generate manifests from the selected names.
                    patterns = [path.name for path in paths]
                else:
                    profile = (
                        ROOT
                        / "vendor"
                        / "qembian"
                        / "models"
                        / phone.engine
                        / "firmware"
                        / phone.version
                    )
                    with (profile / "firmware.toml").open("rb") as profileFile:
                        patterns = [
                            field["glob"]
                            for field in tomllib.load(profileFile)["firmware"]["files"]
                        ]
                self.assertEqual(len(result), len(patterns))
                for (_, target), pattern in zip(result, patterns):
                    self.assertTrue(fnmatch.fnmatchcase(target, pattern), (target, pattern))
                    self.assertNotIn("/", target)
                    self.assertNotIn("\\", target)

    def testStockRouteStillChecksExactPackButImportAcceptsAnotherLanguage(self):
        for code, wrong in [("RM-320", "v15"), ("RM-132", "V05"), ("RM-356", "V18")]:
            with self.subTest(model=code):
                phone = MODELS[code]
                core, language, *others = FILES[code]
                self.assertIn((language, False), phone.files)
                alternate = [core, language[:-3] + wrong, *others]
                pairs = phone.match(self.inputs(alternate))
                self.assertEqual([name for _, name in pairs], alternate)
                with self.assertRaises(ValueError):
                    phone.match(self.inputs([core, *others]))
                for inputs in ([core, *others], alternate):
                    with self.assertRaises(ValueError) as errorDetail:
                        phone.stockMatch(self.inputs(inputs))
                    self.assertIn(language, str(errorDetail.exception))

    def testMixedVersionsAndRegions(self):
        for code, wrong in (
            ("RM-807", "RM-807_112.020.0311_C00.01_79u_prd.rofs3.fpsx"),
            ("RM-356", "RM-356_20.0.012_C01_prd.rofs3.fpsx"),
            ("RM-132", "N73_rofx_4.0839.42.2.1_PRD.V16"),
        ):
            with self.subTest(file=wrong):
                phone = MODELS[code]
                with self.assertRaises(ValueError) as errorDetail:
                    phone.match(self.inputs((*FILES[code][:-1], wrong)))
                self.assertIn(phone.version, str(errorDetail.exception))

    def testDriveMapsReachTheComposerWithCrlfFromAnyCheckout(self):
        from studio.runner import Runner

        expected = b"C: 1 ELOCAL FAT\r\nE: 2 ELOCAL FAT\r\n"
        for code in ("RM-38", "RM-55"):
            phone = MODELS[code]
            source = self.directory / "guest" / phone.engine / "ESTARTCOMP.TXT"
            source.parent.mkdir(parents=True)
            for content in (
                expected,
                expected.replace(b"\r\n", b"\n"),
                expected.replace(b"\r\n", b"\n", 1),
            ):
                with self.subTest(model=code, content=content):
                    source.write_bytes(content)
                    ssh = MagicMock()
                    sftp = ssh.open_sftp.return_value.__enter__.return_value
                    with patch("studio.runner.ROOT", self.directory):
                        Runner(phone, "build").upload(ssh)
                    sftp.putfo.assert_called_once()
                    stream, temp = sftp.putfo.call_args.args
                    self.assertEqual(stream.getvalue(), expected)
                    self.assertEqual(sftp.putfo.call_args.kwargs["file_size"], len(expected))
                    sftp.posix_rename.assert_any_call(
                        temp, "engine/models/" + phone.engine + "/ESTARTCOMP.TXT"
                    )
                    self.assertEqual(source.read_bytes(), content)

    def test3250ExampleSetAlwaysUsesAVariant(self):
        from studio.runner import Runner

        phone = MODELS["RM-38"]
        worker = Runner(phone, "build", phone.match(self.inputs(FILES[phone.code])))
        worker.selectBuild()
        self.assertRegex(worker.engine, r"^nokia-3250-rm38@04\.60-ifz-[a-f0-9]{12}$")
        self.assertEqual(worker.instance, phone.profileId + "v" + worker.variant)

    def testN93PreservesSystemAndOptionalContentInPrivateProfiles(self):
        from studio.runner import Runner

        phone = MODELS["RM-55"]
        instances = set()
        for optional in ((), (OPTIONAL[phone.code],)):
            files = FILES[phone.code] + optional
            worker = Runner(phone, "build", phone.match(self.inputs(files)))
            worker.selectBuild()
            self.assertRegex(worker.engine, r"^nokia-n93-rm55@11\.0\.034-ifz-[a-f0-9]{12}$")
            self.assertEqual(worker.instance, "srm55v" + worker.variant)
            self.assertEqual([name for _, name in worker.pairs], list(files))
            instances.add(worker.instance)
        self.assertEqual(len(instances), 2)

    def test808StockPackAlsoBuildsGraphicsWithAndWithoutUda(self):
        from studio.runner import Runner

        phone = MODELS["RM-807"]
        instances = set()
        for optional in ((), (OPTIONAL[phone.code],)):
            paths = self.inputs(FILES[phone.code] + optional)
            worker = Runner(phone, "build", phone.match(reversed(paths)))
            worker.selectBuild()
            self.assertIn("@113.010.1508-ifz-", worker.engine)
            self.assertNotEqual(worker.instance, phone.profileId)
            instances.add(worker.instance)
        self.assertEqual(len(instances), 2)

    def testOtherCustomerPackIsASeparateProfile(self):
        from studio.runner import Runner

        phone = MODELS["RM-807"]
        names = (*FILES[phone.code][:-1], "RM-807_113.010.1508_C01.01_79u_prd.rofs3.fpsx")
        worker = Runner(phone, "build", phone.match(self.inputs(names)))
        worker.selectBuild()
        self.assertIn("@113.010.1508-ifz-", worker.engine)
        self.assertNotEqual(worker.instance, phone.profileId)

    def testOptionalUserDataVersion(self):
        phone = MODELS["RM-320"]
        for name in (OPTIONAL[phone.code], "RM320_35.0.001_025_xxx_U01_uda.fpsx"):
            self.assertEqual(phone.match(self.inputs((*FILES[phone.code], name)))[-1][1], name)
        for version in ("31.0.002_999", "35.0.0010", "1.0.0_35.0.001"):
            paths = self.inputs((*FILES[phone.code], f"RM320_{version}_U01_uda.fpsx"))
            with self.assertRaises(ValueError):
                phone.stockMatch(paths)
            self.assertEqual(phone.match(paths)[-1][0], paths[-1])

    def testWindowsAndPosixMaskPathsAreNotUploadDirectories(self):
        manifest = r"""
[firmware]
[[firmware.files]]
role = 'core'
glob = 'Products\RM-346\rm346_300.21.012_prd.c00'
[[firmware.files]]
role = 'rofs2'
glob = './packs/rm346_300.21.012_prd.v14'
"""
        paths = self.inputs(FILES["RM-346"])
        with patch.object(Path, "read_text", return_value=manifest):
            self.assertEqual(MODELS["RM-346"].match(paths), list(zip(paths, FILES["RM-346"])))

    def testExtraMissingOrEmptyFiles(self):
        phone = MODELS["RM-320"]
        paths = self.inputs(FILES[phone.code])
        for extra in ("phone.pm", "phone.rpl", "extra.fpsx"):
            with self.assertRaises(ValueError):
                phone.match(paths + self.inputs([extra]))
        with self.assertRaises(ValueError):
            phone.match(paths + paths)
        paths[0].write_bytes(b"")
        with self.assertRaises(ValueError):
            phone.match(paths)
        paths[0].unlink()
        with self.assertRaises(ValueError):
            phone.match(paths)
