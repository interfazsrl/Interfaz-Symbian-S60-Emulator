"""Exercise S60 Services with local packet fixtures and no external network."""
import socket
import struct
import threading
from unittest import TestCase
from unittest.mock import patch, MagicMock

from studio import internet, wap


def request(data, port=9201):
    ip = bytes.fromhex('4500') + struct.pack('!H', 28+len(data)) + bytes.fromhex('0123 0000 ff11 0000')
    udp = struct.pack('!HHHH', 50000, port, 8+len(data), 0)
    return bytes(12) + b'\x08\x00' + ip + wap._ENDPOINTS + udp + data


class ServicesTests(TestCase):
    def test_native_session_and_retransmission(self):
        stop = threading.Event()
        gw = wap.Wap(stop)
        self.addCleanup(stop.set)
        conn = request(bytes.fromhex('0a6a0e1201100d8774'))
        self.assertFalse(internet.allowed(conn))
        gw.offer(conn)
        result = gw.outgoing.get(timeout=2)
        frame = result[4:]
        self.assertEqual(len(frame), int.from_bytes(result[:4],'big'))
        self.assertEqual(frame[42:],bytes.fromhex('16ea0e02010000'))
        self.assertEqual(frame[26:34],wap._ENDPOINTS[4:]+wap._ENDPOINTS[:4])
        self.assertEqual(struct.unpack_from('!HH',frame,34),(9201,50000))
        self.assertEqual(sum(struct.unpack_from('!10H',frame,14)) % 65535,0)
        invoke = bytes.fromhex('0a6a0f124012') + b'http://example.com'
        merged = bytes.fromhex('0003186a0e18') + invoke
        with patch.object(wap,'_get',return_value=wap._card('hello')) as fetch:
            gw.offer(request(merged))
            response = gw.outgoing.get(timeout=2)
            self.assertEqual(response[46:49],bytes.fromhex('16ea0f'))
            self.assertIn(b'hello',response)
            gw.offer(request(b'\x0b'+invoke[1:]))
            self.assertEqual(gw.outgoing.get(timeout=2), response)
            fetch.assert_called_once_with('http://example.com')

    def test_reject_unexpected_gateway_packets(self):
        gw = wap.Wap(threading.Event())
        packet = request(bytes.fromhex('0a6a0e120110'))
        for offset in (12,14,17,20,23,26,30,36,39):
            bad = bytearray(packet)
            bad[offset] ^= 1
            gw.offer(bytes(bad))
        gw.offer(packet[:-1])
        self.assertIsNone(gw.worker)

    def test_reject_private_destinations_and_never_downgrade_https(self):
        with patch.object(socket,'getaddrinfo',return_value=[(0,0,0,'',('127.0.0.1',80))]) as dns, \
                patch.object(wap,'HTTPConnection') as conn:
            for url in ('https://example.com','http://user@example.com','http://example.com:81','file:///'):
                self.assertIn(b'HTTP pages only', wap._get(url))
            dns.assert_not_called()
            self.assertIn(b'unavailable',wap._get('http://example.com'))
            conn.assert_not_called()

    def test_check_redirect_and_use_only_validated_ip(self):
        reply = MagicMock(status=302)
        reply.getheader.return_value = 'http://localhost/'
        with patch.object(socket,'getaddrinfo',side_effect=[
                [(0,0,0,'',('1.1.1.1',80))],[(0,0,0,'',('127.0.0.1',80))]]), \
                patch.object(wap,'HTTPConnection') as conn:
            conn.return_value.getresponse.return_value.__enter__.return_value = reply
            self.assertIn(b'unavailable',wap._get('http://example.com/start'))
            conn.assert_called_once_with('1.1.1.1',80,timeout=5)

    def test_bounded_text_card(self):
        reply = MagicMock(status=200)
        reply.headers.get_content_type.return_value = 'text/html'
        reply.read.return_value = b'<head><title>head</title><body>Hi<script>hidden</script>' + b'A'*3000
        with patch.object(socket,'getaddrinfo',return_value=[(0,0,0,'',('1.1.1.1',80))]), \
                patch.object(wap,'HTTPConnection') as conn:
            conn.return_value.getresponse.return_value.__enter__.return_value = reply
            result = wap._get('http://example.com/')
            self.assertIn(b'Hi AAA',result)
            self.assertNotIn(b'hidden',result)
            self.assertNotIn(b'head',result)
            self.assertLess(len(result),1100)
