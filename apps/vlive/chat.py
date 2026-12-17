# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the SGLang-Omni project
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
# Adapted from SGLive at 8873fe4e. Modified for vLive on macOS. See ATTRIBUTION.md.
"""Shared Chat Completions transport for desktop inference."""

import json
import os

import httpx


def executor_headers() -> dict[str, str]:
    """Attach credentials per request because the router also uses its client for ASR."""
    key = os.environ.get("EXECUTOR_API_KEY", "").strip()
    return {"Authorization": f"Bearer {key}"} if key else {}


async def stream_choices(client: httpx.AsyncClient, base_url: str, body: dict):
    """Yield choice zero and use None to distinguish [DONE] from an unexpected EOF."""
    async with client.stream("POST", f"{base_url}/chat/completions", json=body, headers=executor_headers()) as reply:
        reply.raise_for_status()
        async for line in reply.aiter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                yield None
                return
            if data:
                for choice in json.loads(data).get("choices", []):
                    if choice.get("index", 0) == 0:
                        yield choice
