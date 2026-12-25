"""Nokia E72 import and build routing with synthetic Phoenix files."""

import os
import shutil
import sys
import warnings
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio.devices import PHONES, ROOT
from studio.runner import Runner
from studio.variants import firmwareVersion, identify, prepare, roles
from studio_memory import DEFAULT_MB
from studio_modern import _checkInputs, buildModern

VENDOR = ROOT / "vendor/qembian"
with patch.object(sys, "path", [str(VENDOR / "tools"), *sys.path]):
    import device
    import instance
    from fw import identify as flash
    from fw import store


E72 = next(candidatePhone for candidatePhone in PHONES if candidatePhone.code == "RM-530")
PHOENIX = {
    "core": "rm530_091.003_prd.core.fpsx",
    "rofs2": "rm530_091.003_18.01_Hungarian_QW1_prd.rofs2.fpsx",
    "rofs3": "rm530_091.003_C00.01_DEFAULT_prd.rofs3.fpsx",
    "uda": "rm530_091.003_U007.000_prd.uda.fpsx",
}


class E72ImportTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("studio.devices.DATA", self.root))
        self.inbox = self.root / "incoming"
        self.inbox.mkdir()
        self.enterContext(warnings.catch_warnings())
        warnings.filterwarnings(
            "ignore", category=ResourceWarning, module=r"(device|instance|fw.store)$"
        )

    def inputs(self, names):
        paths = {role: self.inbox / name for role, name in names.items()}
        for role, path in paths.items():
            path.write_bytes(b"\xb2" + role.encode() + b"0" * 80)
        return paths

    def testBoardAndStockPack(self):
        self.assertEqual(E72.engine, "nokia-e72-rm530")
        board = device.load(E72.engine)
        self.assertEqual(board["device"]["type_code"], E72.code)
        self.assertEqual(board["firmware"]["version"], E72.version)
        self.assertEqual(board["board"]["ram_mb"], DEFAULT_MB[E72.engine])
        display = board["board"]["display"]
        self.assertEqual((display["width"], display["height"]), E72.size)
        self.assertEqual(
            roles(E72), [("core", False), ("rofs2", False), ("rofs3", False), ("uda", True)]
        )
        stock = {
            firmwareEntry["role"]: firmwareEntry["glob"]
            for firmwareEntry in board["firmware"]["files"]
        }
        paths = self.inputs(
            {fileRole: filePattern.upper() for fileRole, filePattern in stock.items()}
        )
        runner = Runner(E72, "build", E72.match(paths.values()))
        runner.selectBuild()
        self.assertEqual([name for _, name in runner.pairs], list(stock.values()))
        self.assertEqual((runner.engine, runner.instance), (E72.engine, E72.profileId))

    def testOtherReleaseAndLanguageWithoutUda(self):
        files = {
            "core": "RM-530_081.003_prd.core.fpsx",
            "rofs2": "E72_081.003_04.01_English_QW1_prd.rofs2.fpsx",
            "rofs3": "RM530_081.003_C01.01_DEFAULT_prd.rofs3.fpsx",
        }
        selected = self.inputs(files)
        self.assertEqual(firmwareVersion(E72, selected), "081.003")
        self.assertEqual(firmwareVersion(E72, {"rofs2": selected["rofs2"]}), "081.003")
        self.assertEqual(
            [selectedName for _, selectedName in E72.match(reversed(selected.values()))],
            list(files.values()),
        )
        self.assertIsNone(identify(E72, "RM530_ENO_APE_ONLY_09wk35_v0.038.fpsx"))
        self.assertIsNone(identify(E72, "RM-529_081.003_prd.core.fpsx"))
        with self.assertRaises(ValueError):
            prepare(E72, {**selected, **self.inputs({"rofs2": PHOENIX["rofs2"]})})
        del selected["rofs3"]
        with self.assertRaises(ValueError):
            prepare(E72, selected)

    def testManualNamesStillCheckInternalCustomerVersion(self):
        names = {"core": "phone.bin", "rofs2": "lang.bin", "rofs3": "customer.bin"}
        chosen = self.inputs(names)
        pairs = prepare(E72, chosen, "091.003")
        self.assertEqual([name for _, name in pairs], list(names.values()))
        versions = [
            {"role": "core", "versions": {"sw": {"type_code": "RM-530", "version": "091.003"}}},
            {"role": "rofs2", "versions": {"langsw": {"version": "091.003.18.01"}}},
            {"role": "rofs3", "versions": {"customersw": {"version": "081.003.C00.01"}}},
        ]
        with (
            patch.object(flash, "read_flash", side_effect=versions),
            self.assertRaisesRegex(ValueError, "reports"),
        ):
            _checkInputs(self.inbox, names, device.load(E72.engine), "091.003")

    def testPhoenixHungarianPackBuildsSeparateProfile(self):
        paths = self.inputs(PHOENIX)
        self.assertEqual(
            {identify(E72, firmwarePath): firmwarePath for firmwarePath in paths.values()}, paths
        )
        self.assertEqual(firmwareVersion(E72, paths), "091.003")
        runner = Runner(E72, "build", E72.match(reversed(paths.values())))
        runner.selectBuild()
        self.assertTrue(runner.engine.startswith(E72.engine + "@091.003-ifz-"))
        self.assertNotEqual(runner.instance, E72.profileId)
        chosen = {role: name for (role, _), (_, name) in zip(roles(E72), runner.pairs)}
        self.assertEqual(chosen, PHOENIX)

        # Generate the actual overlay in a temporary tree. Only the image
        # contents, cross-compilation and emulation are omitted.
        models, roms = self.root / "models", self.root / "roms"
        shutil.copytree(VENDOR / "models" / E72.engine, models / E72.engine)
        self.enterContext(
            patch.dict(
                os.environ, QEMBIAN_HOME=str(self.root), SYBORG_INSTANCE="", SYBORG_DEVICE=""
            )
        )
        self.enterContext(
            patch.multiple(device, MODELS=str(models), STORE=str(roms), _INDEX=None, _STORE=None)
        )
        self.enterContext(patch.multiple(store, STORE=str(roms), idmod=flash))
        calls = []

        def imageInfo(path):
            role = identify(E72, path)
            versions = {
                "core": {"sw": {"type_code": "RM-530", "version": "091.003"}},
                "rofs2": {"langsw": {"version": "091.003.18.01"}},
                "rofs3": {"customersw": {"version": "091.003.C00.01"}},
            }
            return dict(role=role, path=path, name=Path(path).name, versions=versions.get(role, {}))

        def run(*args):
            calls.append(args)
            if args[1] == "tools/fw/store.py":
                with patch.object(sys, "argv", [str(argument) for argument in args[1:]]):
                    self.assertEqual(store.main(), 0)
                device._STORE = None
            elif args[2] == "firmware-add":
                self.assertEqual(device.main(list(args[2:])), 0)

        with patch.object(flash, "read_flash", side_effect=imageInfo), redirect_stdout(StringIO()):
            buildModern(E72.engine, runner.engine.split("@")[1], self.inbox, chosen, run)
        variant = device.load(runner.engine)
        self.assertEqual(
            {
                firmwareEntry["role"]: firmwareEntry["glob"]
                for firmwareEntry in variant["firmware"]["files"]
            },
            PHOENIX,
        )
        self.assertEqual(device.check(variant)[0], [])
        self.assertEqual(
            calls[-1], ("python3", "tools/device.py", "build", runner.engine, "--kernel")
        )
        inst = instance.new(runner.instance, runner.engine, primary=False)
        self.assertEqual(instance.device_id(inst), runner.engine)
        self.assertEqual(instance.profile(inst)["board"]["ram_mb"], 172)
