#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
set -euo pipefail

: "${MODEL:?Set MODEL to the model ID or local checkpoint}"
config="${VLIVE_DEPLOY_CONFIG:?Set VLIVE_DEPLOY_CONFIG to the model deployment YAML}"
port="${VLIVE_PORT:-${PORT:-18391}}"
[[ -r "$config" ]] || {
    echo "Unreadable deployment config: $config" >&2
    exit 2
}
if ! [[ "$port" =~ ^[0-9]{1,5}$ ]] || (( 10#$port < 1 || 10#$port > 65535 )); then
    echo "Invalid vLive port" >&2
    exit 2
fi
exec vllm serve "$MODEL" --omni --deploy-config "$config" \
    --host "${VLIVE_HOST:-127.0.0.1}" --port "$port" "$@"
