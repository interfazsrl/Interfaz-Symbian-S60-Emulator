"""Read the current phone's serial output and expose fixed QMP debugger operations."""

import re
import threading


class DebugPort:
    def __init__(self, folder, done, notify, command):
        self.folder, self.done, self.notify, self.command = folder, done, notify, command
        self.watching = threading.Event()
        self.paused = False
        self.position = None
        self.partial = b""
        self.thread = None
        self.baseline = 0

    def handle(self, operation):
        if operation == "open":
            try:
                self.baseline = self.logPath().stat().st_size
            except OSError:
                self.baseline = 0
            if self.thread is None:
                self.thread = threading.Thread(target=self._tail, daemon=True)
                self.thread.start()
            self.watching.set()
        elif operation == "close":
            self.watching.clear()
            if self.paused:
                self.handle("resume")
        elif operation in ("pause", "resume", "registers"):
            try:
                if operation == "registers":
                    text = self.command("human-monitor-command", {"command-line": "info registers"})
                    self.notify("debug-lines", str(text or "No register data.").splitlines()[:64])
                else:
                    if operation == "pause":
                        self.command("stop", {})
                    else:
                        self.command("cont", {})
                    self.paused = operation == "pause"
            except Exception:
                self.notify("debug-lines", ["Debugger operation failed: " + operation])
            self.notify("debug-paused", self.paused)

    def logPath(self):
        path = self.folder / "serial.log"
        if not path.exists():
            path = self.folder / "serial"  # EKA1 names its first UART without an extension.
        return path

    def read(self):
        path = self.logPath()
        with path.open("rb") as stream:
            end = stream.seek(0, 2)
            if self.position is None or self.position > end or end - self.position > 65536:
                self.position = max(0, end - 8192)
                self.partial = b""
            stream.seek(self.position)
            chunk = stream.read(4096)
            self.position = self.position + len(chunk)
        if chunk:
            start = self.position - len(chunk) - len(self.partial)
            parts = (self.partial + chunk).split(b"\n")
            self.partial = parts.pop()[-2048:]
            lines = [
                logLine[:2048].decode("utf-8", errors="replace").rstrip("\r")
                for logLine in parts
                if logLine.strip()
            ]
            if lines and self.watching.is_set():
                self.notify("debug-lines", lines[-256:])
                # Ignore older panics in the initial log tail, including a split line.
                for part in parts:
                    if start >= self.baseline and re.match(
                        rb"^(?:\d+\.\d+ )?Thread \S+ Panic \S+", part
                    ):
                        self.notify("debug-panic", True)
                        break
                    start = start + (len(part) + 1)

    def _tail(self):
        while not self.done.is_set():
            if not self.watching.wait(0.5):
                self.position = None
                continue
            try:
                self.read()
            except OSError:
                pass
            self.done.wait(0.2)
