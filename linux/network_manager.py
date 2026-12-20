"""User-level HTTP and HTTPS settings, with a journal for crash recovery."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

if __package__:
    from .phone import state_dir as user_state_dir, validate_endpoint
else:
    from phone import state_dir as user_state_dir, validate_endpoint


def _run(*args: str) -> str:
    # A PyInstaller executable must not force its own libraries on desktop tools.
    env = os.environ.copy()
    if getattr(sys, "frozen", False):
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
        else:
            env.pop("LD_LIBRARY_PATH", None)
    try:
        result = subprocess.run(
            args, env=env, capture_output=True, encoding="utf-8", timeout=4, check=False
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"В системе нет утилиты {args[0]}.") from exc
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Не удалось выполнить {args[0]}.") from exc
    if result.returncode:
        if args[0].startswith("kwriteconfig") and result.returncode == 2:
            raise RuntimeError("KDE запретила изменение параметров прокси.")
        # Never include previous settings or command output in the GUI log.
        raise RuntimeError(f"Ошибка {args[0]}. Проверьте права и сеанс рабочего стола.")
    return result.stdout.removesuffix("\n")


class _GSettings:
    # MATE's network control panel uses the same schemas as GNOME.
    name = "gsettings"

    @staticmethod
    def targets(ip: str, port: int) -> dict[str, str]:
        return {
            "http.host": f"'{ip}'",
            "http.port": str(port),
            "https.host": f"'{ip}'",
            "https.port": str(port),
            "mode": "'manual'",
        }

    @staticmethod
    def _args(key: str) -> tuple[str, str]:
        section, _, field = key.rpartition(".")
        return "org.gnome.system.proxy" + (f".{section}" if section else ""), field

    def prepare(self, keys) -> None:
        for key in keys:
            if _run("gsettings", "writable", *self._args(key)) != "true":
                raise RuntimeError(f"Параметр прокси {key} защищён от изменений.")
        if self.read("http.use-authentication") != "false":
            raise RuntimeError(
                "Для текущего прокси включена авторизация. "
                "Подключение отменено, чтобы не передавать учётные данные телефону."
            )

    def read(self, key: str) -> str:
        return _run("gsettings", "get", *self._args(key))

    def write(self, key: str, value: str) -> None:
        _run("gsettings", "set", *self._args(key), value)

    @staticmethod
    def reload() -> None:
        # GSettings notifies subscribers directly.
        pass


class _KDE:
    name = "kde"
    _options = ("--file", "kioslaverc", "--group", "Proxy Settings", "--key")
    _missing = "__TetherVPN_unset__"

    def __init__(self):
        version = os.environ.get("KDE_SESSION_VERSION")
        versions = [version] if version in ("5", "6") else ["6", "5"]
        for v in versions:
            if shutil.which(f"kreadconfig{v}") and shutil.which(f"kwriteconfig{v}"):
                self.version = v
                break
        else:
            raise RuntimeError("Для KDE нужны kreadconfig и kwriteconfig версии 5 или 6.")
        if not shutil.which("dbus-send"):
            raise RuntimeError("Для обновления настроек KDE нужна утилита dbus-send.")

    @staticmethod
    def targets(ip: str, port: int) -> dict[str, str]:
        # KIO stores a URL and its port separated by a space, also for CONNECT.
        url = f"http://{ip} {port}"
        return {"httpProxy": url, "httpsProxy": url, "ProxyType": "1"}

    @staticmethod
    def prepare(keys) -> None:
        # Detect policy before changing the first key. KConfig itself also
        # enforces immutability and accessMode on every kwriteconfig invocation.
        user = os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config"
        system = (os.getenv("XDG_CONFIG_DIRS") or "/etc/xdg").split(":")
        for folder in [user, *system]:
            path = Path(folder) / "kioslaverc"
            if path.is_absolute() and path.exists() and b"[$i]" in path.read_bytes():
                raise RuntimeError("Настройки kioslaverc защищены политикой KDE.")

    def read(self, key: str) -> Optional[str]:
        raw = _run(f"kreadconfig{self.version}", *self._options, key, "--default", self._missing)
        return None if raw == self._missing else raw

    def write(self, key: str, value: Optional[str]) -> None:
        tail = ("--delete",) if value is None else ("--", value)
        _run(f"kwriteconfig{self.version}", *self._options, key, *tail)

    @staticmethod
    def reload() -> None:
        _run(
            "dbus-send", "--session", "--type=signal", "/KIO/Scheduler",
            "org.kde.KIO.Scheduler.reparseSlaveConfiguration", "string:",
        )


def _require_user() -> None:
    if sys.platform != "linux" or os.geteuid() == 0:
        raise RuntimeError("Запустите TetherVPN в Linux от обычного пользователя.")


def _validate_phone(ip: str, port: int) -> None:
    try:
        if type(port) is not int or validate_endpoint(ip, str(port)) != (ip, port):
            raise ValueError("Некорректный адрес или порт телефона.")
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc


class NetworkManager:
    def __init__(self, state_dir=None):
        self._dir = Path(state_dir) if state_dir else user_state_dir()
        self._state = self._dir / "proxy.json"

    @staticmethod
    def desktop() -> str:
        for key in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION"):
            tokens = re.split(r"[^a-z0-9]+", os.environ.get(key, "").lower())
            for token in tokens:
                if token in ("kde", "plasma", "plasmax11", "plasmawayland"):
                    return "KDE Plasma"
                if token in ("gnome", "mate"):
                    return token.upper()
        return "Не определено"

    def _backend(self):
        desktop = self.desktop()
        if desktop in ("GNOME", "MATE"):
            return _GSettings()
        if desktop == "KDE Plasma":
            return _KDE()
        raise RuntimeError("Для настройки прокси требуется сеанс KDE Plasma, MATE или GNOME.")

    def pending(self) -> bool:
        return os.path.lexists(self._state)

    @contextmanager
    def _transaction(self):
        _require_user()
        try:
            self._dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            if self._dir.is_symlink() or self._state.is_symlink():
                raise RuntimeError("Нельзя хранить настройки прокси по символьной ссылке.")
            if os.name == "posix":
                import fcntl

                info = self._dir.stat()
                if info.st_uid != os.getuid() or info.st_mode & 0o077:
                    raise RuntimeError(f"Нужна личная папка с правами 700: {self._dir}")
                with (self._dir / "proxy.lock").open("a") as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError as exc:
                        raise RuntimeError("Другая операция с прокси ещё выполняется.") from exc
                    yield
            else:  # Allows mocked desktop tests to run on a Windows build host.
                yield
        except OSError as exc:
            raise RuntimeError(f"Не удалось прочитать или сохранить настройки в {self._dir}.") from exc

    def _save(self, data: dict) -> None:
        with tempfile.NamedTemporaryFile(dir=self._dir, delete=False) as tmp:
            temp = Path(tmp.name)
            try:
                tmp.write(json.dumps(data).encode("utf-8"))
                tmp.flush()
                os.fsync(tmp.fileno())
                tmp.close()
                os.replace(temp, self._state)
            finally:
                tmp.close()
                temp.unlink(missing_ok=True)

    def _load(self, backend):
        try:
            data = json.loads(self._state.read_text(encoding="utf-8"))
            if data["backend"] != backend.name:
                raise RuntimeError("Откройте тот же рабочий стол, в котором включили прокси.")
            _validate_phone(data["ip"], data["port"])
            targets = backend.targets(data["ip"], data["port"])
            original = data["original"]
            if not isinstance(original, dict) or original.keys() != targets.keys():
                raise ValueError
            for value in original.values():
                if value is None and isinstance(backend, _KDE):
                    continue
                if not isinstance(value, str) or "\x00" in value:
                    raise ValueError
            return original, targets
        except (KeyError, ValueError, TypeError) as exc:
            raise RuntimeError(f"Повреждён файл восстановления {self._state}.") from exc

    def enable(self, ip: str, port: int) -> None:
        _validate_phone(ip, port)
        with self._transaction():
            if self.pending():
                raise RuntimeError("Сначала восстановите предыдущие настройки прокси.")
            backend = self._backend()
            targets = backend.targets(ip, port)
            backend.prepare(targets)
            original = {key: backend.read(key) for key in targets}
            if any("@" in (value or "") for value in original.values()):
                raise RuntimeError("Для текущего прокси заданы учётные данные.")
            self._save(dict(backend=backend.name, ip=ip, port=port, original=original))
            try:
                # Write the mode last, after both endpoints are ready.
                for key, target in targets.items():
                    if backend.read(key) != original[key]:
                        raise RuntimeError("Во время подключения изменились параметры прокси.")
                    if target != original[key]:
                        backend.write(key, target)
                if any(backend.read(k) != v for k, v in targets.items()):
                    raise RuntimeError("Рабочий стол не подтвердил изменение настроек прокси.")
                backend.reload()
            except RuntimeError as error:
                try:
                    self._restore(backend, original, targets)
                except RuntimeError as rollback:
                    raise RuntimeError(f"{error} Повторите сброс. {rollback}") from error
                raise

    def _restore(self, backend, original, targets) -> None:
        failures = []
        for key in reversed(targets):
            if original[key] == targets[key]:
                continue
            try:
                # Skip keys changed by the user or another application.
                if backend.read(key) == targets[key]:
                    backend.write(key, original[key])
                    if backend.read(key) != original[key]:
                        raise RuntimeError(f"Не удалось восстановить {key}.")
            except RuntimeError as exc:
                failures.append(str(exc))
        backend.reload()
        if failures:
            raise RuntimeError(failures[0])
        self._state.unlink()

    def reset(self) -> None:
        if not self.pending():
            return
        with self._transaction():
            if self.pending():
                backend = self._backend()
                original, targets = self._load(backend)
                self._restore(backend, original, targets)
