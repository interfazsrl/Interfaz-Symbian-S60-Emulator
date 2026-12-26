"""Use only synthetic phone directories and process records."""

import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import studio_delete_legacy
from studio.devices import BUILTINS
from studio.variants import route, variantId
from studio_delete_legacy import legacyTargets


class LegacyDeletionTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.build = self.root / "build"
        self.legacy = self.build / "ngage"
        self.phones = self.legacy / "phones"
        self.phones.mkdir(parents=True)
        self.processes = self.root / "proc"
        self.enterContext(patch.object(studio_delete_legacy, "PROC", self.processes))

    def createSession(self, name, model):
        session = self.legacy / ("sess-phone-" + name)
        session.mkdir()
        (session / "model").write_text(model, encoding="utf-8")
        (session / "serial").write_bytes(b"synthetic log")
        return session

    def testOnlyMatchingDrivesOnEveryLegacyBoard(self):
        for phone in BUILTINS:
            if not phone.legacy:
                continue
            with self.subTest(model=phone.engine):
                name = phone.profileId
                session = self.createSession(name, phone.engine)
                flash = self.phones / (name + ".flash")
                flash.touch()
                expected = [flash, session]
                for suffix in (".mmc.img", ".16.mmc.img", ".1024.mmc.img"):
                    card = self.phones / (name + suffix)
                    card.touch()
                    if phone.code in ("NEM-4", "RH-29", "NHL-8", "NHL-10"):
                        expected.append(card)
                for suffix in (".15.mmc.img", ".1025.mmc.img", ".flash.bak", "v123456abcdef.flash"):
                    (self.phones / (name + suffix)).touch()
                targets = legacyTargets(self.root, phone.engine, name)
                self.assertCountEqual(targets, expected)
                self.assertTrue(all(path.exists() and path.is_absolute() for path in targets))

    def createVariant(self, customCode=""):
        phone = next(phone for phone in BUILTINS if phone.engine == "ngageqd")
        if customCode:
            phone = replace(phone, template=phone, code=customCode)
        pairs = []
        files = ["core.C1", "language.026"]
        hashes = []
        for filename in files:
            source = self.root / filename
            source.write_bytes(filename.encode("utf-8"))
            pairs.append((source, filename))
            hashes.append(hashlib.sha256(source.read_bytes()).hexdigest())
        tag = variantId(phone, "4.20", pairs)
        _, name = route(phone, "4.20", tag)
        folder = self.build / "legacy-variants" / name
        folder.mkdir(parents=True)
        details = {"model": phone.engine, "files": files, "hashes": hashes}
        (folder / "variant.json").write_text(json.dumps(details))
        return folder

    def testVariantIsIndependentOfStockAndOtherVariants(self):
        folder = self.createVariant()
        name = folder.name
        session = self.createSession(name, "ngageqd")
        flash = self.phones / (name + ".flash")
        flash.touch()
        (self.phones / "srh29.flash").touch()
        (self.phones / "srh29v123456abcdee.flash").touch()
        self.createSession("srh29", "ngageqd")
        manifest = folder / "variant.json"
        details = json.loads(manifest.read_text())
        manifest.unlink()
        for content in (None, "[]", "malformed", '{"model":"ngage"}', '{"model":"ngageqd"}'):
            if content:
                manifest.write_text(content)
            with self.assertRaises(ValueError):
                legacyTargets(self.root, "ngageqd", name, version="4.20")
        for modified in (
            dict(details, files=["unrelated.C1", "language.026"]),
            dict(details, hashes=["a" * 64, "b" * 64]),
            dict(details, hashes=["12", "34"]),
            dict(details, hashes=[]),
        ):
            manifest.write_text(json.dumps(modified))
            with self.assertRaises(ValueError):
                legacyTargets(self.root, "ngageqd", name, version="4.20")
        manifest.write_text(json.dumps(details))
        targets = legacyTargets(self.root, "ngageqd", name, version="4.20")
        self.assertCountEqual(targets, [session, flash, folder])

    def testCustomProfileCannotClaimAnInactiveVariantFromTheSameTemplate(self):
        folder = self.createVariant("RH-42")
        for version, code in (("4.20", "RH-43"), ("4.20", ""), ("4.10", "RH-42"), ("", "RH-42")):
            with self.subTest(version=version, code=code), self.assertRaises(ValueError):
                legacyTargets(self.root, "ngageqd", folder.name, version=version, customCode=code)
        with self.assertRaises(ValueError):
            legacyTargets(self.root, "ngageqd", "srh29", version="4.20", customCode="RH-42")
        targets = legacyTargets(
            self.root, "ngageqd", folder.name, version="4.20", customCode="RH-42"
        )
        self.assertEqual(targets, [folder])

    def testMismatchedOrAmbiguousSessionIsRejected(self):
        for name in ("snem4", "srh29v123", "../srh29", "srh29/../srh29"):
            with self.assertRaises(ValueError):
                legacyTargets(self.root, "ngageqd", name)
        self.assertEqual(legacyTargets(self.root, "ngageqd", "srh29"), [])
        session = self.createSession("srh29", "ngage")
        with self.assertRaises(ValueError):
            legacyTargets(self.root, "ngageqd", "srh29")
        (session / "model").unlink()
        with self.assertRaises(ValueError):
            legacyTargets(self.root, "ngageqd", "srh29")

    def testRunningPhoneIsRejectedBeforeItsControlSocketIsReady(self):
        session = self.createSession("snhl10", "nokia6600")
        marker = session / "qemu.pid"
        marker.write_text("../bad")
        with self.assertRaises(ValueError):
            legacyTargets(self.root, "nokia6600", "snhl10")
        marker.write_text("231")
        command = self.processes / "231" / "cmdline"
        command.parent.mkdir(parents=True)
        command.write_bytes(b"qemu-system-arm\0-qmp\0unix:" + os.fsencode(session / "qmp") + b"\0")
        with self.assertRaisesRegex(ValueError, "Stop"):
            legacyTargets(self.root, "nokia6600", "snhl10")
        command.write_bytes(b"unrelated\0")
        self.assertEqual(legacyTargets(self.root, "nokia6600", "snhl10"), [session])

    def testSymlinkToAnotherPhoneIsRejected(self):
        other = self.phones / "snem4.flash"
        other.write_bytes(b"keep")
        try:
            (self.phones / "srh29.flash").symlink_to(other)
        except OSError:
            self.skipTest("Host does not allow symlinks.")
        with self.assertRaises(ValueError):
            legacyTargets(self.root, "ngageqd", "srh29")
        self.assertEqual(other.read_bytes(), b"keep")

    def testControlSocketMustBeOfflineEvenIfProcessMarkerIsMissing(self):
        session = self.createSession("snem4", "ngage")
        (session / "ctl").touch()
        with (
            patch.object(Path, "is_socket", return_value=True),
            patch.object(studio_delete_legacy, "socket") as sockets,
        ):
            client = sockets.socket.return_value.__enter__.return_value
            with self.assertRaisesRegex(ValueError, "Stop"):
                legacyTargets(self.root, "ngage", "snem4")
            client.sendall.assert_called_once_with(b'{"op":"status"}\n')
            client.connect.side_effect = TimeoutError()
            with self.assertRaises(ValueError):
                legacyTargets(self.root, "ngage", "snem4")
            client.connect.side_effect = ConnectionRefusedError()
            self.assertEqual(legacyTargets(self.root, "ngage", "snem4"), [session])
