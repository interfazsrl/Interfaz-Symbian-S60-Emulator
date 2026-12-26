"""Delete a stopped firmware instance while keeping the model and all skins."""

import json
import re
import shlex
import zipfile
from dataclasses import dataclass
from io import BytesIO

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QProgressBar, QVBoxLayout

from . import devices, variants
from .card_transfer import _LIST_BOOTSTRAP
from .design import button, label
from .runner import connect


@dataclass(frozen=True)
class Selection:
    phone: devices.Phone
    version: str
    model: str
    instance: str
    manifest: bytes


def readSelection(phone):
    """Do not use the normal fallback to stock firmware for a destructive action."""
    state = phone.state
    if not phone.engine or state.is_symlink() or state.parent.is_symlink():
        raise ValueError("Invalid phone profile.")
    if state.parent.is_junction() or not state.is_file() or state.stat().st_size > 65536:
        raise ValueError("Missing or invalid phone profile.")
    manifest = state.read_bytes()
    record = json.loads(manifest)
    if not isinstance(record, dict) or record.get("model") != phone.engine:
        raise ValueError("The firmware does not belong to this phone.")
    version = record.get("firmware")
    variant = record.get("variant", "")
    if not isinstance(version, str) or len(version) > 42 or not variants.VERSION.fullmatch(version):
        raise ValueError("Invalid firmware version.")
    if not isinstance(variant, str) or not re.fullmatch(r"(?:[a-f0-9]{12})?", variant):
        raise ValueError("Invalid firmware variant.")
    if not variant and (phone.template or version != phone.version):
        raise ValueError("Cannot verify the firmware variant.")
    model, instance = variants.route(phone, version, variant)
    if phone.legacy and variant:
        # Legacy clones use the template's prefix. Refuse ambiguous shared state.
        for other in devices.PHONES:
            if other.profileId == phone.profileId or other.engine != phone.engine:
                continue
            if other.state.is_file():
                peer = json.loads(other.state.read_bytes())
                if not isinstance(peer, dict) or peer.get("variant") == variant:
                    raise ValueError("Cannot isolate this phone from another profile.")
    return Selection(phone, version, model, instance, manifest)


def helperBundle():
    content = BytesIO()
    with zipfile.ZipFile(content, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(devices.ROOT / "studio_delete.py", "__main__.py")
        for module in ("studio_delete_legacy.py", "studio_delete_modern.py"):
            archive.write(devices.ROOT / module, module)
    return content.getvalue()


def removeSelected(connection, selected):
    if readSelection(selected.phone) != selected:
        raise ValueError("The phone changed. Select it again.")
    scripts = helperBundle()
    request = {"model": selected.model, "instance": selected.instance, "version": selected.version}
    if selected.phone.template:
        request["customCode"] = selected.phone.code
    command = shlex.join(["python3", "-B", "-c", _LIST_BOOTSTRAP])
    inputStream, outputStream, errorStream = connection.exec_command(
        "cd engine && " + command, timeout=180
    )
    inputStream.write(str(len(scripts)).encode("ascii") + b"\n")
    inputStream.write(scripts)
    inputStream.write(json.dumps(request).encode("ascii") + b"\n")
    inputStream.channel.shutdown_write()
    output = outputStream.read()
    if outputStream.channel.recv_exit_status():
        raise RuntimeError("The engine could not verify the phone files.")
    result = json.loads(output)
    if isinstance(result, dict) and result.get("error"):
        raise ValueError(result["error"])
    if result != {"removed": selected.instance, "model": selected.model}:
        raise RuntimeError("The engine did not confirm deletion.")
    if readSelection(selected.phone) != selected:
        raise ValueError("The selected firmware changed. The new profile was kept.")
    selected.phone.state.unlink()


class RemovalJob(QThread):
    failed = Signal(str)

    def __init__(self, parent, selected):
        super().__init__(parent)
        self.selected = selected
        self.removed = False

    def run(self):
        try:
            with connect() as connection:
                removeSelected(connection, self.selected)
            self.removed = True
        except Exception as error:
            self.failed.emit(str(error) or "The engine did not confirm deletion.")


class RemovalDialog(QDialog):
    def __init__(self, host, selected):
        super().__init__(host)
        self.host = host
        self.selected = selected
        self.job = None
        self.setWindowTitle("Delete virtual phone")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        phone = selected.phone
        layout.addWidget(label(phone.displayName, "title"))
        layout.addWidget(label(f"{phone.code}   /   {selected.version}", "kicker"))
        warning = label(
            "Permanently delete this firmware instance, including its apps, "
            "files and memory cards? The model and skins will stay."
        )
        warning.setWordWrap(True)
        layout.addWidget(warning)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.status = label("", "saved")
        self.status.setWordWrap(True)
        self.status.hide()
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        actions.addStretch()
        self.cancel = button("Cancel", self.reject)
        self.cancel.setDefault(True)
        self.remove = button("Delete", self.begin, "primary")
        self.remove.setAutoDefault(False)
        actions.addWidget(self.cancel)
        actions.addWidget(self.remove)
        layout.addLayout(actions)
        self.cancel.setFocus()

    def begin(self):
        if self.job or self.host.phone != self.selected.phone:
            return
        if not available(self.host):
            self.showError("Stop the phone and close its tools first.")
            return
        self.host.used = True
        self.cancel.setEnabled(False)
        self.remove.setEnabled(False)
        self.progress.show()
        self.job = RemovalJob(self, self.selected)
        self.job.failed.connect(self.showError)
        self.job.finished.connect(self.finishedRemoval)
        self.job.start()

    def showError(self, message):
        self.status.setText(message)
        self.status.show()

    def finishedRemoval(self):
        removed = self.job.removed
        self.job.deleteLater()
        self.job = None
        if not removed:
            self.progress.hide()
            self.cancel.setEnabled(True)
            self.cancel.setText("Close")
            self.cancel.setFocus()
        else:
            self.accept()

    def reject(self):
        if not self.job:
            super().reject()


def available(host):
    from .package_dialog import busyInstaller

    if host.worker or host.profileError is not None or not host.phone.state.is_file():
        return False
    if busyInstaller(host):
        return False
    for window in list(host.windows):
        if window.workspace.updater and window.workspace.updater.busy:
            return False
        if window.phone.profileId != host.phone.profileId:
            continue
        if window.worker or getattr(window, "phoneFilesWindow", None):
            return False
        for dialog in window.workspace.dialogs.values():
            if getattr(dialog, "busy", False):
                return False
    return True
