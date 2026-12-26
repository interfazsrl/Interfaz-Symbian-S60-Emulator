"""Single-phone deletion planning using private synthetic Qembian instances."""

import os
import sys
import warnings
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio.devices import BUILTINS, ROOT
from studio_delete_modern import BOARDS, modernTargets

with patch.object(sys, "path", [str(ROOT / "vendor/qembian/tools"), *sys.path]):
    import instance


class ModernDeletionTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.processes = self.root / "proc"
        self.processes.mkdir()
        self.enterContext(patch("studio_delete_modern.PROC", self.processes))
        self.enterContext(
            patch.dict(
                os.environ,
                QEMBIAN_HOME=str(self.root / "build"),
                SYBORG_INSTANCE="",
                SYBORG_DEVICE="",
            )
        )
        self.enterContext(warnings.catch_warnings())
        warnings.filterwarnings("ignore", category=ResourceWarning, module="instance")
        self.name = "srm320"
        self.model = "nokia-n95-8gb-rm320"
        self.folder = self.root / "build/instances" / self.name
        self.settings = instance.new(self.name, self.model, primary=False)
        instance.write(self.settings)
        instance.mark(self.settings)

    def targets(self):
        return modernTargets(self.root, self.model, self.name)

    def testOnlySelectedDirectoryWithInactiveVolumesIsReturned(self):
        self.assertEqual(
            BOARDS, {phone.engine for phone in BUILTINS if phone.engine and not phone.legacy}
        )
        volume = self.folder / "drives/.volumes/nvmemory.img/default"
        volume.parent.mkdir(parents=True)
        volume.write_bytes(b"personal files")
        (self.folder / "drives/nvmemory.img").hardlink_to(volume)
        other = self.folder.with_name("srm320v012345abcdef")
        other.mkdir()
        self.assertEqual(self.targets(), [self.folder])
        self.assertEqual(volume.read_bytes(), b"personal files")
        self.assertTrue(other.is_dir())
        self.assertEqual(modernTargets(self.root, "nokia-n73-rm132", "srm132"), [])

    def testCustomAndBuiltInFirmwareRoutesAreIndependent(self):
        board = "nokia-n93-rm55"
        firmware = "20.0.058-ifz-012345abcdef"
        model = board + "@" + firmware
        models = self.root / "models"
        overlay = models / board / "firmware" / firmware
        overlay.mkdir(parents=True)
        (models / board / "model.toml").write_text('[firmware]\ndefault = "11.0.034"\n')
        (overlay / "firmware.toml").write_text('[firmware]\nversion = "20.0.058"\n')
        with patch.multiple(instance.devmodel, MODELS=str(models), _INDEX=None):
            for name in ("srm55v012345abcdef", "sugti8910v012345abcdef"):
                settings = instance.new(name, model, primary=False)
                instance.write(settings)
                instance.mark(settings)
                self.assertEqual(modernTargets(self.root, model, name), [Path(settings["_dir"])])
                with self.assertRaises(ValueError):
                    modernTargets(self.root, model, name.replace("abcdef", "ffffff"))

    def testRejectsUnexpectedRoutesEvenIfAbsent(self):
        for model, name in (
            ("ngage", "snem4"),
            ("unknown", "srm320"),
            (self.model, "../srm320"),
            (self.model, "srm159"),
            (self.model + "@../bad", self.name),
            (self.model + "@35.0.001-ifz-abcdef012345", self.name),
        ):
            with self.subTest(model=model, name=name), self.assertRaises(ValueError):
                modernTargets(self.root, model, name)

    def testMismatchedMetadataIsNotTrusted(self):
        for field, value in (("name", "srm159"), ("model", "nokia-n95-rm159"), ("schema", 9)):
            instance.write(dict(self.settings, **{field: value}))
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.targets()
        instance.write(self.settings)
        (self.folder / "device").write_text("nokia-n95-rm159")
        with self.assertRaises(ValueError):
            self.targets()
        (self.folder / "instance.toml").unlink()
        with self.assertRaises(ValueError):
            self.targets()

    def testLinkedDrivesAreRejected(self):
        original = Path.is_symlink
        drives = self.folder / "drives"
        drives.mkdir()

        def linked(path):
            return path == drives or original(path)

        with patch.object(Path, "is_symlink", linked), self.assertRaises(ValueError):
            self.targets()

    def testRunningOrAmbiguousDaemonIsRefused(self):
        pidFile = self.folder / "daemon.pid"
        pidFile.write_text("invalid")
        with self.assertRaises(ValueError):
            self.targets()
        pidFile.write_text("1234")
        self.assertEqual(self.targets(), [self.folder])
        process = self.processes / "1234"
        process.mkdir()
        with self.assertRaises(ValueError):
            self.targets()
        for invalid in (b"", b"truncated", b"sydb.py\0_daemon\0", b"sydb.py\0_daemon\0--session\0"):
            (process / "cmdline").write_bytes(invalid)
            with self.subTest(command=invalid), self.assertRaises(ValueError):
                self.targets()

    def testReusedPidOnlyBlocksTheSelectedSession(self):
        (self.folder / "daemon.pid").write_text("1234")
        command = self.processes / "1234/cmdline"
        command.parent.mkdir()
        for folder in (self.folder, self.folder.with_name(self.name + "v123456abcdef")):
            session = os.fsencode(folder)
            endpoint = os.fsencode(folder / "qmp.sock")
            for arguments in (
                (b"python3", b"sydb.py", b"--session", session, b"_daemon"),
                (b"qemu-system-arm", b"-qmp", b"unix:" + endpoint + b",server=on"),
            ):
                command.write_bytes(b"\0".join(arguments) + b"\0")
                with self.subTest(arguments=arguments):
                    if folder == self.folder:
                        with self.assertRaisesRegex(ValueError, "Stop the phone"):
                            self.targets()
                    else:
                        self.assertEqual(self.targets(), [self.folder])
        command.write_bytes(b"/usr/bin/sleep\x00600\x00")
        self.assertEqual(self.targets(), [self.folder])

    def testLiveQemuSocketBlocksDeletionEvenWithoutDaemonPid(self):
        endpoint = self.folder / "qmp.sock"
        endpoint.touch()
        connections = self.processes / "net/unix"
        connections.parent.mkdir()
        connections.write_text("000: 0 0 0 0 0 0 " + str(endpoint) + "\n", encoding="utf-8")
        with patch.object(Path, "is_socket", return_value=True):
            with self.assertRaisesRegex(ValueError, "Stop the phone"):
                self.targets()
