#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usable() {
  command -v "$1" >/dev/null 2>&1 && "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1
}

if [ ! -x "$DIR/.venv/bin/python" ]; then
  SELECTED=""
  if [ -n "${PYTHON:-}" ]; then
    if usable "$PYTHON"; then SELECTED="$PYTHON"; fi
  else
    for candidate in python3.13 python3.12 python3.11 python3.14 python3.10 python3.9 python3 \
      /opt/homebrew/bin/python3 /usr/local/bin/python3; do
      if usable "$candidate"; then SELECTED="$candidate"; break; fi
    done
  fi
  if [ -z "$SELECTED" ]; then
    echo "Python 3.9 or newer is required. Install it from https://www.python.org/downloads/ and run this script again." >&2
    exit 1
  fi
  "$SELECTED" -m venv "$DIR/.venv"
fi

"$DIR/.venv/bin/python" -m pip install -e "$DIR"
mkdir -p "$HOME/line-to-gphotos/exports"
echo "Install complete. Preview the upload:"
echo "  \"$DIR/.venv/bin/line-to-gphotos\" --dry-run"
