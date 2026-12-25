"""One virtual SIM per cold boot, limited to a loopback socket inside the appliance."""

import socket
import tempfile
import time
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

if __package__:
    from . import modern_operator
else:
    import modern_operator


def _listening(port):
    endpoint = "0100007F:%04X" % port
    with open("/proc/net/tcp") as table:
        return any(
            row[1] == endpoint and row[3] == "0A" for row in map(str.split, table) if len(row) >= 4
        )


def _simReady(staged, profile):
    """Report a ready SIM to both SAStartupService and the telephony server."""
    modern_operator.configure(staged, profile)
    modem = staged.setdefault("overrides", {}).setdefault("modem", {})
    indications = deepcopy(profile.get("modem", {}).get("indications", []))
    for messageText in indications:
        if (
            messageText.get("res"),
            messageText.get("msg"),
            messageText.get("channel"),
            messageText.get("data"),
        ) == (
            9,
            239,
            35,
            "05 06",
        ):
            messageText["data"] = "05 01"
    if not any(
        messageText.get("res") == 9
        and messageText.get("msg") == 239
        and messageText.get("channel") == 7
        for messageText in indications
    ):
        indications.append(
            dict(res=9, msg=239, data="0D 0B 08 00 00", channel=7, after="09 C0", sim=True)
        )
    modem.update(indications=indications, sim_home_plmn=True)
    modem.setdefault("sim_service_status", {})["0x01"] = 1


def restoreProfile(side):
    """Recover an interrupted cold boot only while the staged profile is unchanged."""
    path = side / "instance.toml"
    for folder in side.glob(".sim-*"):
        original = folder / "offline.toml"
        marker = folder / "active.sha256"
        if (
            folder.is_symlink()
            or original.is_symlink()
            or marker.is_symlink()
            or not original.is_file()
            or not marker.is_file()
            or path.is_symlink()
        ):
            continue
        if sha256(path.read_bytes()).digest() == marker.read_bytes():
            original.replace(path)
            break


@contextmanager
def virtualSim(name, model):
    """Expose the modem to the cold boot only. Keep the saved phone profile intact."""
    import instance

    with socket.socket() as test:
        test.bind(("127.0.0.1", 0))
        port = test.getsockname()[1]
    original = instance.read(instance.valid_name(name))
    if (
        original["name"] != name
        or instance.device_id(original) != model
        or instance.running(original)
    ):
        raise ValueError("A stopped phone with matching firmware is required.")
    path = Path(original["_dir"]) / "instance.toml"
    before = path.read_bytes()
    staged = deepcopy(original)
    sim = staged.setdefault("overrides", {}).setdefault("sim", {})
    sim.update(
        present=True,
        data=f"socket,listen=127.0.0.1:{port}",
        ip="10.0.2.15",
        dns="10.0.2.3",
        mtu=1400,
    )
    _simReady(staged, instance.profile(original))
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".sim-") as temporaryPath:
        staged["_dir"] = temporaryPath
        instance.write(staged)
        if instance.read(temporaryPath) != staged or path.read_bytes() != before:
            raise ValueError("Cannot preserve phone settings while connecting the SIM.")
        active = Path(temporaryPath) / path.name
        during = active.read_bytes()
        recovery = Path(temporaryPath) / "offline.toml"
        recovery.write_bytes(before)
        (Path(temporaryPath) / "active.sha256").write_bytes(sha256(during).digest())
        active.replace(path)
        try:
            yield port
            # --no-wait can return while the launcher is still reading the
            # profile. A listening modem proves the override was consumed.
            until = time.monotonic() + 30
            while not _listening(port):
                if time.monotonic() > until:
                    raise RuntimeError("The virtual SIM did not start.")
                time.sleep(0.05)
        finally:
            if path.read_bytes() == during:
                recovery.replace(path)
