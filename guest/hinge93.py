"""Synchronize the N93 virtual hinge with Symbian's startup hardware state."""

import threading


class Hinge:
    # WSINI hardware states for the three poses. The RM-55 input driver starts
    # translating directions by a quarter turn when Startup enters state 212.
    # This translation survives changes to the screen mode, even back to Open.
    states = {"f14": 0, "f13": 1, "f17": 2}
    directions = {"up": "right", "right": "down", "down": "left", "left": "up"}

    def __init__(self, client):
        self.client = client
        self.target = "f14"
        self.actual = 0
        self.started = False
        self.held = {}
        self.lock = threading.Lock()

    def _send(self, code, down):
        self.client.call({"op": "keyev", "keys": [code], "down": down}, 4)

    def key(self, code, down):
        with self.lock:
            if down:
                if code in self.states:
                    self.target = code
                if self.started:
                    mapped = self.directions.get(code, code)
                else:
                    mapped = code
                mapped = self.held.setdefault(code, mapped)
            else:
                mapped = self.held.pop(code, code)
            self._send(mapped, down)

    def _sync(self):
        if self.actual != self.states[self.target] and self.target not in self.held:
            self._send(self.target, True)
            self._send(self.target, False)

    def observe(self, line):
        # Use the same startup P&S events as Qembian's boot monitor. A
        # first boot can wait indefinitely at the time and date questions.
        with self.lock:
            if b" sets 101f8766/41 = 213" in line:
                self._sync()
            elif b" sets 101f8766/41 = 212" in line:
                self.started = True
            elif b" sets 101f8773/8 = " in line:
                value = line.split()[-1]
                if value in (b"0", b"1", b"2"):
                    self.actual = int(value)
                    if self.started:
                        self._sync()
            elif b" sets 101f8766/41 = 203" in line:
                self.started = True
                self._sync()
                return True
        return False

    def monitor(self, path, done):
        # The daemon creates a new serial stream for every boot. Stop
        # watching at idle so applications can request their own layout.
        while not path.exists():
            if done.wait(0.1):
                return
        with path.open("rb") as stream:
            partial = b""
            while not done.is_set():
                chunk = stream.read(65536)
                if not chunk:
                    done.wait(0.08)
                    continue
                *lines, partial = (partial + chunk).split(b"\n")
                for line in lines:
                    if b"SYBPROP:" in line and self.observe(line):
                        return
