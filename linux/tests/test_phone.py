"""Local protocol fixtures from the Android server. No Internet or phone required."""
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

try:
    import phone
except ModuleNotFoundError:
    from linux import phone


PHONE = "192.168.43.1"
OK = (b"HTTP/1.1 200 Connection Established\r\n"
      b"Proxy-Agent: TetherVPN/1.0\r\n\r\n")
TABLE = """Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT
wlan0 00000000 012BA8C0 0003 0 0 600 00000000 0 0 0
wlan0 002BA8C0 00000000 0001 0 0 600 00FFFFFF 0 0 0
usb0 00000000 812AA8C0 0003 0 0 100 00000000 0 0 0
usb0 802AA8C0 00000000 0001 0 0 100 80FFFFFF 0 0 0
"""


class PhoneTests(unittest.TestCase):
    def setUp(self):
        routes = Mock()
        routes.read_text.return_value = TABLE
        self.file = routes
        mock = patch.object(phone, "_ROUTES", routes)
        mock.start()
        self.addCleanup(mock.stop)

    def test_validate(self):
        for ip in (PHONE, "10.2.3.1", "172.16.0.1", "172.31.255.2"):
            self.assertEqual(phone.validate_endpoint(" " + ip, " 8080 "), (ip, 8080))
        for ip in ("8.8.8.8", "", "localhost", "127.0.0.1", "::1", "172.32.1.1",
                   "10.0.0.256", "192.168.1.1\nHost: invalid", "10.1", "0.0.0.0"):
            with self.subTest(ip=ip), self.assertRaises(ValueError):
                phone.validate_endpoint(ip, "8080")
        for port in ("", "-1", "0", "65536", "8e3", "0_080", "+80", "9" * 10000):
            with self.subTest(port=port[:10]), self.assertRaises(ValueError):
                phone.validate_endpoint(PHONE, port)

    def test_prefers_usb_and_skips_down_or_invalid_routes(self):
        with patch.object(socket, "create_connection") as opened:
            self.assertEqual(phone.detect_gateway(), "192.168.42.129")
            self.file.read_text.return_value = TABLE.replace("0003 0 0 100", "0002 0 0 100") + "broken\n"
            self.assertEqual(phone.detect_gateway(), PHONE)
            self.file.read_text.return_value = "\n".join(TABLE.splitlines()[:2])
            with self.assertRaises(RuntimeError):
                phone.detect_gateway()
            opened.assert_not_called()

    def test_no_connection_off_link_or_to_broadcast(self):
        with patch.object(socket, "create_connection") as opened:
            for ip in ("10.0.0.1", "192.168.43.255", "192.168.42.127", "192.168.42.128"):
                self.assertFalse(phone.is_reachable(ip, 8080))
            self.file.read_text.side_effect = PermissionError
            self.assertFalse(phone.is_reachable(PHONE, 8080))
            opened.assert_not_called()

    def test_android_connect_over_local_socket(self):
        with self._pair() as server:
            server.sendall(OK)
            with patch.object(socket, "create_connection", return_value=self.client) as connect:
                self.assertGreaterEqual(phone.check_proxy(PHONE, 8080), 0)
                connect.assert_called_once_with((PHONE, 8080), timeout=3.0)
            self.assertEqual(server.recv(1024),
                             b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n")

    def _pair(self):
        self.client, server = socket.socketpair()
        self.addCleanup(self.client.close)
        server.settimeout(2)
        return server

    def test_rejects_wrong_proxy_error_and_partial_reply(self):
        for reply in (b"HTTP/1.1 200 OK\r\n\r\n", OK.replace(b"200", b"407"),
                      OK.replace(b"200", b"2000"), OK[:-2], b"X" * 9000):
            with self.subTest(response=reply[:15]), self._pair() as server:
                server.sendall(reply)
                server.shutdown(socket.SHUT_WR)
                with patch.object(socket, "create_connection", return_value=self.client):
                    with self.assertRaises(RuntimeError):
                        phone.check_proxy(PHONE, 8080)

    def test_timeout_and_disconnect(self):
        with patch.object(socket, "create_connection", side_effect=socket.timeout):
            with self.assertRaisesRegex(RuntimeError, "время ожидания"):
                phone.check_proxy(PHONE, 8080)
            self.assertFalse(phone.is_reachable(PHONE, 8080))

    @unittest.skipUnless(sys.platform == "linux", "Linux file locks")
    def test_lock_is_released_when_window_closes(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, XDG_STATE_HOME=folder):
            with patch.object(os, "geteuid", return_value=1000):
                with phone.instance_lock():
                    self.assertTrue((Path(folder) / "tethervpn/app.lock").exists())
                    with self.assertRaisesRegex(RuntimeError, "уже открыто"), phone.instance_lock():
                        self.fail("lock granted twice")
                with phone.instance_lock():
                    pass


if __name__ == "__main__":
    unittest.main()
