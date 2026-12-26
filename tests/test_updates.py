"""Synthetic releases and disposable installs. No live download or launch."""

import gc
import hashlib
import json
import ssl
import subprocess
import threading
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from zipfile import ZipFile, ZipInfo

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from studio import update_apply as apply
from studio import updates

VERSION = "9.10.2"
NAME = f"Interfaz-Symbian-S60-Emulator-{VERSION}-win-x64.zip"
URL = f"{updates.WEB}/download/v{VERSION}/{NAME}"


def package(extra=None):
    raw = BytesIO()
    with ZipFile(raw, "w") as archive:
        for path in apply.REQUIRED | {"studio/new.py", "assets/logo.png"}:
            if path == "studio/__init__.py":
                content = f"__version__ = '{VERSION}'"
            else:
                content = "new"
            archive.writestr(apply.NAME + "/" + path, content)
        if extra:
            archive.writestr(extra, "unsafe")
    return raw.getvalue()


def portable(root):
    for path in apply.REQUIRED | {".local/phone.dat", "notes.txt", "studio/custom.py"}:
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("old")


class UpdateTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        portable(self.root)

    def testNumericVersionAndReleaseAssetOrigin(self):
        manifest = dict(
            tag_name="v" + VERSION,
            assets=[
                dict(name=NAME, browser_download_url=URL, size=8192),
                dict(name=NAME + ".sha256", browser_download_url=URL + ".sha256"),
            ],
        )

        def response():
            return BytesIO(json.dumps(manifest).encode())

        def fetchReleaseManifest(url):
            return response()

        with (
            patch.object(updates, "fetch", side_effect=fetchReleaseManifest),
            patch.object(updates, "__version__", "9.9.9"),
        ):
            self.assertEqual(updates.latest().version, VERSION)
            manifest["assets"][0]["browser_download_url"] = "https://other.invalid/file.zip"
            with self.assertRaises(ValueError):
                updates.latest()
            manifest["tag_name"] = "v9.9.9"
            self.assertIsNone(updates.latest())
        for url in (
            "http://github.com/x",
            "https://github.com@other.invalid/x",
            "https://other.invalid/",
        ):
            with self.assertRaises(ValueError):
                updates.GitHubRedirect().redirect_request(None, None, 302, "", {}, url)

    def stage(self, source, broken=False):
        sha = hashlib.sha256(source).hexdigest()
        checksum = f"{sha}  {NAME}\n".encode()
        release = updates.Release(VERSION, URL, len(source), "sha256:" + sha)
        if broken:
            source = b"x" + source[1:]
        with patch.object(updates, "fetch", side_effect=[BytesIO(checksum), BytesIO(source)]):
            return updates.download(self.root, release, threading.Event(), Mock())

    def testRejectAlteredDownloadSymlinkAndUnsafePaths(self):
        with self.assertRaises(ValueError):
            self.stage(package(), broken=True)
        link = ZipInfo(apply.NAME + "/studio/link.py")
        link.external_attr = 0o120777 << 16
        self.assertFalse(apply.allowed(["assets", "x\\foo"]))
        for extra in (
            "../app.py",
            ".local/phone.dat",
            "assets/../app.py",
            "assets/x:ads",
            "runtime/.env",
            "new.exe",
            link,
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                if isinstance(extra, str):
                    self.stage(package(apply.NAME + "/" + extra))
                else:
                    self.stage(package(extra))
        self.assertFalse(list(self.root.glob(apply.STAGE_PREFIX + "*")))

    def testUpgradePreservesOtherFilesAndEngine(self):
        stage = self.stage(package())
        self.assertEqual((self.root / "app.py").read_text(), "old")
        check = Mock()
        apply.install(stage, check)
        check.assert_called_once_with(self.root)
        self.assertEqual((self.root / "app.py").read_text(), "new")
        for path in (".local/phone.dat", "notes.txt", "studio/custom.py"):
            self.assertEqual((self.root / path).read_text(), "old")
        with patch.object(subprocess, "run", return_value=Mock(returncode=0)) as run:
            apply.verifyInstall(self.root)
            self.assertEqual(run.call_count, 1)
            run.return_value.returncode = 12
            apply.verifyInstall(self.root)
            self.assertEqual(run.call_args.args[0][-1], "setup_engine.py")

    def testFailedUpgradeRestoresPreviousVersion(self):
        stage = self.stage(package())
        with self.assertRaises(OSError):
            apply.install(stage, Mock(side_effect=OSError("probe failed")))
        for path in apply.REQUIRED:
            self.assertEqual((self.root / path).read_text(), "old")
        self.assertFalse((self.root / "studio/new.py").exists())
        (self.root / ".git").mkdir()
        with self.assertRaises(ValueError):
            apply.install(stage, Mock())

    def testOnlyAcceptedCloseGrantsPermissionToReplaceFiles(self):
        stage = self.stage(package())
        host = Mock()
        with patch.object(subprocess, "Popen") as launch:
            pipe = launch.return_value.stdin.__enter__.return_value
            host.close.return_value = False
            self.assertFalse(updates.handoff(host, stage))
            pipe.write.assert_not_called()
            host.close.return_value = True
            self.assertTrue(updates.handoff(host, stage))
            pipe.write.assert_called_once_with(b"install\n")


class UpdateDialogTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # Release cyclic Qt test fixtures on the GUI thread before starting a worker.
        gc.collect()
        self.host = QWidget()
        self.host.worker = None
        self.host.windows = {self.host}
        self.dialog = updates.UpdateDialog(self.host)
        self.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(self.host.close)
        self.addCleanup(self.dialog.close)
        self.release = updates.Release(VERSION, URL, 8192, "")

    def finish(self):
        self.dialog.task.join(timeout=3)
        self.dialog.poll()
        self.assertFalse(self.dialog.busy)

    def testBusyCancelAndClose(self):
        with patch.object(updates, "latest", return_value=self.release):
            self.dialog.check()
            self.assertFalse(self.dialog.close())
            self.finish()
            self.assertFalse(self.dialog.isVisible())

    def testRateLimitAndCertificateErrorsOfferOfficialReleasesWithoutRetry(self):
        limited = HTTPError(updates.API, 403, "", {"X-RateLimit-Remaining": "0"}, None)
        certificate = URLError(ssl.SSLCertVerificationError("private details"))
        for error, expected in ((limited, "request limit"), (certificate, "certificate")):
            with (
                self.subTest(expected=expected),
                patch.object(updates, "fetch", side_effect=error) as fetch,
                patch.object(updates.QDesktopServices, "openUrl") as openUrl,
            ):
                self.dialog.check()
                self.finish()
                fetch.assert_called_once_with(updates.API)
                self.assertIn(expected, self.dialog.status.text())
                self.assertNotIn("private details", self.dialog.status.text())
                self.assertEqual(self.dialog.action.text(), "Open releases")
                openUrl.assert_not_called()
                self.dialog.action.click()
                openUrl.assert_called_once_with(updates.QUrl(updates.WEB))

    def testCheckRetriesOnceAndAllowsCancellationDuringWait(self):
        def cancelWait(seconds):
            self.dialog.abort.set()
            return True

        unavailable = HTTPError(updates.API, 503, "", {}, None)
        with (
            patch.object(updates, "latest", side_effect=[unavailable, self.release]) as latest,
            patch.object(self.dialog.abort, "wait", return_value=False) as wait,
        ):
            self.dialog.check()
            self.finish()
            self.assertEqual(latest.call_count, 2)
            self.assertIn(VERSION, self.dialog.status.text())
            wait.assert_called_once()
            latest.side_effect = URLError(TimeoutError())
            latest.reset_mock()
            self.dialog.check()
            self.finish()
            self.assertEqual(latest.call_count, 2)
            self.assertIn("timed out", self.dialog.status.text())
            wait.side_effect = cancelWait
            latest.reset_mock()
            self.dialog.check()
            self.finish()
            latest.assert_called_once()
            self.assertFalse(self.dialog.isVisible())

    def testShortDownloadRestartsCleanlyAndHashMismatchStops(self):
        data = package()
        digest = hashlib.sha256(data).hexdigest()
        checksum = f"{digest}  {NAME}\n".encode()
        self.dialog.release = updates.Release(VERSION, URL, len(data), "sha256:" + digest)
        for damaged in (False, True):
            if damaged:
                responses = [BytesIO(checksum), BytesIO(b"x" + data[1:])]
            else:
                responses = [
                    BytesIO(checksum),
                    BytesIO(data[:-1]),
                    BytesIO(checksum),
                    BytesIO(data),
                ]
            with (
                self.subTest(damaged=damaged),
                TemporaryDirectory() as folder,
                patch.object(updates.machine, "ROOT", Path(folder)),
                patch.object(updates, "fetch", side_effect=responses) as fetch,
                patch.object(self.dialog.abort, "wait", return_value=False),
                patch.object(updates, "handoff") as handoff,
            ):
                self.dialog.start()
                self.finish()
                self.assertEqual(fetch.call_count, len(responses))
                if damaged:
                    handoff.assert_not_called()
                    self.assertIn("verification", self.dialog.status.text())
                    self.assertFalse(list(Path(folder).iterdir()))
                else:
                    handoff.assert_called_once()
                    self.assertEqual(list(Path(folder).iterdir()), [self.dialog.stage])

    def testConfirmBeforeDownloadingAndRequireIdle(self):
        with (
            patch.object(updates, "latest", return_value=self.release),
            patch.object(apply, "portable", return_value=True),
            patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel) as ask,
            patch.object(updates, "download", return_value=Path("mock")) as download,
            patch.object(updates, "handoff") as handoff,
        ):
            self.dialog.check()
            self.finish()
            self.host.worker = object()
            self.dialog.install()
            ask.assert_not_called()
            self.host.worker = None
            companion = object()
            self.host.windows.add(companion)
            self.dialog.install()
            ask.assert_not_called()
            self.host.windows.remove(companion)
            self.dialog.install()
            ask.assert_called_once()
            download.assert_not_called()
            ask.return_value = QMessageBox.Yes
            self.dialog.install()
            self.finish()
            download.assert_called_once()
            handoff.assert_called_once()
