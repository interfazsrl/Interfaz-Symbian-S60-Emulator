"""Developer Options dialog for offline RomPatcher+ patch variants."""

import json
import shlex
import zipfile
from functools import lru_cache
from io import BytesIO

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QMessageBox, QTreeWidgetItem

from studio_rom_patches import EDITION_RULES, INSTALLSERVER_ASSETS, INSTALLSERVER_MODELS

from .card_transfer import _LIST_BOOTSTRAP
from .design import button, label
from .developer import Tool
from .devices import DATA, ROOT
from .runner import connect
from .variants import active, route


def supportsOfflinePatches(phone):
    baseEngine = phone.engine.partition("@")[0]
    return phone.edition in EDITION_RULES and baseEngine in INSTALLSERVER_MODELS


def assetDirectory():
    packaged = ROOT / "assets" / "rompatcher"
    if packaged.is_dir():
        return packaged
    return DATA / "rompatcher"


@lru_cache(maxsize=1)
def _bundle():
    content = BytesIO()
    with zipfile.ZipFile(content, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(ROOT / "studio_rom_patches.py", "__main__.py")
        for asset in INSTALLSERVER_ASSETS.values():
            path = assetDirectory() / asset["file"]
            if path.is_file() and not path.is_symlink():
                archive.write(path, "data/" + asset["file"])
    return content.getvalue()


def invoke(ssh, request):
    scripts = _bundle()
    bundleSize = str(len(scripts)).encode()
    requestData = json.dumps(request).encode("ascii")
    message = bundleSize + b"\n" + scripts + requestData + b"\n"
    command = shlex.join(["python3", "-B", "-c", _LIST_BOOTSTRAP])
    inputStream, outputStream, errorStream = ssh.exec_command(
        "cd engine && " + command, timeout=3600
    )
    inputStream.write(message)
    inputStream.channel.shutdown_write()
    output = outputStream.read()
    if outputStream.channel.recv_exit_status():
        errorLines = errorStream.read().decode(errors="replace").strip().splitlines()
        if errorLines:
            raise RuntimeError(errorLines[-1])
        raise RuntimeError("Could not read the offline ROM patch state.")

    # Build messages can precede the final JSON response.
    outputLines = output.decode(errors="replace").splitlines()
    if not outputLines:
        raise RuntimeError("The engine returned no result for the offline ROM patch request.")
    try:
        response = json.loads(outputLines[-1])
    except ValueError as error:
        raise RuntimeError("The engine returned an invalid offline ROM patch result.") from error
    if not response.get("ok"):
        errorMessage = response.get("error")
        if not errorMessage:
            errorMessage = "Offline ROM patch operation failed."
        raise ValueError(errorMessage)
    return response["result"]


class PatchJob(QThread):
    def __init__(self, parent, request):
        super().__init__(parent)
        self.request = request
        self.result = None
        self.error = None

    def run(self):
        try:
            with connect() as ssh:
                self.result = invoke(ssh, self.request)
        except Exception as error:
            self.error = str(error).split("\n", 1)[0][:400]


class RomPatcherDialog(Tool):
    """One stopped phone, one isolated patched ROM variant, one-click restore."""

    def __init__(self, host):
        super().__init__(host, "Offline ROM patches")
        self.resize(790, 360)
        self.job = None
        self.busy = False
        self.data = {}
        self.request = None
        self.summary = label(host.phone.edition)
        self.body.addWidget(self.summary)
        self.detail = label("", "saved")
        self.detail.setWordWrap(True)
        self.detail.hide()
        self.body.addWidget(self.detail)
        self.grid = self.table(["Patch", "State", "Details"])
        self.refreshButton = button("Refresh", self.refresh)
        self.restoreButton = button("Restore original ROM", self.restore)
        self.applyButton = button("Apply offline patches", self.apply, "primary")
        self.footer(self.refreshButton, self.restoreButton, self.applyButton)
        self._syncButtons()

    def bind(self, worker):
        workerChanged = worker is not self.worker
        super().bind(worker)
        if not hasattr(self, "applyButton"):
            return
        if worker is not None:
            self._showRunning()
        elif (workerChanged or not self.data) and not self.busy:
            self.refresh()
        self._syncButtons()

    def closeEvent(self, event):
        if self.busy:
            QMessageBox.information(
                self, "Offline ROM patches", "Wait for the current ROM operation to finish."
            )
            event.ignore()
            return
        super().closeEvent(event)

    def _showRunning(self):
        self.status.setText("Running")
        self.detail.setText("")
        self.detail.hide()
        self.summary.setText(self.host.phone.edition)
        self.grid.clear()
        self._syncButtons()

    def _request(self, operation):
        version, variant = active(self.host.phone)
        engine, instance = route(self.host.phone, version, variant)
        return {
            "op": operation,
            "engine": engine,
            "instance": instance,
            "edition": self.host.phone.edition,
        }

    def _start(self, operation, message):
        if self.busy:
            return
        self.request = self._request(operation)
        self.busy = True
        self.status.setText(message)
        self.detail.setText("")
        self.detail.hide()
        self._syncButtons()
        self.job = PatchJob(self, self.request)
        self.job.finished.connect(self._finished)
        self.job.start()

    def refresh(self):
        if self.worker is not None or self.busy:
            self._syncButtons()
            return
        self._start("status", "Reading ROM patch state...")

    def apply(self):
        if self.worker is None:
            self._start("apply", "Preparing the patched ROM variant...")

    def restore(self):
        if self.worker is None:
            self._start("restore", "Restoring the original ROM...")

    def _finished(self):
        job = self.sender()
        if job is not self.job:
            return
        self.job = None
        self.busy = False
        job.deleteLater()
        if job.error:
            self.status.setText("Unavailable")
            self.detail.setText(job.error)
            self.detail.show()
            self.grid.clear()
        elif job.result is not None:
            self._render(job.result)
        self._syncButtons()

    def _syncButtons(self):
        if not hasattr(self, "applyButton"):
            return
        phoneRunning = self.worker is not None
        data = self.data
        eligible = bool(data.get("eligible"))
        applied = bool(data.get("applied"))
        ready = not phoneRunning and not self.busy
        self.refreshButton.setEnabled(not self.busy)
        self.applyButton.setEnabled(
            ready and eligible and not applied and not data.get("needs_build")
        )
        self.restoreButton.setEnabled(ready and applied)
        if phoneRunning:
            self.applyButton.setToolTip("Stop the phone first.")
            self.restoreButton.setToolTip("Stop the phone first.")
        elif not eligible:
            reason = data.get("reason", "This profile is not supported.")
            self.applyButton.setToolTip(reason)
            self.restoreButton.setToolTip(reason)
        elif data.get("needs_build"):
            self.applyButton.setToolTip(data.get("reason", "Start the phone once first."))
        else:
            if data.get("installserver_available", True):
                self.applyButton.setToolTip("Apply both patches to a separate ROM variant.")
            else:
                self.applyButton.setToolTip(
                    "Apply Open4All only. InstallServer is not included in this copy."
                )
            self.restoreButton.setToolTip("Switch the selected phone back to its original ROM.")
        if eligible and not applied and not data.get("needs_build"):
            if data.get("installserver_available", True):
                self.applyButton.setText("Apply offline patches")
            else:
                self.applyButton.setText("Apply Open4All")
        else:
            self.applyButton.setText("Apply offline patches")

    def _render(self, data):
        self.data = data
        phone = self.host.phone
        edition = data.get("edition")
        if not edition:
            edition = phone.edition
        self.summary.setText(edition)
        self.grid.clear()
        if not data.get("eligible"):
            self.status.setText("Unsupported")
            reason = data.get("reason")
            if not reason:
                reason = "This profile is not supported."
            self.detail.setText(reason)
            self.detail.show()
            return
        applied = bool(data.get("applied"))
        if applied:
            self.status.setText("Applied")
            self.detail.setText("")
            self.detail.hide()
            rows = data.get("patches")
            if not rows:
                rows = [
                    {
                        "name": data.get("installserver", "InstallServer"),
                        "state": "Applied",
                        "detail": "",
                    },
                    {"name": data.get("open4all", "Open4All"), "state": "Applied", "detail": ""},
                ]
        elif data.get("needs_build"):
            self.status.setText("Not ready")
            reason = data.get("reason")
            if not reason:
                reason = "Start the phone once to build the original ROM."
            self.detail.setText(reason)
            self.detail.show()
            installServerRow = {
                "name": data.get("installserver", "InstallServer"),
                "state": "Not applied",
                "detail": "",
            }
            if not data.get("installserver_available", True):
                installServerRow["state"] = "Unavailable"
                installServerRow["detail"] = data.get("installserver_reason", "")
            rows = [
                installServerRow,
                {"name": data.get("open4all", "Open4All"), "state": "Not applied", "detail": ""},
            ]
        else:
            self.status.setText("Not applied")
            self.detail.setText("")
            self.detail.hide()
            if data.get("installserver_available", True):
                installServerRow = {
                    "name": data.get("installserver", "InstallServer"),
                    "state": "Ready",
                    "detail": "Waits for Apply",
                }
            else:
                installServerRow = {
                    "name": data.get("installserver", "InstallServer"),
                    "state": "Unavailable",
                    "detail": data.get("installserver_reason", "Not included in this copy."),
                }
            rows = [
                installServerRow,
                {
                    "name": data.get("open4all", "Open4All"),
                    "state": "Ready",
                    "detail": "Waits for Apply",
                },
            ]
        for row in rows:
            QTreeWidgetItem(
                self.grid,
                [str(row.get("name", "")), str(row.get("state", "")), str(row.get("detail", ""))],
            )
        self._syncButtons()
