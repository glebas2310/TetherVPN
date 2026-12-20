#!/usr/bin/env bash
set -euo pipefail

if [[ "$(uname -s)" != Linux || "$(uname -m)" != x86_64 ]]; then
    echo "Для сборки нужен Linux x86_64." >&2
    exit 1
fi
if (( $# > 1 )) || [[ -n "${1:-}" && "$1" != --offline ]]; then
    echo "Использование: bash build_linux.sh [--offline]" >&2
    exit 2
fi

base="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
python="${PYTHON:-python3}"
if [[ "${1:-}" != --offline ]]; then
    "$python" -m venv "$base/.venv"
    python="$base/.venv/bin/python"
    "$python" -m pip install -r "$base/requirements.txt"
fi

"$python" -c 'import tkinter, customtkinter, PIL, PyInstaller'
# The PyInstaller hook inspects pystray without an X server during the build.
PYSTRAY_BACKEND=dummy "$python" -m PyInstaller --clean --noconfirm \
    --distpath "$base/dist" --workpath "$base/build" "$base/TetherVPN.spec"

install -m 0755 "$base/install_launcher.sh" "$base/dist/"
install -m 0644 "$base/TetherVPN.desktop" "$base/app_icon.png" "$base/dist/"
archive="$base/dist/TetherVPN-linux-x86_64.tar.gz"
tar -czf "$archive" -C "$base/dist" TetherVPN TetherVPN.desktop app_icon.png install_launcher.sh
printf 'Готово\n%s\n%s\n' "$base/dist/TetherVPN" "$archive"
