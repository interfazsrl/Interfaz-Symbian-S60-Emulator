"""Virtual SIM wiring, packet boundaries and offline profile preservation."""

import json
import socket
import struct
import sys
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from guest import studio_net
from studio import internet
from studio.devices import PHONES
from studio.runner import Runner


def packet(dest="93.184.216.34", port=80, source="10.0.2.15"):
    return (
        bytes(12)
        + bytes.fromhex("0800 4500 001c 0000 0000 4011 0000")
        + socket.inet_aton(source)
        + socket.inet_aton(dest)
        + struct.pack("!HHHH", 55100, port, 8, 0)
    )


def wire(frame):
    return struct.pack("!I", len(frame)) + frame


class ModemTests(TestCase):
    def testOnlyPublicIpv4AndVirtualDns(self):
        self.assertTrue(internet.allowed(packet()))
        self.assertTrue(internet.allowed(packet("10.0.2.3", 53)))
        for address in (
            "127.0.0.1",
            "169.254.169.254",
            "10.0.2.2",
            "10.0.2.3",
            "192.168.1.1",
            "172.20.1.1",
            "100.64.0.1",
            "224.0.0.1",
            "255.255.255.255",
            "0.0.0.0",
        ):
            self.assertFalse(internet.allowed(packet(address)), address)
        self.assertFalse(internet.allowed(packet(source="10.0.2.16")))
        self.assertFalse(internet.allowed(packet()[:-1]))
        dns = bytearray(packet("10.0.2.3", 53))
        dns[20] = 32
        self.assertFalse(internet.allowed(dns))
        self.assertFalse(internet.allowed(b""))

    def testArpReplyToVirtualGatewayOnly(self):
        arp = (
            bytes(12)
            + bytes.fromhex("0806 0001080006040002")
            + bytes(6)
            + socket.inet_aton("10.0.2.15")
            + bytes(6)
            + socket.inet_aton("10.0.2.2")
        )
        self.assertTrue(internet.allowed(arp))
        self.assertFalse(internet.allowed(arp[:-1] + b"\x01"))

    def testBufferSplitAndCoalescedMessages(self):
        frame = wire(packet())
        chunks = frame + wire(packet("127.0.0.1")) + frame
        sock = Mock()
        sock.recv.side_effect = [chunks[:2], chunks[2:12], chunks[12:], b""]
        self.assertEqual(list(internet.packets(sock)), [frame, frame])
        sock.recv.side_effect = [struct.pack("!I", 2049)]
        with self.assertRaises(ValueError):
            next(internet.packets(sock))

    def testFragmentedTrafficCountsLinkBytesAndExpiresRates(self):
        with patch.object(internet.threading, "Thread"):
            link = internet.Internet(Mock(), 42908, Mock())
            other = internet.Internet(Mock(), 42909, Mock())
        self.addCleanup(link.close)
        self.addCleanup(other.close)
        self.assertFalse(link.stats()["connected"])
        link.ready.set()
        frame = packet()
        data = wire(frame)
        channel = Mock()
        receiver = internet._Receiver(channel, link.traffic)
        with patch.object(internet.time, "monotonic", return_value=30) as clock:
            channel.recv.side_effect = [data[:4], data[4:], b""]
            self.assertEqual(list(internet.packets(channel, traffic=link.traffic)), [data])
            receiver.sendall(data[:2])
            self.assertEqual(link.stats()["rx_bytes"], 0)
            receiver.sendall(data[2:] + data)
            self.assertEqual(
                b"".join(sendCall.args[0] for sendCall in channel.sendall.call_args_list), data * 2
            )
            self.assertEqual(
                link.stats(),
                dict(
                    rx_bytes=2 * len(frame),
                    tx_bytes=len(frame),
                    rx_bps=2 * len(frame),
                    tx_bps=len(frame),
                    connected=True,
                    connections=0,
                ),
            )
            self.assertEqual(other.stats()["tx_bytes"], 0)
            clock.return_value = clock.return_value + 1
            self.assertEqual(link.stats()["rx_bps"], 0)
            self.assertEqual(link.stats()["tx_bps"], 0)
            self.assertEqual(link.stats()["rx_bytes"], 2 * len(frame))
        link.close()
        self.assertFalse(link.stats()["connected"])

    def testTcpActivityUsesBothDirectionsAndNeverExposesEndpoints(self):
        def tcp(incoming, flags):
            local = socket.inet_aton("10.0.2.15")
            remote = socket.inet_aton("93.184.216.34")
            packetHeader = bytes(12) + bytes.fromhex("0800 4500 0028 0000 0000 4006 0000")
            if incoming:
                pair = remote + local + struct.pack("!HH", 80, 55100)
            else:
                pair = local + remote + struct.pack("!HH", 55100, 80)
            return packetHeader + pair + bytes(8) + bytes((0x50, flags)) + bytes(6)

        traffic = internet._Traffic()
        with patch.object(internet.time, "monotonic", return_value=20) as clock:
            traffic.record(tcp(False, 2), False)
            self.assertEqual(traffic.stats(True)["connections"], 0)
            traffic.record(tcp(True, 0x12), True)
            traffic.record(tcp(True, 0x12), True)
            self.assertEqual(traffic.stats(True)["connections"], 1)
            self.assertTrue(
                all(isinstance(counter, int) for counter in traffic.stats(True).values())
            )
            traffic.record(tcp(False, 0x11), False)
            self.assertEqual(traffic.stats(True)["connections"], 0)
            traffic.record(tcp(True, 0x12), True)
            self.assertEqual(traffic.stats(False)["connections"], 0)
            clock.return_value = clock.return_value + 301
            self.assertEqual(traffic.stats(True)["connections"], 0)

    def testNetworkEventRequiresOptInAndOnlyCreatesOneGateway(self):
        phone = next(candidatePhone for candidatePhone in PHONES if candidatePhone.code == "RM-320")
        ssh = Mock()
        with patch("studio.internet.Internet") as gateway:
            phoneRunner = Runner(phone)
            event = b'STUDIO ["network", 42908]\n'
            phoneRunner.readNotifications(event, ssh)
            phoneRunner.online = True
            phoneRunner.readNotifications(b'STUDIO ["network", 22]\n', ssh)
            gateway.assert_not_called()
            phoneRunner.readNotifications(event[:11], ssh)
            phoneRunner.readNotifications(event[11:] + event, ssh)
            gateway.assert_called_once()
            self.assertEqual(gateway.call_args.args[:2], (ssh, 42908))
            with patch.object(phoneRunner, "stream", side_effect=OSError):
                with self.assertRaises(OSError):
                    phoneRunner.job(ssh)
            gateway.return_value.close.assert_called_once()
            self.assertIsNone(phoneRunner.gateway)

    def testRecoverAfterAPowerCutButNeverOverwriteLaterEdits(self):
        from hashlib import sha256

        with tempfile.TemporaryDirectory() as folder:
            side = Path(folder)
            temporaryPath = side / ".sim-reboot"
            temporaryPath.mkdir()
            ini = side / "instance.toml"
            (temporaryPath / "offline.toml").write_bytes(b"original")
            (temporaryPath / "active.sha256").write_bytes(sha256(b"staged").digest())
            ini.write_bytes(b"edited")
            studio_net.restoreProfile(side)
            self.assertEqual(ini.read_bytes(), b"edited")
            ini.write_bytes(b"staged")
            studio_net.restoreProfile(side)
            self.assertEqual(ini.read_bytes(), b"original")

    def testTemporarySettingsRollbackOnSuccessAndFailure(self):
        with tempfile.TemporaryDirectory() as folder:
            ini = Path(folder) / "instance.toml"
            original = b"# Original settings\n"
            ini.write_bytes(original)
            profile = dict(_dir=folder, name="stest", overrides=dict(board=dict(ram_mb=320)))
            inst = Mock()

            def acceptInstanceName(name):
                return name

            inst.valid_name.side_effect = acceptInstanceName
            inst.device_id.return_value = "board"
            inst.running.return_value = False
            inst.profile.return_value = {}

            def readInstanceSettings(name):
                if name == "stest":
                    return profile
                else:
                    return json.loads((Path(name) / ini.name).read_text())

            inst.read.side_effect = readInstanceSettings

            def writeInstanceSettings(doc):
                return (Path(doc["_dir"]) / ini.name).write_text(json.dumps(doc))

            inst.write.side_effect = writeInstanceSettings
            with (
                patch.dict(sys.modules, instance=inst),
                patch.object(studio_net, "_listening", return_value=True),
            ):
                with studio_net.virtualSim("stest", "board") as port:
                    active = json.loads(ini.read_text())["overrides"]
                    self.assertEqual(active["board"]["ram_mb"], 320)
                    self.assertEqual(active["sim"]["data"], f"socket,listen=127.0.0.1:{port}")
                self.assertEqual(ini.read_bytes(), original)
                with self.assertRaisesRegex(RuntimeError, "startup"):
                    with studio_net.virtualSim("stest", "board"):
                        raise RuntimeError("startup")
                self.assertEqual(ini.read_bytes(), original)
                self.assertNotIn("sim", profile["overrides"])
                inst.running.return_value = True
                with self.assertRaises(ValueError):
                    with studio_net.virtualSim("stest", "board"):
                        self.fail("Changed a running phone.")
                self.assertEqual(ini.read_bytes(), original)
