#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
set -euo pipefail

MODEL="${MODEL-Qwen/Qwen3.8-27B}"
: "${MODEL:?Set MODEL to a vision checkpoint with tool calling}"
checkpoint="${MODEL%/}"
if [[ "${checkpoint##*/}" == Qwen3.8-27B ]]; then
    : "${VLIVE_TOOL_PARSER:=qwen3_coder}"
    set -- --reasoning-parser qwen3 --default-chat-template-kwargs '{"reasoning_effort":"low"}' "$@"
fi
: "${VLIVE_TOOL_PARSER:?Set the vLLM tool parser for the selected checkpoint}"
port="${VLIVE_PLANNER_PORT:-18593}"
if ! [[ "$port" =~ ^[0-9]{1,5}$ ]] || (( 10#$port < 1 || 10#$port > 65535 )); then
    echo "Invalid planner port" >&2
    exit 2
fi
exec vllm serve "$MODEL" --host "${VLIVE_HOST:-127.0.0.1}" --port "$port" \
    --served-model-name "${VLIVE_PLANNER_MODEL:-vlive-planner}" \
    --enable-auto-tool-choice --tool-call-parser "$VLIVE_TOOL_PARSER" "$@"
