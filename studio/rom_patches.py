"""Developer Options dialog for offline RomPatcher+ patch variants."""
from functools import lru_cache
from io import BytesIO
import json
import shlex
import zipfile

from PySide6.QtCore import QThread, Qt
from PySide6.QtWidgets import QMessageBox

from .card_transfer import _LIST_BOOTSTRAP
from .design import button, label
from .devices import DATA, ROOT
from .developer import Tool
from .runner import connect
from .variants import active, route
from studio_rom_patches import INSTALLSERVER_ASSETS


@lru_cache(maxsize=1)
def _bundle():
    content = BytesIO()
    with zipfile.ZipFile(content, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(ROOT / "studio_rom_patches.py", "__main__.py")
        for asset in INSTALLSERVER_ASSETS.values():
            path = DATA / "rompatcher" / asset["file"]
            if path.is_file() and not path.is_symlink():
                archive.write(path, "data/" + asset["file"])
    return content.getvalue()


def invoke(ssh, request):
    scripts = _bundle()
    message = str(len(scripts)).encode() + b"\n" + scripts + json.dumps(request).encode("ascii") + b"\n"
    command = shlex.join(["python3", "-B", "-c", _LIST_BOOTSTRAP])
    stdin, out, err = ssh.exec_command("cd engine && " + command, timeout=3600)
    stdin.write(message)
    stdin.channel.shutdown_write()
    raw = out.read()
    if out.channel.recv_exit_status():
        lines = err.read().decode(errors="replace").strip().splitlines()
        raise RuntimeError(lines[-1] if lines else "Could not read the offline ROM patch state.")
    lines = raw.decode(errors="replace").splitlines()
    if not lines:
        raise RuntimeError("The engine returned no result for the offline ROM patch request.")
    try:
        response = json.loads(lines[-1])
    except ValueError as error:
        raise RuntimeError("The engine returned an invalid offline ROM patch result.") from error
    if not response.get("ok"):
        raise ValueError(response.get("error") or "Offline ROM patch operation failed.")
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
        self.explanation = label(
            "InstallServer is placed as a verified replacement on the internal C: drive "
            "and Open4All is applied to a separate ROM variant while the phone is stopped. "
            "The imported firmware and original ROM stay untouched. No antivirus, quarantine "
            "or runtime patcher is required.",
            "saved")
        self.explanation.setWordWrap(True)
        self.body.addWidget(self.explanation)
        self.summary = label("Checking the selected phone...", "title")
        self.body.addWidget(self.summary)
        self.detail = label("", "saved")
        self.detail.setWordWrap(True)
        self.body.addWidget(self.detail)
        self.grid = self.table(["Patch", "State", "Details"])
        self.refresh_button = button("Refresh", self.refresh)
        self.restore_button = button("Restore original ROM", self.restore)
        self.apply_button = button("Apply offline patches", self.apply, "primary")
        self.footer(self.refresh_button, self.restore_button, self.apply_button)
        self._sync_buttons()

    def bind(self, worker):
        changed = worker is not self.worker
        super().bind(worker)
        if not hasattr(self, "apply_button"):
            return
        if worker is not None:
            self._show_running()
        elif (changed or not self.data) and not self.busy:
            self.refresh()
        self._sync_buttons()

    def closeEvent(self, event):
        if self.busy:
            QMessageBox.information(self, "Offline ROM patches",
                                    "Wait for the current ROM operation to finish.")
            event.ignore()
            return
        super().closeEvent(event)

    def _show_running(self):
        self.status.setText("Running")
        self.detail.setText("Stop the phone to apply or restore offline patches.")
        self.summary.setText(self.host.phone.display_name)
        self.grid.clear()
        self._sync_buttons()

    def _request(self, operation):
        version, variant = active(self.host.phone)
        engine, instance = route(self.host.phone, version, variant)
        return {"op": operation, "engine": engine, "instance": instance,
                "edition": self.host.phone.edition}

    def _start(self, operation, message):
        if self.busy:
            return
        request = self.request = self._request(operation)
        self.busy = True
        self.status.setText(message)
        self._sync_buttons()
        job = self.job = PatchJob(self, request)
        job.finished.connect(self._finished)
        job.start()

    def refresh(self):
        if self.worker is not None or self.busy:
            self._sync_buttons()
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
            self.grid.clear()
        elif job.result is not None:
            self._render(job.result)
        self._sync_buttons()

    def _sync_buttons(self):
        if not hasattr(self, "apply_button"):
            return
        running = self.worker is not None
        data = self.data
        eligible = bool(data.get("eligible"))
        applied = bool(data.get("applied"))
        ready = not running and not self.busy
        self.refresh_button.setEnabled(not self.busy)
        self.apply_button.setEnabled(ready and eligible and not applied and not data.get("needs_build"))
        self.restore_button.setEnabled(ready and applied)
        if running:
            self.apply_button.setToolTip("Stop the phone first.")
            self.restore_button.setToolTip("Stop the phone first.")
        elif not eligible:
            tip = data.get("reason", "This profile is not supported.")
            self.apply_button.setToolTip(tip)
            self.restore_button.setToolTip(tip)
        elif data.get("needs_build"):
            self.apply_button.setToolTip(data.get("reason", "Start the phone once first."))
        else:
            self.apply_button.setToolTip("Apply both patches to a separate ROM variant.")
            self.restore_button.setToolTip("Switch the selected phone back to its original ROM.")

    def _render(self, data):
        self.data = data
        phone = self.host.phone
        self.summary.setText(phone.display_name + "  /  " + (data.get("edition") or phone.edition))
        self.grid.clear()
        if not data.get("eligible"):
            self.status.setText("Unsupported")
            self.detail.setText(data.get("reason") or "This profile is not supported.")
            return
        applied = bool(data.get("applied"))
        if applied:
            self.status.setText("Applied")
            self.detail.setText("InstallServer is active on C: and the patched ROM variant is selected. "
                                "The imported firmware is unchanged. Restore original ROM switches both back.")
            rows = data.get("patches") or [
                {"name": data.get("installserver", "InstallServer"), "state": "Applied", "detail": ""},
                {"name": data.get("open4all", "Open4All"), "state": "Applied", "detail": ""},
            ]
        elif data.get("needs_build"):
            self.status.setText("Not ready")
            self.detail.setText(data.get("reason") or "Start the phone once to build the original ROM.")
            rows = [
                {"name": data.get("installserver", "InstallServer"), "state": "Not applied", "detail": ""},
                {"name": data.get("open4all", "Open4All"), "state": "Not applied", "detail": ""},
            ]
        else:
            self.status.setText("Not applied")
            self.detail.setText("The original ROM is active. Apply builds a separate patched variant; "
                                "no antivirus or quarantine step is needed.")
            rows = [
                {"name": data.get("installserver", "InstallServer"), "state": "Ready", "detail": "Waits for Apply"},
                {"name": data.get("open4all", "Open4All"), "state": "Ready", "detail": "Waits for Apply"},
            ]
        from PySide6.QtWidgets import QTreeWidgetItem
        for row in rows:
            QTreeWidgetItem(self.grid, [str(row.get("name", "")), str(row.get("state", "")),
                                        str(row.get("detail", ""))])
        self._sync_buttons()
