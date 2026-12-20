#!/usr/bin/env bash
set -euo pipefail

base="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
if [[ ! -f "$base/TetherVPN" ]]; then
    base="$base/dist"
fi
if [[ ! -f "$base/TetherVPN" ]]; then
    echo "Нет файла TetherVPN. Сначала запусти build_linux.sh или распакуй архив." >&2
    exit 1
fi

data="${XDG_DATA_HOME:-$HOME/.local/share}"
# The desktop entry must contain a literal, quoted absolute path.
if [[ $data != /* || $data == *[[:cntrl:]]* || $data == *['"$`\%=']* ]]; then
    echo "Нужен абсолютный путь XDG_DATA_HOME без управляющих и специальных символов." >&2
    exit 1
fi
app="$data/tethervpn"
entry="$data/applications/TetherVPN.desktop"
mkdir -p -- "$app" "$data/applications"
install -m 0755 "$base/TetherVPN" "$app/"
install -m 0644 "$base/app_icon.png" "$app/"

{
    grep -Ev '^(Exec|Icon)=' "$base/TetherVPN.desktop"
    printf 'Exec="%s/TetherVPN"\nIcon=%s/app_icon.png\n' "$app" "$app"
} > "$entry"
printf 'Ярлык TetherVPN добавлен в меню приложений.\n%s\n' "$entry"
