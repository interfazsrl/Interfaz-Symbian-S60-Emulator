"""Exercise the actual phone removal bundle against a synthetic engine home."""

import hashlib
import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio.card_transfer import _LIST_BOOTSTRAP
from studio.devices import BUILTINS, ROOT
from studio.phone_removal import helperBundle
from studio.variants import route, variantId
from studio_delete import removePhone

MODERN_MODEL = "nokia-n95-8gb-rm320"


class PhoneRemovalEngineTests(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.engine = self.home / "engine"
        self.build = self.engine / "build"
        self.build.mkdir(parents=True)

    def runBundle(self, model, name, *, version="", customCode=""):
        scripts = helperBundle()
        selection = {"model": model, "instance": name, "version": version, "customCode": customCode}
        request = json.dumps(selection).encode("ascii")
        payload = str(len(scripts)).encode("ascii") + b"\n" + scripts + request + b"\n"
        environment = dict(
            os.environ,
            HOME=str(self.home),
            USERPROFILE=str(self.home),
            QEMBIAN_HOME=str(self.build),
            PYTHONPATH=str(ROOT / "vendor/qembian/tools"),
            SYBORG_INSTANCE="",
            SYBORG_DEVICE="",
        )
        bootstrap = _LIST_BOOTSTRAP
        if sys.platform == "win32":
            # The Linux guest can reopen a live temporary file. Windows requires
            # deferring deletion until the context manager exits.
            bootstrap = bootstrap.replace(
                "NamedTemporaryFile(", "NamedTemporaryFile(delete_on_close=False, "
            )
        result = subprocess.run(
            [sys.executable, "-B", "-S", "-c", bootstrap],
            input=payload,
            cwd=self.engine,
            env=environment,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.build.glob(".remove-phone-*")), [])
        return json.loads(result.stdout)

    def writeFile(self, path, content="keep"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def transfers(self, name):
        folders = [
            self.home / "incoming" / name,
            self.home / "packages" / name,
            self.build / "studio-bt" / (name + "-files"),
        ]
        for folder in folders:
            self.writeFile(folder / "payload")
        log = self.writeFile(self.home / (name + ".log"))
        return [*folders, log]

    def createModernPhone(self):
        folder = self.build / "instances/srm320"
        self.writeFile(
            folder / "instance.toml",
            f'schema = 1\nname = "srm320"\nmodel = "{MODERN_MODEL}"\n',
        )
        self.writeFile(folder / "device", MODERN_MODEL)
        self.writeFile(folder / "drives/nvmemory.img")
        self.writeFile(folder / "drives/.volumes/nvmemory2.img/default")
        return folder

    def testModernBundleRemovesOnlyTheSelectedInstanceAndItsTransferCopies(self):
        folder = self.createModernPhone()
        transfers = self.transfers("srm320")
        other = "srm320v012345abcdef"
        otherTransfers = self.transfers(other)
        otherDrive = self.writeFile(self.build / "instances" / other / "drives/nvmemory.img")
        shared = self.writeFile(self.build / "roms" / MODERN_MODEL / "hybrid.img")
        response = self.runBundle(MODERN_MODEL, "srm320")
        self.assertEqual(response, {"removed": "srm320", "model": MODERN_MODEL})
        for target in [folder, *transfers]:
            self.assertFalse(target.exists())
        for path in [otherDrive, shared, *otherTransfers]:
            self.assertTrue(path.exists())
        self.assertEqual(otherDrive.read_text(), "keep")
        self.assertEqual(shared.read_text(), "keep")

    def testLegacyBundleKeepsStockFilesAndOtherMemoryCards(self):
        template = next(phone for phone in BUILTINS if phone.engine == "ngageqd")
        phone = replace(template, template=template, code="RH-42")
        files = ["core.C1", "language.026"]
        pairs = []
        hashes = []
        for filename in files:
            path = self.writeFile(self.home / "originals" / filename, filename)
            pairs.append((path, filename))
            hashes.append(hashlib.sha256(path.read_bytes()).hexdigest())
        tag = variantId(phone, "4.20", pairs)
        _, name = route(phone, "4.20", tag)
        folder = self.build / "ngage/phones"
        flash = self.writeFile(folder / (name + ".flash"))
        card = self.writeFile(folder / (name + ".512.mmc.img"))
        session = self.build / "ngage" / ("sess-phone-" + name)
        self.writeFile(session / "model", "ngageqd")
        variant = self.build / "legacy-variants" / name
        metadata = {"model": "ngageqd", "files": files, "hashes": hashes}
        self.writeFile(variant / "variant.json", json.dumps(metadata))
        stock = self.writeFile(self.engine / "eka1/rh29/output/rom/ROM.bin")
        otherCard = self.writeFile(folder / "srh29.mmc.img")
        transfers = self.transfers(name)
        spoofed = self.runBundle("ngageqd", name, version="4.20", customCode="RH-41")
        self.assertIn("error", spoofed)
        self.assertEqual(flash.read_text(), "keep")
        self.assertEqual(card.read_text(), "keep")
        response = self.runBundle("ngageqd", name, version="4.20", customCode=phone.code)
        self.assertEqual(response, {"removed": name, "model": "ngageqd"})
        for target in [flash, card, session, variant, *transfers]:
            self.assertFalse(target.exists())
        self.assertEqual(stock.read_text(), "keep")
        self.assertEqual(otherCard.read_text(), "keep")
        for original, filename in pairs:
            self.assertEqual(original.read_text(), filename)

    def testInvalidNamesAndWrongDriveOwnerLeaveTheWholeInstanceAlone(self):
        folder = self.createModernPhone()
        transfers = self.transfers("srm320")
        self.writeFile(folder / "device", "nokia-n95-rm159")
        for name in ("../srm320", "srm159", "srm320"):
            with self.subTest(name=name):
                self.assertIn("error", self.runBundle(MODERN_MODEL, name))
                self.assertEqual((folder / "drives/nvmemory.img").read_text(), "keep")
                for path in transfers:
                    self.assertTrue(path.exists())

    def testLinkedTransferPreventsDeletionOfAlreadyValidatedDrives(self):
        folder = self.createModernPhone()
        incoming, packages, bluetooth, log = self.transfers("srm320")
        other = self.writeFile(self.home / "packages/srm159/other")
        try:
            (bluetooth / "link").symlink_to(other)
        except OSError:
            self.skipTest("Host does not allow symlinks.")
        self.assertIn("error", self.runBundle(MODERN_MODEL, "srm320"))
        for path in [folder, incoming, packages, bluetooth, log]:
            self.assertTrue(path.exists())
        self.assertEqual(other.read_text(), "keep")

    def testFailedMoveRestoresEarlierDrivesAndTransfers(self):
        flash = self.writeFile(self.build / "ngage/phones/srh29.flash")
        incoming, packages, bluetooth, log = self.transfers("srh29")
        rename = Path.rename

        def failDuringMove(source, destination):
            if source == packages:
                self.assertFalse(flash.exists())
                self.assertFalse(incoming.exists())
                raise PermissionError("Simulated transfer failure")
            return rename(source, destination)

        with patch.object(Path, "rename", failDuringMove), self.assertRaises(PermissionError):
            removePhone(self.engine, "ngageqd", "srh29")
        self.assertEqual(flash.read_text(), "keep")
        self.assertEqual(log.read_text(), "keep")
        for folder in [incoming, packages, bluetooth]:
            self.assertEqual((folder / "payload").read_text(), "keep")
        self.assertEqual(list(self.build.glob(".remove-phone-*")), [])
