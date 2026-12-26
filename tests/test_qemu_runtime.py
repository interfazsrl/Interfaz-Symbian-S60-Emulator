"""Exercise private runtime selection with synthetic files only."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import machine
from studio import qemu_runtime as runtime


class QemuRuntimeTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.target = self.root / ".local/qemu" / runtime.QEMU_VERSION
        self.inputs = self.root / "inputs"
        self.inputs.mkdir()
        self.download = Mock()
        self.addCleanup(runtime.fileHash.cache_clear)

    def testHostInstallationCannotChangeTheSelectedQemu(self):
        with patch.object(machine, "ROOT", self.root):
            self.assertEqual(machine.qemuFolder(), self.target)
        self.assertEqual(runtime.QEMU_VERSION, "11.2.0")

    def testLocalInstallerAndNetworkCopyRequireTheSameChecksum(self):
        local = self.inputs / runtime.QEMU_INSTALLER
        destination = self.root / "test.exe"
        content = b"installer fixture"
        expected = hashlib.sha256(content).hexdigest()
        local.write_bytes(content)
        runtime.obtain(runtime.QEMU_URL, expected, destination, self.inputs, self.download)
        self.assertEqual(destination.read_bytes(), content)
        local.write_bytes(b"wrong version")
        with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
            runtime.obtain(runtime.QEMU_URL, expected, destination, self.inputs, self.download)
        self.download.assert_not_called()
        local.unlink()

        def incorrectDownload(url, path):
            path.write_bytes(b"wrong file")

        with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
            runtime.obtain(runtime.QEMU_URL, expected, destination, self.inputs, incorrectDownload)

    def fakeUnpack(self, work, inputs, download):
        folder = work / "runtime"
        folder.mkdir()
        for name in (*machine.QEMU_PROGRAMS, "library.dll"):
            (folder / name).write_bytes(b"fixture")
        return folder

    def testFailedStagingPreservesAnExistingInstallation(self):
        self.target.mkdir(parents=True)
        original = self.target / "qemu-img.exe"
        original.write_bytes(b"existing")
        with (
            patch.object(runtime, "unpack", side_effect=self.fakeUnpack),
            self.assertRaisesRegex(RuntimeError, "incomplete"),
        ):
            runtime.install(self.target, self.inputs, self.download)
        self.assertEqual(original.read_bytes(), b"existing")
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def testRepairVerifiesEveryFileAndOnlyReplacesTheSelectedVersion(self):
        reference = self.fakeUnpack(self.root, self.inputs, self.download)
        other = self.target.parent / "other-version"
        other.mkdir(parents=True)
        sentinel = other / "keep"
        sentinel.write_bytes(b"untouched")
        expected = runtime.runtimeHash(reference)
        with (
            patch.object(runtime, "unpack", side_effect=self.fakeUnpack),
            patch.object(runtime, "RUNTIME_HASH", expected),
        ):
            runtime.install(self.target, self.inputs, self.download)
            runtime.verify(self.target)
            (self.target / "library.dll").write_bytes(b"different")
            with self.assertRaisesRegex(RuntimeError, "incomplete"):
                runtime.verify(self.target)
            runtime.install(self.target, self.inputs, self.download)
            runtime.verify(self.target)
            self.assertEqual(sentinel.read_bytes(), b"untouched")
            self.assertEqual(set(other.parent.iterdir()), {other, self.target})
