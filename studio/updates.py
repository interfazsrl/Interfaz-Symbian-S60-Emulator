"""User-initiated GitHub release checks and verified portable updates."""

import hashlib
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QHBoxLayout, QMessageBox, QProgressBar, QVBoxLayout

import machine

from . import __version__, update_apply
from .design import button, label

REPO = "interfazsrl/Interfaz-Symbian-S60-Emulator"
WEB = "https://github.com/" + REPO + "/releases"
API = "https://api.github.com/repos/" + REPO + "/releases/latest"


class GitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, responseFile, code, messageText, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or url.netloc not in {
            "github.com",
            "api.github.com",
            "release-assets.githubusercontent.com",
            "objects.githubusercontent.com",
        }:
            raise ValueError("Unexpected download location.")
        return super().redirect_request(req, responseFile, code, messageText, headers, newurl)


def fetch(url):
    request = Request(url, headers={"User-Agent": "Interfaz-Symbian-S60-Emulator/" + __version__})
    return build_opener(GitHubRedirect()).open(request, timeout=15)


def updateFailure(error, downloading):
    """Return a short message and whether a second attempt could help."""
    if isinstance(error, HTTPError):
        error.close()
        headers = error.headers or {}
        if error.code == 429 or (
            error.code == 403
            and (headers.get("X-RateLimit-Remaining") == "0" or headers.get("Retry-After"))
        ):
            return "GitHub’s request limit was reached. Try again later.", False
        retry = error.code in (408, 500, 502, 503, 504) and not headers.get("Retry-After")
        return f"GitHub returned HTTP {error.code}.", retry
    reason = error
    if isinstance(error, URLError):
        reason = error.reason
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "Could not verify GitHub’s certificate. Check the system clock.", False
    if isinstance(reason, ssl.SSLError):
        return "Could not establish a secure connection to GitHub.", False
    if isinstance(reason, TimeoutError):
        return "The connection to GitHub timed out.", True
    if isinstance(reason, IncompleteRead):
        return "The download stopped before it finished.", True
    if isinstance(reason, (ConnectionError, socket.gaierror)):
        return "Could not reach GitHub. Check your internet connection.", True
    if isinstance(error, URLError):
        return "Could not reach GitHub. Check your internet connection.", False
    if type(error) is ValueError:
        return str(error), False
    if downloading:
        if isinstance(error, PermissionError):
            return "Cannot write to the emulator folder. Check its permissions.", False
        return "Could not prepare the update.", False
    if isinstance(error, (json.JSONDecodeError, KeyError, TypeError, UnicodeError)):
        return "GitHub returned invalid release information.", False
    return "Could not check for updates.", False


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    size: int
    digest: str


def latest():
    with fetch(API) as response:
        release = json.loads(response.read(2 * 1024**2))
    tag = release["tag_name"]
    if (
        release.get("prerelease")
        or release.get("draft")
        or not re.fullmatch(r"v[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", tag)
    ):
        raise ValueError("Invalid release.")
    version = tag[1:]
    if tuple(map(int, version.split("."))) <= tuple(map(int, __version__.split("."))):
        return None
    name = f"Interfaz-Symbian-S60-Emulator-{version}-win-x64.zip"
    url = f"{WEB}/download/{tag}/{name}"
    assets = {asset["name"]: asset for asset in release["assets"]}
    for suffix in ("", ".sha256"):
        if assets.get(name + suffix, {}).get("browser_download_url") != url + suffix:
            raise ValueError("Missing release files.")
    item = assets[name]
    if not 0 < item["size"] <= 768 * 1024**2:
        raise ValueError("Invalid package size.")
    return Release(version, url, item["size"], item.get("digest") or "")


def download(root, release, cancel, progress):
    with fetch(release.url + ".sha256") as response:
        line = response.read(1024).decode("ascii").strip()
    name = release.url.rsplit("/", 1)[-1]
    if not re.fullmatch(r"[a-fA-F0-9]{64} +" + re.escape(name), line):
        raise ValueError("Invalid release checksum.")
    expected = line[:64].lower()
    if release.digest and release.digest != "sha256:" + expected:
        raise ValueError("Release checksums disagree.")
    stage = Path(tempfile.mkdtemp(dir=root, prefix=update_apply.STAGE_PREFIX))
    try:
        if shutil.disk_usage(stage).free < release.size:
            raise ValueError("Not enough space for the update.")
        digest = hashlib.sha256()
        with fetch(release.url) as response, (stage / "package.zip").open("xb") as archive:
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                if cancel.is_set():
                    raise InterruptedError
                if archive.tell() + len(chunk) > release.size:
                    raise ValueError("Unexpected download size.")
                archive.write(chunk)
                digest.update(chunk)
                progress(min(99, archive.tell() * 100 // release.size))
            if archive.tell() != release.size:
                raise IncompleteRead(b"", release.size - archive.tell())
            if digest.hexdigest() != expected:
                raise ValueError("The download failed verification.")
        progress(100)
        update_apply.extract(stage, release.version, cancel)
        shutil.copyfile(update_apply.__file__, stage / "apply.py")
        return stage
    except Exception:
        shutil.rmtree(stage)
        raise


def handoff(host, stage):
    process = subprocess.Popen(
        [
            stage / "new/runtime/python.exe",
            "-I",
            "-B",
            stage / "apply.py",
            "apply",
            str(os.getpid()),
        ],
        cwd=stage.parent,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    # The helper only starts replacing files once closeEvent accepts and our process exits.
    with process.stdin as gate:
        if host.close():
            gate.write(b"install\n")
            return True
        return False


def canInstall(host):
    return not host.worker and all(other is host for other in host.windows)


class UpdateDialog(QDialog):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.setWindowTitle("Check for updates")
        self.setMinimumWidth(396)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(14)
        layout.addWidget(label("Interfaz v" + __version__, "title"))
        self.status = label("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(8)
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)
        row = QHBoxLayout()
        row.addStretch()
        self.dismiss = button("Close", self.reject)
        self.action = button("Install and restart", self.install, "primary")
        row.addWidget(self.dismiss)
        row.addWidget(self.action)
        layout.addLayout(row)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.task = None
        self.abort = threading.Event()

    @property
    def busy(self):
        return self.task is not None

    def cancel(self):
        if self.busy:
            self.abort.set()
            self.status.setText("Cancelling…")

    def reject(self):
        if self.busy:
            self.cancel()
        else:
            super().reject()

    def closeEvent(self, event):
        if self.busy:
            self.cancel()
            event.ignore()
        else:
            super().closeEvent(event)

    def check(self):
        self.show()
        self.raise_()
        self.activateWindow()
        if not self.busy:
            self.release = None
            self.start()

    def start(self):
        self.abort.clear()
        self.percent = 0
        self.error = self.stage = None
        if self.release:
            self.status.setText("Downloading…")
        else:
            self.status.setText("Checking for updates…")
        self.action.hide()
        self.dismiss.setText("Cancel")
        if self.release:
            self.progress.setRange(0, 100)
        else:
            self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.progress.show()
        self.task = threading.Thread(target=self.run)
        self.task.start()
        self.timer.start(100)

    def recordDownloadProgress(self, value):
        self.percent = value

    def run(self):
        for attempt in range(2):
            try:
                if self.release:
                    self.stage = download(
                        machine.ROOT, self.release, self.abort, self.recordDownloadProgress
                    )
                else:
                    self.release = latest()
                return
            except Exception as error:
                message, retry = updateFailure(error, self.release is not None)
                if attempt == 1 or not retry:
                    self.error = message
                    return
                self.percent = 0
                if self.abort.wait(1):
                    return

    def poll(self):
        if self.task.is_alive():
            if self.percent == 100:
                self.status.setText("Preparing update…")
                self.progress.setRange(0, 0)
            elif self.release:
                self.progress.setValue(self.percent)
            return
        self.timer.stop()
        self.task = None
        self.dismiss.setText("Close")
        self.progress.hide()
        if self.abort.is_set():
            if self.stage:
                shutil.rmtree(self.stage)
            self.reject()
        elif self.error:
            self.status.setText(self.error)
            self.action.setText("Open releases")
            self.action.show()
        elif self.stage:
            if canInstall(self.host):
                try:
                    if not handoff(self.host, self.stage):
                        self.status.setText("Update cancelled.")
                    return
                except OSError:
                    self.status.setText("Could not start the installer.")
            else:
                self.status.setText("Stop all phones and close extra windows first.")
            shutil.rmtree(self.stage)
        elif self.release:
            self.status.setText(f"Version {self.release.version} is available.")
            self.auto = sys.platform == "win32" and update_apply.portable(machine.ROOT)
            if self.auto:
                self.action.setText("Install and restart")
            else:
                self.action.setText("Open release")
            self.action.show()
        else:
            self.status.setText("You have the latest version.")
        self.adjustSize()

    def install(self):
        if self.error:
            QDesktopServices.openUrl(QUrl(WEB))
            return
        if not self.auto:
            QDesktopServices.openUrl(QUrl(WEB + "/tag/v" + self.release.version))
            return
        if not canInstall(self.host):
            self.status.setText("Stop all phones and close extra windows first.")
            return
        if (
            QMessageBox.question(
                self,
                "Update emulator",
                f"Install v{self.release.version} and restart?",
                QMessageBox.Yes | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            == QMessageBox.Yes
        ):
            self.start()
