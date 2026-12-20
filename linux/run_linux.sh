#!/usr/bin/env bash
set -euo pipefail

base="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
python="${PYTHON:-python3}"
if [[ -z "${PYTHON:-}" && -x "$base/.venv/bin/python" ]]; then
    python="$base/.venv/bin/python"
fi
exec "$python" "$base/proxy_switcher_linux.py" "$@"
