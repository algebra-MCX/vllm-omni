#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
action=${1:-help}
if [ "$#" -gt 0 ]; then shift; fi
case "$action" in
  help|-h|--help) echo 'Usage: ./run-macos.sh doctor | smoke | test | start'; exit 0 ;;
  doctor|smoke|test|start) ;;
  *) echo "Unknown command $action" >&2; exit 2 ;;
esac
if [ "$action" != test ] && [ "$(uname -s)" != Darwin ]; then
  echo "Desktop control requires macOS 14 or newer. Run test for portable checks." >&2
  exit 2
fi

venv=${VLIVE_VENV:-"$PWD/.venv-vlive"}
py="$venv/bin/python"
if [ ! -x "$py" ]; then
  for exe in "${VLIVE_PYTHON:-python3}" python3.12 python3.13 python3.11 python3.14; do
    if command -v "$exe" >/dev/null && "$exe" -c 'import sys; sys.exit(sys.version_info < (3,11))'; then
      "$exe" -m venv "$venv"
      break
    fi
  done
  if [ ! -x "$py" ]; then
    echo "Install Python 3.11+ or set VLIVE_PYTHON to its executable." >&2
    exit 2
  fi
fi
req=apps/vlive/requirements.txt
if ! cmp -s "$req" "$venv/vlive-installed.txt"; then
  "$py" -m pip install --disable-pip-version-check -r "$req"
  cp "$req" "$venv/vlive-installed.txt"
fi
case "$action" in
  doctor) exec "$py" -m apps.vlive.doctor ;;
  start)
    "$py" -m apps.vlive.doctor
    exec "$py" -m apps.vlive.server "$@" ;;
  smoke)
    "$py" -m apps.vlive.doctor
    echo 'Keep the mouse and keyboard idle. Testing only a temporary vLive window.'
    unset DUMP_DIR
    export EXECUTOR_STYLE=line
    exec "$py" -m apps.vlive.smoke ;;
  test)
    "$py" -c 'import pytest' 2>/dev/null || "$py" -m pip install pytest
    exec "$py" -m pytest -q -o addopts= --confcutdir=tests/apps/vlive tests/apps/vlive "$@" ;;
esac
