# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM-Omni project
"""Optional, explicitly delegated visual planning. No device authority here."""

import asyncio
import base64
import http.client
import json
from uuid import uuid4

from apps.vlive.core.actions import INSTRUCTIONS, require
from apps.vlive.core.control import stable

from .tools import computer_use, decode


def request(endpoint, task, frame, history):
    image = dict(
        type="image_url", image_url=dict(url="data:image/jpeg;base64," + base64.b64encode(frame.jpeg).decode())
    )
    messages = [
        dict(
            role="system",
            content=INSTRUCTIONS
            + "Dispatch does not prove success. Reply directly when done or when clarification is needed.",
        ),
        dict(role="user", content=task),
        *history,
        dict(role="user", content=[image]),
    ]
    body = dict(
        model=endpoint.model,
        messages=messages,
        tools=[dict(type="function", function=computer_use(True))],
        tool_choice="auto",
    )
    conn = http.client.HTTPConnection("127.0.0.1", endpoint.planner, timeout=15)
    try:
        conn.request("POST", "/v1/chat/completions", json.dumps(body), {"Content-Type": "application/json"})
        response = conn.getresponse()
        require(response.status == 200)
        (choice,) = json.loads(response.read(1 << 20))["choices"]
        require(choice["finish_reason"] in ("stop", "tool_calls"))
        return choice["message"]
    finally:
        conn.close()


async def plan(endpoint, task, parent, fresh, execute, trace):
    history = []
    seen = set()
    for _ in range(32):
        frame = await fresh()
        step = uuid4().hex
        trace("planner_start", response=parent, step=step, candidate=frame.id)
        message = await asyncio.to_thread(request, endpoint, task, frame, history)
        require(message["role"] == "assistant")
        calls = message.get("tool_calls") or []
        trace("planner_done", response=parent, step=step, calls=len(calls))
        if not calls:
            require(isinstance(message.get("content"), str) and message["content"].strip())
            return message["content"]
        parsed = []
        for item in calls:
            cid = item["id"]
            require(isinstance(cid, str) and cid and cid not in seen and item["type"] == "function")
            seen.add(cid)
            fn = item["function"]
            action = decode(fn["name"], fn["arguments"], planning=True)
            if action.name == "finish":
                require(len(calls) == 1)
                return action.value
            parsed.append((cid, action))
        history.append(message)
        for i, (cid, action) in enumerate(parsed):
            if action.name == "wait":
                await asyncio.sleep(action.value)
                result = "waited"
            else:
                source = frame if i == 0 else await fresh()

                require(source.target == frame.target)

                require(stable(frame.jpeg, source.jpeg, action.points))
                key = f"plan-{step}-{i}"
                trace("planner_call", response=key, parent=parent, step=step, index=i, candidate=frame.id)
                result = await execute(key, action, source)
            history.append(dict(role="tool", tool_call_id=cid, content=result))
    raise ValueError("Planning step limit")
