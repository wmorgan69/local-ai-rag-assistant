#!/usr/bin/env bash
set -euo pipefail

if (($# > 1)); then
  printf 'Usage: %s [port]\n' "$0" >&2
  exit 2
fi

port="${1:-8000}"
if [[ ! "$port" =~ ^[0-9]{1,5}$ ]]; then
  printf 'Port must be an integer from 1 to 65535.\n' >&2
  exit 2
fi
port_number=$((10#$port))
if ((port_number < 1 || port_number > 65535)); then
  printf 'Port must be an integer from 1 to 65535.\n' >&2
  exit 2
fi
port=$port_number

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$script_dir"

if ! command -v npm >/dev/null 2>&1; then
  printf 'npm is required to build the presentation.\n' >&2
  exit 127
fi

python_bin=
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1 && "$candidate" --version >/dev/null 2>&1; then
    python_bin="$candidate"
    break
  fi
done
if [[ -z "$python_bin" ]]; then
  printf 'Python 3 is required to serve the built presentation.\n' >&2
  exit 127
fi

npm run slides

printf 'Serving presentation at http://127.0.0.1:%s/\n' "$port"
printf 'Press Ctrl+C to stop the server.\n'
exec "$python_bin" -m http.server "$port" --bind 127.0.0.1 --directory "$script_dir/site"
