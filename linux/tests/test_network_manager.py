"""Mock desktop tools. No network, D-Bus or user configuration is touched."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import network_manager as nm
except ModuleNotFoundError:
    from linux import network_manager as nm


PHONE = "192.168.42.129"
PORT = 8080


class ProxyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.manager = nm.NetworkManager(self.folder)
        self.state = self.folder / "proxy.json"
        self.settings = {
            "http.host": "'previous'", "http.port": "1234",
            "https.host": "''", "https.port": "0",
            "http.use-authentication": "false", "mode": "'auto'",
        }
        self.initial = self.settings.copy()
        self.writes = []
        self.locked = set()
        self.fail = set()
        self.reloads = 0
        self.env = {
            "XDG_CURRENT_DESKTOP": "GNOME",
            "XDG_CONFIG_HOME": temp.name,
            "XDG_CONFIG_DIRS": temp.name,
        }
        for mock in (
            patch.dict(os.environ, self.env),
            patch.object(nm, "_require_user"),
            patch.object(nm.shutil, "which", side_effect=lambda name: name),
            patch.object(nm, "_run", side_effect=self.run_tool),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def run_tool(self, program, *args):
        if program == "gsettings":
            cmd, schema, key, *extra = args
            self.assertTrue(schema.startswith("org.gnome.system.proxy"))
            field = (schema.removeprefix("org.gnome.system.proxy") + "." + key).lstrip(".")
            if cmd == "writable":
                return "false" if field in self.locked else "true"
            if cmd == "get":
                return self.settings[field]
            self.assertEqual(cmd, "set")
            value, = extra
        elif program == "dbus-send":
            self.assertEqual(args[-2:], ("org.kde.KIO.Scheduler.reparseSlaveConfiguration", "string:"))
            self.reloads += 1
            return ""
        else:
            self.assertEqual(args[:5], ("--file", "kioslaverc", "--group", "Proxy Settings", "--key"))
            field = args[5]
            version = os.environ["KDE_SESSION_VERSION"]
            if program == f"kreadconfig{version}":
                self.assertEqual(args[6], "--default")
                return self.settings.get(field, args[7])
            self.assertEqual(program, f"kwriteconfig{version}")
            value = None if args[6] == "--delete" else args[7]
        self.assertTrue(self.state.is_file(), "Journal must exist before the first write")
        if field in self.fail:
            raise RuntimeError(f"error writing {field}")
        self.writes.append(field)
        if value is None:
            self.settings.pop(field)
        else:
            self.settings[field] = value
        return ""

    def test_mate_gnome_round_trip_across_restart(self):
        for session in ("GNOME", "MATE", "ubuntu:GNOME"):
            with self.subTest(session=session):
                os.environ["XDG_CURRENT_DESKTOP"] = session
                self.manager.enable(PHONE, PORT)
                self.assertTrue(self.manager.pending())
                self.assertEqual(self.writes[-1], "mode")
                self.assertEqual(self.settings["mode"], "'manual'")
                for protocol in ("http", "https"):
                    self.assertEqual(self.settings[f"{protocol}.host"], f"'{PHONE}'")
                    self.assertEqual(self.settings[f"{protocol}.port"], str(PORT))
                if os.name == "posix":
                    self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
                with self.assertRaisesRegex(RuntimeError, "Сначала"):
                    self.manager.enable(PHONE, 9090)
                nm.NetworkManager(self.folder).reset()
                self.assertEqual(self.settings, self.initial)
                self.assertFalse(self.manager.pending())
                self.manager.reset()

    def test_kde_round_trip_removes_new_keys(self):
        for version in ("5", "6"):
            with self.subTest(version=version):
                os.environ.update(XDG_CURRENT_DESKTOP="KDE", KDE_SESSION_VERSION=version)
                self.settings = {"httpProxy": "http://existing 123", "NoProxyFor": "localhost"}
                old = self.settings.copy()
                self.reloads = 0
                self.manager.enable(PHONE, PORT)
                self.assertEqual(self.settings["ProxyType"], "1")
                self.assertEqual(self.settings["httpProxy"], f"http://{PHONE} {PORT}")
                self.assertEqual(self.settings["httpsProxy"], self.settings["httpProxy"])
                self.manager.reset()
                self.assertEqual(self.settings, old)
                self.assertEqual(self.reloads, 2)

    def test_kde_immutable_proxy(self):
        os.environ.update(XDG_CURRENT_DESKTOP="plasma", KDE_SESSION_VERSION="6")
        (self.folder / "kioslaverc").write_text("[Proxy Settings][$i]\nProxyType=0")
        with self.assertRaisesRegex(RuntimeError, "защищены"):
            self.manager.enable(PHONE, PORT)
        self.assertFalse(self.writes)
        self.assertFalse(self.manager.pending())

    def test_authentication_protection_and_writability(self):
        self.settings["http.use-authentication"] = "true"
        with self.assertRaisesRegex(RuntimeError, "авторизация"):
            self.manager.enable(PHONE, PORT)
        self.settings["http.use-authentication"] = "false"
        self.locked.add("mode")
        with self.assertRaisesRegex(RuntimeError, "защищён"):
            self.manager.enable(PHONE, PORT)
        self.assertFalse(self.writes)
        self.assertFalse(self.manager.pending())

    def test_unsupported_and_wrong_desktop(self):
        self.manager.enable(PHONE, PORT)
        os.environ.update(XDG_CURRENT_DESKTOP="KDE", KDE_SESSION_VERSION="5")
        with self.assertRaisesRegex(RuntimeError, "рабочий стол"):
            self.manager.reset()
        self.assertTrue(self.manager.pending())
        os.environ["XDG_CURRENT_DESKTOP"] = "GNOME"
        self.manager.reset()
        os.environ.update(XDG_CURRENT_DESKTOP="XFCE", XDG_SESSION_DESKTOP="", DESKTOP_SESSION="")
        with self.assertRaisesRegex(RuntimeError, "сеанс"):
            self.manager.enable(PHONE, PORT)
        self.assertEqual(self.settings, self.initial)

    def test_partial_failure_rolls_back(self):
        self.fail.add("https.port")
        with self.assertRaisesRegex(RuntimeError, "https.port"):
            self.manager.enable(PHONE, PORT)
        self.assertEqual(self.settings, self.initial)
        self.assertFalse(self.manager.pending())

    def test_reset_continues_after_failure_and_can_retry(self):
        self.manager.enable(PHONE, PORT)
        self.fail.add("https.host")
        with self.assertRaisesRegex(RuntimeError, "https.host"):
            self.manager.reset()
        self.assertTrue(self.manager.pending())
        self.assertEqual(self.settings["http.host"], self.initial["http.host"])
        self.fail.clear()
        self.manager.reset()
        self.assertFalse(self.manager.pending())
        self.assertEqual(self.settings, self.initial)

    def test_external_changes_survive_reset(self):
        self.manager.enable(PHONE, PORT)
        self.settings["http.host"] = "'changed'"
        self.manager.reset()
        self.assertEqual(self.settings, {**self.initial, "http.host": "'changed'"})

    def test_refuses_damaged_journal(self):
        self.manager.enable(PHONE, PORT)
        data = json.loads(self.state.read_text())
        data["original"]["http.authentication-password"] = "'unexpected'"
        self.state.write_text(json.dumps(data))
        self.writes.clear()
        with self.assertRaisesRegex(RuntimeError, "Повреждён"):
            self.manager.reset()
        self.assertFalse(self.writes)
        self.assertTrue(self.manager.pending())

    def test_rejects_invalid_endpoint(self):
        for ip, port in (("1.1.1.1", PORT), ("::1", PORT), ("bad", PORT), (PHONE, -1),
                         (PHONE, "22"), (PHONE, 0), (PHONE, True), (PHONE, 65536)):
            with self.subTest(ip=ip, port=port), self.assertRaises(RuntimeError):
                self.manager.enable(ip, port)
        self.assertFalse(self.writes)
        self.assertFalse(self.manager.pending())


class CommandTests(unittest.TestCase):
    def test_error_reporting(self):
        for error in (FileNotFoundError(), subprocess.TimeoutExpired("tool", timeout=4)):
            with patch.object(subprocess, "run", side_effect=error), self.assertRaises(RuntimeError):
                nm._run("gsettings", "get")
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 2)):
            with self.assertRaisesRegex(RuntimeError, "запретила"):
                nm._run("kwriteconfig6", "--delete")

    def test_preserves_system_library_path_when_frozen(self):
        env = {"LD_LIBRARY_PATH": "/bundle", "LD_LIBRARY_PATH_ORIG": "/system"}
        with patch.dict(os.environ, env), patch.object(nm.sys, "frozen", True, create=True):
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "text\n")) as run:
                self.assertEqual(nm._run("test"), "text")
                self.assertEqual(run.call_args.kwargs["env"]["LD_LIBRARY_PATH"], "/system")
                self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/bundle")


if __name__ == "__main__":
    unittest.main()
