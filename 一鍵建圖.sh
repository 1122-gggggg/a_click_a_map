#!/usr/bin/env bash
set -eu
cd "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ -x dist/ACAM/ACAM ]]; then exec dist/ACAM/ACAM "$@"; fi
if command -v uv >/dev/null; then
  exec uv run --project quickmap --locked --no-dev python quick_map.py "$@"
fi
message='請下載 Linux 版完整應用程式並解壓縮，或安裝 uv 再開啟。詳見 README.md。'
echo "$message" >&2
if command -v zenity >/dev/null; then zenity --error --text="$message"; fi
exit 1
