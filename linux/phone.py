"""Phone selection and a bounded compatibility check for the Android HTTP proxy."""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple


_PRIVATE = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
_ROUTES = Path("/proc/net/route")
_CONNECT = b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n"


def validate_endpoint(ip: str, port: str) -> tuple[str, int]:
    try:
        address = ipaddress.IPv4Address(ip.strip())
        if not any(address in block for block in _PRIVATE):
            raise ValueError
    except (ValueError, AttributeError) as exc:
        raise ValueError("Введите локальный IPv4-адрес телефона из TetherVPN.") from exc
    if not isinstance(port, str) or not re.fullmatch(r"[0-9]{1,5}", port.strip()) or not 1 <= int(port) <= 65535:
        raise ValueError("Введите порт от 1 до 65535.")
    return str(address), int(port)


class _Route(NamedTuple):
    iface: str
    network: ipaddress.IPv4Network
    gateway: ipaddress.IPv4Address
    metric: int


def _routes() -> list[_Route]:
    # Linux writes IPv4 words in host byte order in /proc/net/route.
    def dotted(word):
        return str(ipaddress.IPv4Address(int(word, 16).to_bytes(4, sys.byteorder)))

    try:
        lines = _ROUTES.read_text(encoding="ascii", errors="replace").splitlines()
    except OSError as exc:
        raise RuntimeError("Нет доступа к таблице маршрутов Linux. Проверьте подключение телефона.") from exc
    result = []
    for line in lines[1:]:
        try:
            iface, dest, gateway, flags, _, _, metric, mask = line.split()[:8]
            flags = int(flags, 16)
            if not flags & 1 or flags & 0x200 or iface == "lo":
                continue
            network = ipaddress.IPv4Network((dotted(dest), dotted(mask)))
            result.append(_Route(iface, network, ipaddress.IPv4Address(dotted(gateway)), int(metric)))
        except (ValueError, OverflowError):
            continue
    return result


def _on_link(route: _Route, address: ipaddress.IPv4Address) -> bool:
    return (int(route.gateway) == 0 and route.network.prefixlen > 0
            and address in route.network
            and (route.network.prefixlen >= 31 or address not in (
                route.network.network_address, route.network.broadcast_address)))


def detect_gateway() -> str:
    """Suggest the lowest-metric on-link default gateway. Never scan a subnet."""
    routes = _routes()
    for route in sorted(routes, key=lambda r: r.metric):
        if route.network.prefixlen or not any(route.gateway in net for net in _PRIVATE):
            continue
        if any(r.iface == route.iface and _on_link(r, route.gateway) for r in routes):
            return str(route.gateway)
    raise RuntimeError("Шлюз не найден. Подключитесь к Wi-Fi или USB-модему телефона и введите его IP вручную.")


def _open_phone(ip: str, port: int, timeout: float) -> socket.socket:
    ip, port = validate_endpoint(ip, str(port))
    address = ipaddress.IPv4Address(ip)
    if not any(_on_link(route, address) for route in _routes()):
        raise RuntimeError("Телефон вне локальной сети. Проверьте IP, Wi-Fi или USB-подключение.")
    return socket.create_connection((ip, port), timeout=timeout)


def is_reachable(ip: str, port: int) -> bool:
    """Monitor only the selected local socket, without periodic Internet requests."""
    try:
        with _open_phone(ip, port, 2.0):
            return True
    except (OSError, RuntimeError, ValueError):
        return False


def check_proxy(ip: str, port: int) -> float:
    """Check a CONNECT response from TetherVPN. This does not establish a VPN."""
    start = time.monotonic()
    deadline = start + 8
    header = bytearray()
    try:
        with _open_phone(ip, port, 3.0) as sock:
            sock.sendall(_CONNECT)
            while b"\r\n\r\n" not in header:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise socket.timeout
                sock.settimeout(remaining)
                part = sock.recv(1024)
                if not part or len(header) + len(part) > 8192:
                    raise RuntimeError("Нет ответа TetherVPN. Проверьте раздачу и интернет на телефоне.")
                header.extend(part)
    except socket.timeout as exc:
        raise RuntimeError("Истекло время ожидания. Проверьте адрес и интернет на телефоне.") from exc
    except OSError as exc:
        raise RuntimeError("Телефон недоступен. Проверьте адрес, порт и раздачу TetherVPN.") from exc

    lines = bytes(header).split(b"\r\n\r\n", 1)[0].split(b"\r\n")
    if not re.fullmatch(rb"HTTP/1\.[01] 200(?: .*)?", lines[0]):
        raise RuntimeError("Прокси не открыл соединение с example.com. Настройки не изменены.")
    for line in lines[1:]:
        name, _, value = line.partition(b":")
        if name.lower() == b"proxy-agent" and value.strip().lower().startswith(b"tethervpn/"):
            return (time.monotonic() - start) * 1000
    raise RuntimeError("Этот адрес не подтвердил ответ TetherVPN. Сверьте IP и порт с телефоном.")


def state_dir() -> Path:
    path = Path(os.environ.get("XDG_STATE_HOME", ""))
    if not path.is_absolute():
        path = Path.home() / ".local" / "state"
    return path / "tethervpn"


@contextmanager
def instance_lock():
    """Keep two real sessions from trying to restore each other's proxy settings."""
    if sys.platform != "linux" or os.geteuid() == 0:
        raise RuntimeError("Запустите TetherVPN в Linux от обычного пользователя или укажите --demo.")
    import fcntl

    folder = state_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = folder.lstat()
    if folder.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuntimeError(f"Для настроек нужна личная папка с правами 700: {folder}")
    with (folder / "app.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Окно TetherVPN уже открыто.") from exc
        yield
