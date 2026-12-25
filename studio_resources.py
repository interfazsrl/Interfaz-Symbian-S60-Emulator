"""Live per-phone accounting and CPU controls inside the Linux appliance."""

import json
import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path

PROC = Path("/proc")
CGROUP = Path("/sys/fs/cgroup")
WEIGHT = {"low": 25, "normal": 100, "high": 400}
DEFAULT = (0, "normal")
if hasattr(os, "sysconf"):
    TICKS = os.sysconf("SC_CLK_TCK")
else:
    TICKS = 100
ERRORS = (
    OSError,
    ValueError,
    RuntimeError,
    TypeError,
    KeyError,
    IndexError,
    AttributeError,
    ArithmeticError,
    subprocess.SubprocessError,
)


def _counters(path):
    return {
        key.rstrip(":"): int(value)
        for key, value, *_ in (line.split() for line in path.read_text().splitlines())
    }


def _instance(name, status):
    """Resolve the PID from this daemon, never from a global process search."""
    if not re.fullmatch(r"s[a-z0-9]{1,80}", name):
        raise ValueError("Invalid phone instance.")
    if "qemu_pid" in status:
        pid = status["qemu_pid"]
        socket = Path.cwd() / "build/instances" / name / "qmp.sock"
    else:
        folder = Path.cwd() / "build/ngage" / ("sess-phone-" + name)
        pid = int((folder / "qemu.pid").read_text())
        socket = folder / "qmp"
    if type(pid) is not int or pid <= 1:
        raise ValueError("Waiting for the phone.")
    proc = PROC / str(pid)
    argv = (proc / "cmdline").read_bytes().split(b"\0")
    expected = os.fsencode("unix:" + str(socket))
    if (
        (hasattr(os, "getuid") and proc.stat().st_uid != os.getuid())
        or not Path(os.fsdecode(argv[0])).name.startswith("qemu-")
        or not any(
            optionName == b"-qmp" and optionValue.partition(b",")[0] == expected
            for optionName, optionValue in zip(argv, argv[1:])
        )
    ):
        raise ValueError("Waiting for the phone.")
    stat = (proc / "stat").read_text().rsplit(")", 1)[1].split()
    return proc, int(stat[19]), int(stat[11]) + int(stat[12])


def _bus(method, *args):
    # Only the appliance's service manager can move the phone out of the
    # login scope. The unit is transient and disappears when QEMU exits.
    subprocess.run(
        [
            "/usr/bin/sudo",
            "-n",
            "/usr/bin/busctl",
            "--timeout=3s",
            "call",
            "org.freedesktop.systemd1",
            "/org/freedesktop/systemd1",
            "org.freedesktop.systemd1.Manager",
            method,
            *args,
        ],
        check=True,
        timeout=4,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


def _group(proc):
    entry = next(
        (
            groupLine[3:]
            for groupLine in (proc / "cgroup").read_text().splitlines()
            if groupLine.startswith("0::/")
        ),
        "",
    )
    if not entry or ".." in Path(entry).parts:
        raise RuntimeError("No CPU controller.")
    return CGROUP / entry.lstrip("/")


def _control(proc, birth, cpu, priority):
    """Apply a share of one core and a relative weight, then verify both."""
    scope = f"interfaz-phone-{proc.name}-{birth}.scope"
    group = _group(proc)
    if group.name != scope and (cpu, priority) == DEFAULT:
        return
    if int((proc / "stat").read_text().rsplit(")", 1)[1].split()[19]) != birth:
        raise RuntimeError("Phone process has changed.")
    if cpu:
        quotaMicroseconds = cpu * 10000
    else:
        quotaMicroseconds = 2**64 - 1
    properties = (
        "CPUQuotaPerSecUSec",
        "t",
        str(quotaMicroseconds),
        "CPUQuotaPeriodUSec",
        "t",
        "20000",
        "CPUWeight",
        "t",
        str(WEIGHT[priority]),
    )
    if group.name != scope:
        _bus(
            "StartTransientUnit",
            "ssa(sv)a(sa(sv))",
            scope,
            "fail",
            "4",
            "PIDs",
            "au",
            "1",
            proc.name,
            *properties,
            "0",
        )
    else:
        _bus("SetUnitProperties", "sba(sv)", scope, "true", "3", *properties)
    for _ in range(25):
        group = _group(proc)
        if group.name == scope and (group / "cpu.max").exists():
            quota, period = (group / "cpu.max").read_text().split()
            weight = int((group / "cpu.weight").read_text())
            quotaMatches = False
            if weight == WEIGHT[priority]:
                if not cpu:
                    quotaMatches = quota == "max"
                else:
                    quotaMatches = quota != "max" and round(int(quota) * 100 / int(period)) == cpu
            if quotaMatches:
                return
        time.sleep(0.04)
    raise RuntimeError("CPU settings were not confirmed.")


class _Usage:
    def __init__(self):
        self.previous = None

    def sample(self, proc, birth, ticks):
        now = time.monotonic()
        mem = _counters(PROC / "meminfo")
        ioCounters = _counters(proc / "io")
        cpu = [
            int(cpuField) for cpuField in (PROC / "stat").read_text().splitlines()[0].split()[1:9]
        ]
        idle = cpu[3] + cpu[4]
        pages = int((proc / "statm").read_text().split()[1])
        if hasattr(os, "sysconf"):
            pageSize = os.sysconf("SC_PAGE_SIZE")
        else:
            pageSize = 4096
        values = dict(
            engine_total_mb=mem["MemTotal"] / 1024,
            engine_used_mb=(mem["MemTotal"] - mem["MemAvailable"]) / 1024,
            rss_mb=pages * pageSize / 1048576,
        )
        if self.previous and self.previous[0] == (proc, birth):
            _, when, prevTicks, prevIo, total, prevIdle = self.previous
            elapsed = now - when
            delta = sum(cpu) - total
            if delta > 0:
                values["engine_cpu_pct"] = 100 * (1 - (idle - prevIdle) / delta)
            if elapsed > 0:
                values["cpu_pct"] = 100 * max(0, ticks - prevTicks) / TICKS / elapsed
                for operation in ("read", "write"):
                    key = operation + "_bytes"
                    values[operation + "_bps"] = max(0, ioCounters[key] - prevIo[key]) / elapsed
        self.previous = (proc, birth), now, ticks, ioCounters, sum(cpu), idle
        return values


def _number(value):
    if isinstance(value, str):
        return int(value, 0)
    else:
        return int(value)


def _agent(client, commandArguments, *args):
    reply = client.call(dict(op="agent", cmd=commandArguments, args=list(args), timeout=2), 3)
    if not reply.get("ok"):
        raise RuntimeError("Phone agent busy.")
    return reply


def _processes(client):
    # Only offer to end an application with its own named window. Never
    # accept process names or an arbitrary PID from the desktop as a target.
    windows = set()
    for item in _agent(client, "wg")["items"]:
        parts = str(item.get("name", "")).split("|")
        if len(parts) >= 3 and parts[2].strip() and re.fullmatch("[a-fA-F0-9]{8}", parts[1]):
            windows.add(int(parts[1], 16))
    tasks = {}
    for item in _agent(client, "ps")["items"]:
        if item.get("exit") != "pending" or not item.get("pid"):
            continue
        pid = _number(item["pid"])
        uid = _number(item.get("uid3", 0))
        name = str(item["name"]).split("[")[0][:90]
        priority = _number(item.get("prio", 0))
        canEnd = (
            pid > 1
            and uid in windows
            and uid >= 0x20000000
            and priority <= 350
            and not re.search(
                "homescreen|standby|sysap|devagent|launcher|appui|menu|server", name, re.I
            )
        )
        tasks[pid] = dict(pid=pid, name=name, uid=uid, priority=priority, can_end=canEnd)
        if "cpu_us" in item:
            tasks[pid]["cpu_us"] = _number(item["cpu_us"])
    return tasks


def _rows(tasks, previous, elapsed):
    rows = []
    budget = 58000

    def processTerminationSortKey(pair):
        return not pair[1]["can_end"]

    for pid, proc in sorted(tasks.items(), key=processTerminationSortKey):
        row = {key: proc[key] for key in ("pid", "name", "priority", "can_end")}
        if "ram_kb" in proc:
            row["ram_kb"] = proc["ram_kb"]
        last = previous.get(pid)
        if (
            last
            and last["uid"] == proc["uid"]
            and "cpu_us" in proc
            and "cpu_us" in last
            and proc["cpu_us"] >= last["cpu_us"] >= 0
            and elapsed > 0
        ):
            row["cpu_pct"] = round((proc["cpu_us"] - last["cpu_us"]) / (10000 * elapsed), 2)
        budget = budget - (len(json.dumps(row)) + 2)
        if budget < 0:
            break
        rows.append(row)
    return rows


class ResourceMonitor:
    """Keep /proc reads, process control and agent calls off the input thread."""

    def __init__(self, name, done, notify, status, client=None, stats=None):
        self.name, self.done, self.notify, self.status = name, done, notify, status
        self.client, self.stats = client, stats
        self.events = queue.Queue(maxsize=32)
        self.watching = self.details = False
        self.requested = self.applied = DEFAULT
        self.controlStatus = ""
        self.usage = _Usage()
        self.tasks, self.lastTasks = {}, 0
        self.identity = None
        self.nextControl = 0

    def start(self):
        threading.Thread(target=self._run, name="phone-resources", daemon=True).start()

    def handle(self, operation, value):
        if operation in ("resources-watch", "resources-processes"):
            if type(value) is not bool:
                return
        elif operation == "resources-config":
            if not isinstance(value, dict):
                return
            cpu, priority = value.get("cpu", 0), value.get("priority", "normal")
            if (
                type(cpu) is not int
                or (cpu and not 10 <= cpu <= 100)
                or not isinstance(priority, str)
                or priority not in WEIGHT
            ):
                return
            value = cpu, priority
        elif operation == "resources-kill":
            if type(value) is not int or not 1 < value < 2**32:
                return
        else:
            return
        try:
            self.events.put_nowait((operation, value))
        except queue.Full:
            self.notify("resource-message", "Resources busy. Try again.")

    def _end(self, pid):
        try:
            selected = self.tasks.get(pid)
            if self.watching and self.details and selected and selected["can_end"]:
                current = _processes(self.client).get(pid)
                if (
                    current
                    and current["can_end"]
                    and current["uid"] == selected["uid"]
                    and current["name"] == selected["name"]
                    and not self.done.is_set()
                ):
                    # The device agent parses the PID as hexadecimal, without 0x.
                    _agent(self.client, "kill", format(pid, "x"))
                    self.tasks.pop(pid, None)
                    self.lastTasks = 0
                    return
        except ERRORS:
            pass
        self.notify("resource-message", "Could not end the selected app.")

    def _probe(self):
        if self.stats is None:
            try:
                from studio_probe import Probe

                self.stats = Probe()
            except Exception:
                self.stats = False
        if not self.stats or self.done.is_set():
            return {}

        try:
            result = self.stats(self.client)
        except Exception:
            # The basic agent can still supply memory and process names.
            return {}
        if isinstance(result, dict):
            return result
        else:
            return {}

    def _phone(self, state, sample):
        if not (
            self.client
            and state.get("agent")
            and state.get("power") == "on"
            and state.get("state") == "idle"
        ):
            self.tasks, self.lastTasks = {}, 0
            sample["processes"] = []
            return
        mem = _agent(self.client, "mem")
        sample["phone_total_mb"] = _number(mem["ram_kb"]) / 1024
        sample["phone_free_mb"] = _number(mem["free_kb"]) / 1024
        if not self.details or time.monotonic() - self.lastTasks < 4:
            return
        tasks = _processes(self.client)
        extra = self._probe()
        for key in ("c_total_kb", "c_free_kb", "e_total_kb", "e_free_kb"):
            if type(extra.get(key)) is int and extra[key] >= 0:
                sample[key[:-2] + "mb"] = extra[key] / 1024
        metrics = extra.get("processes")
        if isinstance(metrics, dict):
            for pid, process in tasks.items():
                values = metrics.get(pid)
                if isinstance(values, dict):
                    for key in ("cpu_us", "ram_kb"):
                        if type(values.get(key)) is int and values[key] >= 0:
                            process[key] = values[key]
        now = time.monotonic()
        sample["processes"] = _rows(tasks, self.tasks, now - self.lastTasks)
        self.tasks, self.lastTasks = tasks, now

    def _poll(self):
        state = self.status()
        proc, birth, ticks = _instance(self.name, state)
        if self.identity != (proc, birth):
            self.identity = proc, birth
            self.tasks, self.lastTasks = {}, 0
            self.applied, self.nextControl = DEFAULT, 0
            self.controlStatus = ""
        if self.done.is_set():
            return
        if self.applied != self.requested and time.monotonic() >= self.nextControl:
            try:
                _control(proc, birth, *self.requested)
                self.applied = self.requested
                self.controlStatus = ""
                self.nextControl = 0
            except ERRORS:
                firstFailure = self.applied is not None
                self.applied = None
                self.controlStatus = "CPU settings could not be verified."
                self.nextControl = time.monotonic() + 15
                if not self.watching and firstFailure and not self.done.is_set():
                    self.notify("resource-message", self.controlStatus)
        if self.watching:
            sample = self.usage.sample(proc, birth, ticks)
            sample["control_status"] = self.controlStatus
            if self.applied:
                sample.update(cpu_limit=self.applied[0], priority=self.applied[1])
            try:
                self._phone(state, sample)
            except ERRORS:
                self.tasks, self.lastTasks = {}, 0
                sample["processes"] = []
            if not self.done.is_set():
                self.notify("resources", sample)

    def _run(self):
        while not self.done.is_set():
            try:
                operation, value = self.events.get(timeout=1)
            except queue.Empty:
                operation = None
            if self.done.is_set():
                break
            if operation == "resources-watch":
                self.watching = value
                self.usage = _Usage()
                self.tasks, self.lastTasks = {}, 0
            elif operation == "resources-processes":
                self.details = value
                self.tasks, self.lastTasks = {}, 0
            elif operation == "resources-config":
                self.requested, self.nextControl = value, 0
            elif operation == "resources-kill":
                self._end(value)
            if self.watching or (
                self.requested != self.applied and time.monotonic() >= self.nextControl
            ):
                try:
                    self._poll()
                except ERRORS:
                    # QEMU can still be launching, or its daemon can be shutting down.
                    if self.watching and not self.done.is_set():
                        self.notify(
                            "resources", {"processes": [], "control_status": "Waiting for phone."}
                        )
