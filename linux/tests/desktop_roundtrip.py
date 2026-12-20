"""Integration test for a disposable CI session with native KDE/GSettings tools."""
import os
import tempfile
from pathlib import Path

from network_manager import NetworkManager, _GSettings, _KDE


def main():
    if not (os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("DBUS_SESSION_BUS_ADDRESS")):
        raise RuntimeError("Use the isolated CI D-Bus session.")
    with tempfile.TemporaryDirectory() as home:
        os.environ.update(HOME=home, XDG_CONFIG_HOME=home, XDG_CONFIG_DIRS=home,
                          XDG_STATE_HOME=home, GSETTINGS_BACKEND="keyfile",
                          KDE_SESSION_VERSION="5", QT_QPA_PLATFORM="offscreen")
        for desktop, backend in [("GNOME", _GSettings()), ("MATE", _GSettings()), ("KDE", _KDE())]:
            os.environ["XDG_CURRENT_DESKTOP"] = desktop
            manager = NetworkManager()
            target = backend.targets("192.168.43.1", 8080)
            initial = {key: backend.read(key) for key in target}
            manager.enable("192.168.43.1", 8080)
            assert manager.pending() and (Path(home) / "tethervpn/proxy.json").exists()
            assert {key: backend.read(key) for key in target} == target
            NetworkManager().reset()
            assert {key: backend.read(key) for key in target} == initial
            assert not manager.pending()
            print(f"{desktop}: proxy settings restored")


if __name__ == "__main__":
    main()
