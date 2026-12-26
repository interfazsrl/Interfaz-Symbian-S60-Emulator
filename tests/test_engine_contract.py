"""Use a disposable engine directory and a simulated SSH connection."""

import shlex
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import engine_contract as contract
from tools import package_windows, run_tests

ROOT = Path(__file__).resolve().parents[1]


class EngineContractTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()

    def populate(self):
        for name in contract.TOOL_HASHES:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((ROOT / "vendor/qembian" / name).read_bytes())
            if name in contract.EXECUTABLES:
                path.chmod(0o755)

    def testBootstrapAndCleanToolchainMatchTheManifest(self):
        bootstrap = (ROOT / "guest/bootstrap.sh").read_text(encoding="utf-8")
        self.assertIn("qembianRevision=" + contract.REVISION, bootstrap)
        self.assertNotIn("scripts/in-container.sh", contract.TOOL_HASHES)
        self.assertNotIn("tools/clang/build-elf2e32.sh", contract.TOOL_HASHES)
        self.populate()
        with patch.object(contract, "localGit") as localGit:
            self.assertEqual(contract.verifyTools(self.root), contract.fingerprint())
            localGit.assert_not_called()

    def testReleaseFromMinimalCheckoutContainsOnlyVerifiedRecoveryInputs(self):
        destination = self.root / "output"

        def copyFixture(vendor):
            for name in contract.TOOL_HASHES:
                path = vendor / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((ROOT / "vendor/qembian" / name).read_bytes())
            (vendor / "unrelated.txt").write_text("skip")

        with (
            patch.object(package_windows, "ROOT", self.root),
            patch.object(run_tests, "checkoutEngine", side_effect=copyFixture) as checkout,
        ):
            package_windows.stageImportTools(destination)
        checkout.assert_called_once()
        self.assertFalse(checkout.call_args.args[0].exists())
        vendor = destination / "vendor/qembian"
        actual = {
            path.relative_to(vendor).as_posix(): package_windows.digest(path)
            for path in vendor.rglob("*")
            if path.is_file()
        }
        self.assertEqual(contract.TOOL_HASHES, actual)

    def testReleaseRejectsChangedImportToolsWithoutFetchingReplacements(self):
        vendor = self.root / "vendor/qembian"
        for name in contract.TOOL_HASHES:
            path = vendor / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"edited")
        with (
            patch.object(package_windows, "ROOT", self.root),
            patch.object(run_tests, "checkoutEngine") as checkout,
            self.assertRaisesRegex(ValueError, "Unexpected Qembian tool"),
        ):
            package_windows.stageImportTools(self.root / "output")
        checkout.assert_not_called()

    def testEditedToolsAndUnrelatedFilesStayIntact(self):
        self.populate()
        original = self.root / "tools/romcompose.py"
        original.write_bytes(b"edited")
        unrelated = self.root / "custom.py"
        unrelated.write_bytes(b"other")
        other = self.root / "tools/device.py"
        other.unlink()
        with patch.object(contract, "localGit") as localGit:
            with self.assertRaisesRegex(RuntimeError, r"mismatch in tools/romcompose\.py"):
                contract.verifyTools(self.root)
            localGit.assert_not_called()
        self.assertEqual(original.read_bytes(), b"edited")
        self.assertEqual(unrelated.read_bytes(), b"other")
        self.assertFalse(other.exists())

    def testMissingToolUsesThePinnedLocalObjectAndNeverOverwritesAnEdit(self):
        self.populate()
        name = "scripts/build-standins.sh"
        path = self.root / name
        original = path.read_bytes()
        path.unlink()
        responses = [contract.REVISION.encode("ascii"), original]
        with patch.object(contract, "localGit", side_effect=responses) as localGit:
            self.assertEqual(contract.verifyTools(self.root), contract.fingerprint())
            localGit.assert_called_with(
                self.root, "cat-file", "blob", contract.REVISION + ":" + name
            )
        self.assertEqual(path.read_bytes(), original)
        self.assertTrue(path.stat().st_mode & 0o400)
        with self.assertRaises(FileExistsError):
            contract.restoreMissing(path, b"concurrent", True)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(contract.verifyTools(self.root), contract.fingerprint())

    def testWrongRevisionOrCorruptBlobLeavesAllMissingFilesUntouched(self):
        self.populate()
        first = self.root / "tools/romcompose.py"
        second = self.root / "tools/romimg.py"
        original = first.read_bytes()
        first.unlink()
        second.unlink()
        for responses in ([b"unrelated"], [contract.REVISION.encode("ascii"), original, b"bad"]):
            with (
                self.subTest(count=len(responses)),
                patch.object(contract, "localGit", side_effect=responses),
                self.assertRaises(RuntimeError),
            ):
                contract.verifyTools(self.root)
            self.assertFalse(first.exists())
            self.assertFalse(second.exists())

    def testNonRegularFileIsRejected(self):
        self.populate()
        path = self.root / "tools/device.py"
        path.unlink()
        path.mkdir()
        with self.assertRaisesRegex(RuntimeError, "Invalid engine tool"):
            contract.verifyTools(self.root)

    def testRemoteContractUsesOneCommandAndRequiresAnExactResponse(self):
        client = Mock()
        incoming = Mock()
        outgoing = Mock()
        client.exec_command.return_value = incoming, outgoing, Mock()
        outgoing.channel.recv_exit_status.return_value = 0
        outgoing.readline.return_value = contract.fingerprint() + "\n"
        self.assertEqual(contract.ensureImportTools(client), contract.fingerprint())
        client.exec_command.assert_called_once()
        outgoing.channel.close.assert_called_once()
        incoming.write.assert_not_called()
        arguments = shlex.split(client.exec_command.call_args.args[0])
        self.assertEqual(arguments[-2], Path(contract.__file__).read_text(encoding="utf-8"))
        outgoing.readline.return_value = "unexpected\n"
        with self.assertRaisesRegex(RuntimeError, "could not verify"):
            contract.ensureImportTools(client)
        outgoing.channel.recv_exit_status.return_value = 1
        outgoing.readline.return_value = "Import stopped. Missing tools/device.py.\n"
        with self.assertRaisesRegex(RuntimeError, "Missing tools/device.py"):
            contract.ensureImportTools(client)

    def testRecoveryWithoutGitTransfersOnlyVerifiedMissingTools(self):
        self.populate()
        name = "tools/romcompose.py"
        path = self.root / name
        original = path.read_bytes()
        path.unlink()
        client = Mock()
        incoming = BytesIO()
        outgoing = Mock()
        outgoing.channel.recv_exit_status.return_value = 0
        outgoing.readline.side_effect = ["REQUEST " + name + "\n", contract.fingerprint() + "\n"]
        client.exec_command.return_value = incoming, outgoing, Mock()
        self.assertEqual(contract.ensureImportTools(client), contract.fingerprint())
        self.assertEqual(incoming.getvalue(), str(len(original)).encode() + b"\n" + original)
        incoming.seek(0)
        with (
            patch.object(contract, "localGit", side_effect=FileNotFoundError),
            patch.object(contract.sys, "stdin", buffer=incoming),
            patch("builtins.print") as announce,
        ):
            self.assertEqual(contract.verifyTools(self.root), contract.fingerprint())
            announce.assert_called_once_with("REQUEST " + name, flush=True)
        self.assertEqual(path.read_bytes(), original)
        outgoing.channel.close.assert_called_once()

    def testMalformedRequestAndInvalidPackageNeverPublish(self):
        self.populate()
        name = "tools/romcompose.py"
        path = self.root / name
        for request in ("../secret", name + " " + name, name + " ../secret"):
            incoming = BytesIO()
            with self.subTest(request=request), self.assertRaises(RuntimeError):
                contract.sendPackage("REQUEST " + request, incoming)
            self.assertEqual(incoming.getvalue(), b"")
        with patch.object(contract, "TOOL_HASHES", {name: "wrong"}):
            with self.assertRaisesRegex(RuntimeError, "failed verification"):
                contract.sendPackage("REQUEST " + name, incoming)
            self.assertEqual(incoming.getvalue(), b"")
        path.unlink()
        for content in (b"3\nabc", b"100\nab", b"-1\n", b"9999999\n"):
            with (
                self.subTest(content=content),
                patch.object(contract, "localGit", side_effect=FileNotFoundError),
                patch.object(contract.sys, "stdin", buffer=BytesIO(content)),
                patch("builtins.print"),
                self.assertRaises(RuntimeError),
            ):
                contract.verifyTools(self.root)
            self.assertFalse(path.exists())

    def testStalledExitClosesConnectionWithoutBlocking(self):
        client = Mock()
        outgoing = Mock()
        outgoing.readline.return_value = contract.fingerprint() + "\n"
        outgoing.channel.exit_status_ready.return_value = False
        client.exec_command.return_value = Mock(), outgoing, Mock()
        with patch.object(contract, "CHECK_TIMEOUT", 0):
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                contract.ensureImportTools(client)
        outgoing.channel.recv_exit_status.assert_not_called()
        outgoing.channel.close.assert_called_once()
